"""Per-device scheduling and adaptive metadata observation; no control socket/server."""

import argparse
import copy
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import threading
import time
from . import adapters, core, notify, nvme

DEVICE_KEYS = {
    "path",
    "label",
    "interval",
    "minimum_interval",
    "adaptive",
    "enabled",
    "arrays",
    "expected_serial",
    "backend",
}
POLICY_KEYS = {"schema", "devices", "mounts", "mail", "topology", "reserve_bytes", "reserve_inodes"}


def validate_policy(policy):
    if not isinstance(policy, dict) or set(policy) - POLICY_KEYS or policy.get("schema") != 1:
        raise ValueError("Invalid policy schema/keys")
    devices = policy.get("devices")
    if not isinstance(devices, dict) or not 1 <= len(devices) <= 32:
        raise ValueError("Policy requires 1..32 explicitly selected devices")
    controllers = set()
    for ident, d in devices.items():
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", ident)
            or not isinstance(d, dict)
            or set(d) - DEVICE_KEYS
        ):
            raise ValueError("Invalid device ID/keys")
        path = d.get("path", "")
        if not re.fullmatch(r"/dev/[A-Za-z0-9_./-]+", path) or ".." in Path(path).parts:
            raise ValueError("Invalid device path")
        controller = nvme.controller_path(path)
        if re.fullmatch(r"/dev/nvme\d+", controller):
            if controller in controllers:
                raise ValueError(
                    "Select one observation per NVMe controller; namespaces share health counters"
                )
            controllers.add(controller)
        interval, minimum = d.get("interval", 3600), d.get("minimum_interval", 300)
        if (
            not all(type(x) is int for x in [interval, minimum])
            or not 60 <= minimum <= interval <= 86400
        ):
            raise ValueError("Require 60 <= minimum_interval <= interval <= 86400")
        if d.get("backend", "smartctl") not in ["smartctl"] + list(adapters.BACKENDS):
            raise ValueError("Unknown backend (arbitrary plugin loading is not supported)")
        for k in ["adaptive", "enabled"]:
            if k in d and type(d[k]) is not bool:
                raise ValueError("Expected boolean " + k)
        arrays = d.get("arrays", [])
        if not isinstance(arrays, list) or any(
            not re.fullmatch(r"/dev/md[A-Za-z0-9_/-]*", p) or ".." in Path(p).parts for p in arrays
        ):
            raise ValueError("Invalid fixed MD inventory")
    return policy


def load_policy(path):
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        stat = os.fstat(f.fileno())
        if stat.st_uid != os.geteuid() or stat.st_mode & 0o022:
            raise ValueError(
                "Policy must be owned by the service account and not writable by others"
            )
        raw = f.read(core.MAX_INPUT + 1)
    if len(raw) > core.MAX_INPUT:
        raise ValueError("Policy too large")
    return validate_policy(json.loads(raw))


def interval_for(device, report, snapshot, previous_slot, now):
    """More frequent metadata for fresh failures; timeout backoff always wins."""
    base = device.get("interval", 3600)
    minimum = device.get("minimum_interval", 300)
    unavailable = any(
        c.get("error") or c.get("timeout") or c.get("rc", 0) is None or c.get("rc", 0) & 7
        for d in snapshot.get("disks", {}).values()
        for c in d.get("commands", {}).values()
    )
    backoff = max([v.get("until", now) for v in snapshot.get("backoff", {}).values()] + [now])
    if unavailable or backoff > now:
        return max(base, backoff - now), 0, 0, "telemetry-backoff"
    growing = any(f["key"].startswith("growth:") for f in report["findings"])
    level = previous_slot.get("level", 0)
    stable = previous_slot.get("stable_cycles", 0)
    if device.get("adaptive", True):
        if growing:
            level = min(3, level + 1)
            stable = 0
        elif report["severity"] == "CRITICAL":
            level = max(1, level)
            stable = 0
        else:
            stable += 1
            if stable >= 3:
                level = max(0, level - 1)
                stable = 0
    else:
        level = 0
        stable = 0
    return (
        max(minimum, base / (2**level)),
        level,
        stable,
        "adaptive-metadata" if level else "normal",
    )


def select_events(snapshot, device):
    dev = device["path"]
    raw = snapshot.get("disks", {}).get(dev, {})
    path = raw.get("path", raw.get("device", "")) or ""
    port = re.search(r"/ata(\d+)(?:/|$)", path)
    name = raw.get("kernel_name") or Path(dev).name
    pattern = r"\b" + re.escape(name) + r"(?:p?\d+)?\b"
    controller = re.match(r"(nvme\d+)", name)
    if controller:
        pattern += r"|\b" + controller.group(1) + r"(?:n\d+)?(?:p\d+)?\b"
    if port:
        pattern += r"|\bata" + port.group(1) + r"[.:]"
    return [e for e in snapshot.get("events", []) if re.search(pattern, e.get("message", ""))]


class Scheduler:
    def __init__(self, policy, directory, collector=None, clock=None, mailer=None, replay=None):
        self.policy = validate_policy(policy)
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = self.directory.stat()
        if self.directory.is_symlink() or st.st_uid != os.geteuid() or st.st_mode & 0o022:
            raise ValueError("Unsafe scheduler state directory")
        self.collector = collector or adapters.collect
        self.clock = clock or time.time
        self.mailer = mailer or notify.send_mail
        self.replay = replay
        self.cfg = dict(core.DEFAULTS)
        for key in ["reserve_bytes", "reserve_inodes"]:
            if key in policy:
                self.cfg[key] = policy[key]
        state = self.directory / "schedule.json"
        self.state = core.load(state) if state.exists() else {"schema": 1, "slots": {}}

    def step(self):
        now = self.clock()
        results = {}
        topology_updated = False
        for key in ["reserve_bytes", "reserve_inodes"]:
            self.cfg[key] = self.policy.get(key, core.DEFAULTS[key])
        for ident, device in self.policy["devices"].items():
            slot = self.state["slots"].get(ident, {})
            signature = json.dumps(device, sort_keys=True)
            if slot and slot.get("policy_signature") != signature:
                slot["next_at"] = slot.get("last_at", now) + max(
                    device.get("minimum_interval", 300),
                    device.get("interval", 3600) / (2 ** slot.get("level", 0)),
                )
            if not device.get("enabled", True) or slot.get("next_at", 0) > now:
                continue
            folder = self.directory / ident
            folder.mkdir(mode=0o700, exist_ok=True)
            if (
                folder.is_symlink()
                or folder.stat().st_uid != os.geteuid()
                or folder.stat().st_mode & 0o022
            ):
                raise ValueError("Unsafe device state directory")
            prior = (
                core.load(folder / "latest.json")["state"]
                if (folder / "latest.json").exists()
                else {}
            )
            cfg = dict(
                self.cfg,
                devices=[device["path"]],
                arrays=device.get("arrays", []),
                mounts=self.policy.get("mounts", []),
                collection_budget=60,
            )
            if device.get("expected_serial"):
                cfg["expected_serials"] = [device["expected_serial"]]
            try:
                if self.replay is not None:
                    snap = copy.deepcopy(core.normalize(core.load(self.replay)))
                    snap["at"] = now
                    snap["disks"] = {k: v for k, v in snap["disks"].items() if k == device["path"]}
                    if not cfg["arrays"]:
                        snap["arrays"] = {}
                else:
                    snap = self.collector(cfg, prior, device.get("backend", "smartctl"))
            except (OSError, ValueError, NotImplementedError) as error:
                snap = dict(
                    schema=1,
                    at=now,
                    boot=None,
                    hostname=None,
                    disks={},
                    arrays={},
                    events=[],
                    coverage=[str(error)],
                    mounts={},
                )
            snap["events"] = select_events(snap, device)
            report, state = core.evaluate(snap, prior, cfg)
            delay, level, stable, reason = interval_for(device, report, snap, slot, now)
            newslot = dict(
                policy_signature=signature,
                configured_interval=device.get("interval", 3600),
                next_at=self.clock() + delay,
                last_at=now,
                level=level,
                stable_cycles=stable,
                interval=delay,
                reason=reason,
                severity=report["severity"],
                notification=slot.get("notification"),
            )
            fingerprint = sorted((f["key"], f["severity"]) for f in report["findings"])
            signature = json.dumps(fingerprint)
            changed = signature != slot.get("mail_signature")
            due = now - slot.get("last_mail_at", -1e20) >= 300
            mail = self.policy.get("mail", {})
            if not mail.get("enabled"):
                newslot["notification"] = "disabled"
            reminder = (
                any(f["key"].startswith("growth:") for f in report["findings"])
                and now - slot.get("last_mail_at", -1e20) >= 3600
            )
            should_send = (
                (changed or reminder)
                and due
                and (report["severity"] != "OK" or slot.get("severity") not in [None, "OK"])
            )
            if mail.get("enabled") and should_send:
                if self.replay is not None:
                    newslot["notification"] = "suppressed-offline"
                else:
                    try:
                        if self.mailer(mail, ident, report):
                            newslot.update(
                                notification="sent", last_mail_at=now, mail_signature=signature
                            )
                    except Exception as error:
                        newslot.update(
                            notification="delivery-failed: " + type(error).__name__,
                            last_mail_at=now,
                        )
            if "last_mail_at" not in newslot:
                newslot["last_mail_at"] = slot.get("last_mail_at", -1e20)
            if "mail_signature" not in newslot:
                newslot["mail_signature"] = slot.get("mail_signature")
            core.atomic(folder / "latest.txt", core.text_report(report), self.cfg)
            core.atomic(folder / "latest.json", dict(report=report, state=state), self.cfg)
            self.state["slots"][ident] = newslot
            results[ident] = dict(report=report, schedule=newslot)
        if (
            self.policy.get("topology", {}).get("enabled")
            and self.replay is None
            and now >= self.state.get("topology_next", 0)
        ):
            data = adapters.topology()
            data["at"] = now
            core.atomic(self.directory / "topology.json", data, self.cfg)
            self.state["topology_next"] = now + 3600
            topology_updated = True
        if results or topology_updated or now - self.state.get("heartbeat", 0) >= 60:
            self.state["heartbeat"] = now
            core.atomic(self.directory / "schedule.json", self.state, self.cfg)
        return results


def main(argv=None):
    parser = argparse.ArgumentParser(prog="driveskeeper watch", description=__doc__)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--directory", default="./driveskeeper-output")
    parser.add_argument("--replay", help="Offline fixture only: never query devices or send email")
    parser.add_argument("--cycles", type=int, help="Stop after this many scheduling passes")
    args = parser.parse_args(argv)
    if args.cycles is not None and args.cycles < 1:
        raise ValueError("cycles must be positive")
    policy = load_policy(args.policy)
    folder = Path(args.directory)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError("Unsafe scheduler directory")
    st = folder.stat()
    if st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise ValueError("Unsafe scheduler directory")
    fd = os.open(str(folder / "lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    stop = threading.Event()
    with os.fdopen(fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another collector owns the scheduler lock")
        scheduler = Scheduler(policy, folder, replay=args.replay)
        for sig in [signal.SIGTERM, signal.SIGINT]:
            signal.signal(sig, lambda *unused: stop.set())
        count = 0
        code = 0
        while not stop.is_set():
            # Reload only the same administrator-owned file. Invalid edits stop with UNKNOWN.
            scheduler.policy = load_policy(args.policy)
            result = scheduler.step()
            for ident, value in result.items():
                print(ident + ": " + core.text_report(value["report"]), end="", flush=True)
            if result:
                levels = {v["report"]["severity"] for v in result.values()}
                if any(
                    str(v["schedule"].get("notification", "")).startswith("delivery-failed")
                    for v in result.values()
                ):
                    levels.add("UNKNOWN")
                code = next(
                    (
                        {"CRITICAL": 2, "UNKNOWN": 3, "WARN": 1}[k]
                        for k in ["CRITICAL", "UNKNOWN", "WARN"]
                        if k in levels
                    ),
                    0,
                )
            count += 1
            if args.cycles and count >= args.cycles:
                break
            stop.wait(1)
    return code
