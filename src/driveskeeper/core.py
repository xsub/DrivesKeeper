#!/usr/bin/env python3
"""DrivesKeeper: read-only collection; local bounded state. Python >= 3.8."""

import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time

from driveskeeper import wd, nvme, ssd, __version__

VERSION = 1
MAX_INPUT = 16 * 1024 * 1024
DEFAULTS = dict(
    devices=["/dev/sda"],
    arrays=[],
    mounts=["/"],
    command_timeout=18,
    collection_budget=120,
    max_output=4 * 1024 * 1024,
    reserve_bytes=128 * 1024 * 1024,
    reserve_inodes=1000,
    slow_smart_seconds=2,
    stall_seconds=1800,
    max_state=4 * 1024 * 1024,
    journal_limit=3000,
    expected_serials=[],
    expected_array_uuids=[],
    ebpf_required=False,
    ebpf_max_age=600,
    recovery_critical=10000,
    reset_history_warning=100,
    phy_history_warning=100,
    temperature_warn=55,
    temperature_critical=60,
)
COUNTERS = [
    "Read Recovery Attempts",
    "Number of Hardware Resets",
    "Resets Between Cmd Acceptance and Completion",
    "Number of Reported Uncorrectable Errors",
    "Number of Interface CRC Errors",
    "Lifetime Power-On Resets",
    "Number of Mechanical Start Failures",
]
ERROR = re.compile(
    r"I/O error|DRIVER_TIMEOUT|failed command:|hard resetting link|"
    r"NCQ disabled|exception Emask|Read SMART Self.?Test Log Failed|"
    r"link is slow to respond|COMRESET failed|SATA link down|show[ _-]?stop|"
    r"nvme.*(?:I/O.*timeout|controller.*(?:fatal|down)|CSTS=0x[0-9a-f]*[2367abef](?![0-9a-f])|reset.*fail)|critical medium error",
    re.I,
)


def load(path):
    with open(path, "rb") as f:
        raw = f.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("Input too large")
    return json.loads(raw)


def stamp(value):
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        # Legacy evidence uses CET; known fixtures only, never host timezone.
        try:
            return (
                datetime.datetime.strptime(value, "%Y-%m-%d %H:%M:%S CET")
                .replace(tzinfo=datetime.timezone(datetime.timedelta(hours=1)))
                .timestamp()
            )
        except (ValueError, TypeError):
            return None


def run(args, timeout=18, limit=4 * 1024 * 1024):
    """Bound stdout+stderr in memory and deadline, no shell; never wait on stuck D tasks."""
    started = time.monotonic()
    try:
        p = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env=dict(os.environ, LC_ALL="C"),
        )
    except OSError as e:
        return dict(error=str(e), seconds=0)
    sel = selectors.DefaultSelector()
    out = {"stdout": bytearray(), "stderr": bytearray()}
    for key in out:
        stream = getattr(p, key)
        os.set_blocking(stream.fileno(), False)
        sel.register(stream, selectors.EVENT_READ, key)
    error = None
    try:
        while sel.get_map():
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                error = "timeout"
                break
            for key, _ in sel.select(min(remaining, 0.1)):
                chunk = os.read(key.fileobj.fileno(), 65536)
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                if sum(len(x) for x in out.values()) + len(chunk) > limit:
                    error = "output-limit"
                    break
                out[key.data].extend(chunk)
            if error:
                break
        if not error:
            try:
                p.wait(timeout=max(0.01, timeout - (time.monotonic() - started)))
            except subprocess.TimeoutExpired:
                error = "timeout"
    finally:
        sel.close()
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            try:
                p.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
        for key in out:
            getattr(p, key).close()
    value = {k: bytes(v).decode(errors="replace") for k, v in out.items()}
    value.update(rc=p.poll(), seconds=round(time.monotonic() - started, 3))
    if error:
        value["error"] = error
    if p.poll() is None:
        value["stuck_pid"] = p.pid
    try:
        value["json"] = json.loads(value["stdout"])
    except ValueError:
        pass
    return value


def normalize(raw):
    """Accept canonical snapshot and the saved native diagnostic evidence."""
    if raw.get("schema") == VERSION:
        return raw
    if "disks" not in raw or "md" not in raw:
        raise ValueError("Not a snapshot or supported native evidence")
    s = dict(
        schema=VERSION,
        at=stamp(raw["at"]),
        boot=raw.get("boot_id"),
        hostname=raw.get("hostname"),
        disks={},
        arrays={},
        events=[],
        coverage=[],
        mounts={},
    )
    for name, d in raw["disks"].items():
        s["disks"]["/dev/" + name] = dict(commands=d["commands"], path=d.get("device"))
    # The legacy capture has no array UUID: never invent its identity.
    s["arrays"]["legacy-md0"] = dict(raw["md"], uuid=None, members={}, legacy=True)
    s["coverage"].append(
        "Legacy evidence lacks array UUID/member-state and journal cursor; partial coverage"
    )
    for source in ["kernel_journal", "smart_service_log"]:
        c = raw.get(source, {})
        if c.get("rc") != 0:
            s["coverage"].append(source + " unavailable")
        for line in c.get("lines", []):
            if ERROR.search(line):
                s["events"].append(
                    dict(
                        id=hashlib.sha256(line.encode()).hexdigest(),
                        message=line,
                        at=stamp(line.split(" ", 1)[0]),
                        source=source,
                    )
                )
    return s


def smart(d):
    if (
        nvme.is_device(d.get("commands", {}).get("basic", {}).get("json", {}))
        or d.get("protocol_hint") == "nvme"
    ):
        return nvme.decode(d)
    is_ssd = ssd.is_device(
        d.get("commands", {}).get("basic", {}).get("json", {}), d.get("protocol_hint")
    )
    merged, problems, durations, alerts = {}, [], [], []
    for name in ["basic", "statistics", "phy"]:
        c = d.get("commands", {}).get(name, {})
        if is_ssd and name != "basic" and (not c or ssd.unsupported(c, name)):
            continue
        j = c.get("json", {})
        rc = c.get("rc", c.get("exit", j.get("smartctl", {}).get("exit_status")))
        if c.get("error") or c.get("timeout") or rc is None or rc < 0 or rc & 7:
            problems.append(name + ": " + str(c.get("error", c.get("timeout", rc))))
        if not j:
            problems.append(name + ": no JSON")
        for m in j.get("smartctl", {}).get("messages", []):
            if m.get("severity") == "error":
                problems.append(name + ": " + m["string"])
        if rc is not None and rc >= 0 and rc & 248:
            alerts.append(
                ("CRITICAL" if rc & 24 else "WARN", name + ": SMART status bits " + str(rc & 248))
            )
        merged.update(j)
        durations.append(c.get("seconds", 0))
    identity = merged.get("serial_number")
    wwn = merged.get("wwn")
    ident = (
        "wwn:" + json.dumps(wwn, sort_keys=True)
        if wwn
        else ("serial:" + identity if identity else None)
    )
    attrs = {str(a["id"]): a for a in merged.get("ata_smart_attributes", {}).get("table", [])}
    stats = {
        x["name"]: x["value"]
        for p in merged.get("ata_device_statistics", {}).get("pages", [])
        for x in p.get("table", [])
        if isinstance(x.get("value"), (int, float)) and x.get("flags", {}).get("valid", True)
    }
    phy = {
        x["name"]: x["value"] for x in merged.get("sata_phy_event_counters", {}).get("table", [])
    }
    if not identity:
        problems.append("identity unavailable")
    if not isinstance(merged.get("smart_status", {}).get("passed"), bool):
        problems.append("health unavailable")
    if not attrs:
        problems.append("ATA attributes unavailable (SCSI/NVMe adapter not implemented)")
    if not stats and not is_ssd:
        problems.append("Device Statistics unavailable")
    if not phy and not is_ssd:
        problems.append("SATA PHY unavailable")
    result = dict(
        id=ident,
        serial=identity,
        merged=merged,
        attrs=attrs,
        counters=stats,
        phy=phy,
        problems=problems,
        alerts=alerts,
        seconds=max(durations or [0]),
        kind="ata-hdd",
        metrics={},
        coverage={},
    )
    return ssd.enrich(result, d.get("ssd_profile", "auto")) if is_ssd else result


def evaluate(s, previous=None, config=None):
    cfg = dict(DEFAULTS, **(config or {}))
    previous = previous or {}
    if s.get("schema") != VERSION or not isinstance(s.get("at"), (int, float)):
        raise ValueError("Invalid snapshot schema/time")
    findings = []

    def add(key, severity, message):
        findings.append(dict(key=key, severity=severity, message=message))

    now = s["at"]
    old_disks = previous.get("disks", {})
    state = dict(
        schema=VERSION,
        at=now,
        boot=s.get("boot"),
        disks=dict(old_disks),
        arrays={},
        active={},
        seen=previous.get("seen", [])[-4096:],
        journal_cursor=s.get("journal_cursor", previous.get("journal_cursor")),
        backoff=s.get("backoff", {}),
    )
    if previous.get("hostname") and s.get("hostname") and previous["hostname"] != s["hostname"]:
        raise ValueError("Host identity differs from persisted state")
    state["hostname"] = s.get("hostname")
    if previous.get("at", 0) > now:
        raise ValueError("Snapshot older than persisted state")
    state["firmware_evidence"] = dict(previous.get("firmware_evidence", {}))
    gaps = list(previous.get("coverage_gaps", []))
    for item in s.get("coverage", []):
        add("coverage:" + item, "UNKNOWN", item)
        if (
            any(x in item.lower() for x in ["limit", "cursor invalid", "malformed"])
            and item not in gaps
        ):
            gaps.append(item)
    state["coverage_gaps"] = gaps[:32]
    for item in state["coverage_gaps"]:
        add("gap:" + item, "UNKNOWN", "Unreviewed telemetry gap: " + item)
    if not s.get("disks"):
        add("disks-empty", "UNKNOWN", "No disk telemetry")
    observed = set()
    serials = set()
    nvme_seen = {}
    current_details = {}
    for dev, raw in s.get("disks", {}).items():
        d = smart(raw)
        ident = d["id"] or "unidentified:" + dev
        if d.get("kind") == "nvme" and ident in nvme_seen:
            if nvme_seen[ident] == (d["metrics"], d["problems"], d["merged"].get("smart_status")):
                current_details[ident].setdefault("aliases", []).append(dev)
                continue
            add(
                "nvme-conflict:" + ident,
                "UNKNOWN",
                "Conflicting captures of the same NVMe controller",
            )
            d["problems"].append("Conflicting NVMe aliases")
            if ident in old_disks:
                state["disks"][ident] = old_disks[ident]
            else:
                state["disks"].pop(ident, None)
        if d.get("kind") == "nvme":
            nvme_seen[ident] = (d["metrics"], d["problems"], d["merged"].get("smart_status"))
        current_details[ident] = dict(
            dev=dev,
            serial=d["serial"],
            kind=d.get("kind"),
            profile=d.get("profile"),
            metrics=d.get("metrics", {}),
            coverage=d.get("coverage", {}),
            exact_integers={
                k: str(v) for k, v in d.get("metrics", {}).items() if type(v) is int and v > 2**53
            },
        )
        if ident in observed:
            add("identity-duplicate:" + ident, "UNKNOWN", "Duplicate disk identity")
        observed.add(ident)
        serials.add(d["serial"])
        for level, msg in d["alerts"]:
            add("smart-bits:" + ident + ":" + msg, level, dev + ": " + msg)
        if d["problems"]:
            add("telemetry:" + ident, "UNKNOWN", dev + ": " + "; ".join(d["problems"]))
        if d["seconds"] >= cfg["slow_smart_seconds"]:
            add("slow:" + ident, "WARN", dev + ": metadata query took %.3fs" % d["seconds"])
        if d["merged"].get("smart_status", {}).get("passed") is False:
            add("health:" + ident, "CRITICAL", dev + ": SMART health failed")
        temp = d["merged"].get("temperature", {}).get("current")
        kind = d.get("kind")
        warn_temp = (
            cfg.get("nvme_temperature_warn", 70)
            if kind == "nvme"
            else cfg.get("ssd_temperature_warn", 60)
            if kind == "sata-ssd"
            else cfg["temperature_warn"]
        )
        critical_temp = (
            cfg.get("nvme_temperature_critical", 85)
            if kind == "nvme"
            else cfg.get("ssd_temperature_critical", 70)
            if kind == "sata-ssd"
            else cfg["temperature_critical"]
        )
        if kind == "nvme":
            candidates = [
                v for v in [temp, d["metrics"].get("temperature")] if type(v) in [int, float]
            ]
            temp = max(candidates) if candidates else None
        if type(temp) in [int, float] and temp >= warn_temp:
            add(
                "temperature:" + ident,
                "CRITICAL" if temp >= critical_temp else "WARN",
                dev + ": temperature " + str(temp) + " C",
            )
        for f in ssd.ata_firmware_findings(d["merged"]):
            add(f["key"] + ":" + ident, f["severity"], dev + ": " + f["message"])
        for num in [] if d.get("kind") == "sata-ssd" else ["5", "196", "197", "198", "199"]:
            a = d["attrs"].get(num, {})
            val = a.get("raw", {}).get("value", 0)
            if isinstance(val, (int, float)) and val:
                add(
                    "attr:" + ident + ":" + num,
                    "CRITICAL" if num in ["197", "198"] else "WARN",
                    dev + ": " + a.get("name", num) + "=" + str(val),
                )
        for num, a in d["attrs"].items():
            if a.get("thresh", 0) > 0 and a.get("value", 999) <= a["thresh"]:
                add(
                    "threshold:" + ident + ":" + num,
                    "CRITICAL",
                    dev + ": normalized SMART threshold reached: " + num,
                )
        old = old_disks.get(ident, {})
        if d.get("kind") == "nvme":
            for f in nvme.assess(d, old, cfg):
                add(f["key"] + ":" + ident, f["severity"], dev + ": " + f["message"])
        if d.get("kind") == "sata-ssd":
            for f in ssd.assess(d, old, cfg):
                add(f["key"] + ":" + ident, f["severity"], dev + ": " + f["message"])
        if old.get("serial") and old["serial"] != d["serial"]:
            add(
                "identity-conflict:" + ident,
                "CRITICAL",
                "WWN retained but serial changed; do not trust identity",
            )
            d["problems"].append("identity conflict")
        for group, values in [("counters", d["counters"]), ("phy", d["phy"])]:
            selected = (
                values
                if group == "phy"
                else {
                    k: v
                    for k, v in values.items()
                    if k in COUNTERS
                    and not (
                        d.get("kind") == "sata-ssd"
                        and k in ["Read Recovery Attempts", "Number of Mechanical Start Failures"]
                    )
                }
            )
            for k, val in selected.items():
                before = old.get(group, {}).get(k)
                key = ident + ":" + group + ":" + k
                if before is not None and val < before:
                    add("reset:" + key, "WARN", "Counter decreased/reset: " + dev + " " + k)
                threshold = (
                    cfg["phy_history_warning"]
                    if group == "phy" and ("COMRESET" in k or "PhyRdy" in k)
                    else (cfg["reset_history_warning"] if k == "Number of Hardware Resets" else 1)
                )
                if val >= threshold and k != "Lifetime Power-On Resets":
                    add(
                        "history:" + key,
                        "CRITICAL"
                        if "Uncorrectable" in k or "Mechanical Start Failures" in k
                        else "WARN",
                        dev + ": existing " + k + "=" + str(val),
                    )
                if (
                    before is not None
                    and val > before
                    and not (
                        k == "Lifetime Power-On Resets" and previous.get("boot") != s.get("boot")
                    )
                ):
                    add(
                        "growth:" + key,
                        "CRITICAL"
                        if k
                        in ["Read Recovery Attempts", "Number of Reported Uncorrectable Errors"]
                        else "WARN",
                        dev + ": " + k + " increased by " + str(val - before),
                    )
        # Keep last known counters on missing telemetry; never baseline partial results.
        if (
            d.get("kind") != "sata-ssd"
            and d["counters"].get("Read Recovery Attempts", 0) >= cfg["recovery_critical"]
        ):
            add(
                "media-history:" + ident,
                "CRITICAL",
                dev + ": high lifetime read-recovery count; review required even without new I/O",
            )
        firmware_state = previous.get("firmware_evidence", {}).get(ident, old.get("firmware", {}))
        if firmware_state and "serial" not in firmware_state:
            firmware_state = dict(
                firmware_state, serial=old.get("serial"), model=d["merged"].get("model_name")
            )
        if raw.get("vendor_firmware") is not None:
            try:
                firmware = wd.decode(
                    raw["vendor_firmware"], d["merged"].get("model_name"), d["serial"]
                )
                if firmware["captured_at"] <= now + 300:
                    firmware_state, changes = wd.track(firmware, firmware_state)
                    state["firmware_evidence"][ident] = firmware_state
                    current_details[ident]["firmware"] = firmware_state
                    for f in changes:
                        add(f["key"] + ":" + ident, f["severity"], dev + ": " + f["message"])
                for f in firmware["findings"]:
                    add(f["key"] + ":" + ident, f["severity"], dev + ": " + f["message"])
                for note in firmware["coverage"]:
                    add("firmware-coverage:" + ident, "UNKNOWN", note)
                if firmware["captured_at"] > now + 300:
                    add("firmware-time:" + ident, "UNKNOWN", "Future-dated firmware evidence")
            except (ValueError, TypeError) as error:
                add("firmware-invalid:" + ident, "UNKNOWN", str(error))
        if firmware_state.get("had_showstop"):
            add(
                "firmware:showstop-history:" + ident,
                "CRITICAL",
                dev + ": ShowStops were observed; missing/cleared evidence is not proof of repair",
            )
            current_details[ident]["firmware"] = firmware_state
        if not d["problems"]:
            state["disks"][ident] = dict(
                serial=d["serial"],
                dev=dev,
                counters=d["counters"],
                phy=d["phy"],
                at=now,
                firmware=firmware_state,
                kind=d.get("kind"),
                metrics=d.get("metrics", {}),
                coverage=d.get("coverage", {}),
            )
    for serial in cfg["expected_serials"]:
        if serial not in serials:
            add("missing-serial:" + serial, "CRITICAL", "Expected serial missing: " + serial)
    for ident in set(old_disks) - observed:
        add(
            "missing-disk:" + ident,
            "CRITICAL",
            "Previously monitored disk absent; acknowledge inventory replacement explicitly",
        )
    for ident, firmware in previous.get("firmware_evidence", {}).items():
        if firmware.get("had_showstop") and ident not in observed:
            add(
                "missing-firmware:" + ident,
                "CRITICAL",
                "Previously faulted firmware identity is absent; review inventory/history explicitly",
            )
    uuids = set()
    for name, a in s.get("arrays", {}).items():
        uid = a.get("uuid")
        if uid:
            uuids.add(uid)
        key = uid or name
        if not uid:
            add("array-id:" + key, "UNKNOWN", "Array UUID unavailable: " + name)
        try:
            degraded = int(a["degraded"])
        except (KeyError, ValueError, TypeError):
            degraded = None
        if degraded is None:
            add("array-data:" + key, "UNKNOWN", "Array degraded count unavailable")
        elif degraded:
            add("degraded:" + key, "CRITICAL", name + ": degraded=" + str(degraded))
        if a.get("array_state") in ["inactive", "clear", "suspended", "broken"]:
            add("array-state:" + key, "CRITICAL", name + ": " + a["array_state"])
        if not a.get("sync_action") or not a.get("array_state"):
            add("array-coverage:" + key, "UNKNOWN", "Array state/action missing")
        if not a.get("members"):
            add("member-coverage:" + key, "UNKNOWN", "Array member states unavailable")
        for member, status in a.get("members", {}).items():
            if status == "unknown":
                add("member-unknown:" + key + ":" + member, "UNKNOWN", "Member state unavailable")
            if any(x in status.split(",") for x in ["faulty", "blocked", "write_error"]):
                add("member:" + key + ":" + member, "CRITICAL", name + ": " + member + " " + status)
        action = a.get("sync_action")
        old = previous.get("arrays", {}).get(key, {})
        position = a.get("sync_completed")
        changed = (
            now
            if position != old.get("position") or action != old.get("action")
            else old.get("changed", now)
        )
        if action in ["recover", "resync", "reshape", "check", "repair"]:
            add("sync:" + key, "WARN", name + ": " + action + " " + str(position))
            if now - changed >= cfg["stall_seconds"]:
                add("stalled:" + key, "CRITICAL", name + ": no observed sync progress")
        if action in ["frozen", "suspended"]:
            add("sync-frozen:" + key, "CRITICAL", name + ": " + action)
        if old.get("action") in ["recover", "resync", "reshape"] and action == "idle" and degraded:
            add("sync-interrupted:" + key, "CRITICAL", name + ": recovery stopped while degraded")
        state["arrays"][key] = dict(action=action, position=position, changed=changed)
    if cfg["arrays"] and not s.get("arrays"):
        add("arrays-empty", "UNKNOWN", "No MD arrays observed")
    for uid in cfg["expected_array_uuids"]:
        if uid not in uuids:
            add("missing-array:" + uid, "CRITICAL", "Expected array missing: " + uid)
    for uid in set(previous.get("arrays", {})) - set(state["arrays"]):
        add("absent-array:" + uid, "CRITICAL", "Previously monitored array absent: " + uid)
    for path, m in s.get("mounts", {}).items():
        if "error" in m:
            add("mount:" + path, "UNKNOWN", path + ": " + m["error"])
            continue
        if (
            m["available_bytes"] < cfg["reserve_bytes"]
            or m["available_inodes"] < cfg["reserve_inodes"]
        ):
            add("space:" + path, "CRITICAL", path + ": low free bytes/inodes")
    seen = set(state["seen"])
    for e in s.get("events", []):
        eid = e["id"]
        if eid in seen:
            continue
        message = e["message"]
        if re.search(r"\bdm-\d+\b", message):
            continue
        if ERROR.search(message):
            fresh = e.get("at") is not None and 0 <= now - e["at"] <= 600
            add(
                "log:" + eid,
                "CRITICAL" if fresh else "WARN",
                ("Fresh" if fresh else "Historical")
                + " path-level log (identity at event time unverified): "
                + message,
            )
        state["seen"].append(eid)
        seen.add(eid)
    state["seen"] = state["seen"][-4096:]
    # Retain log incidents visibly; do not emit false recovery merely because cursor advanced.
    for key, f in previous.get("active", {}).items():
        if key.startswith("log:") and not any(x["key"] == key for x in findings):
            findings.append(dict(f, severity="WARN", message=f["message"]))
    ebpf = s.get("ebpf")
    if not ebpf and cfg["ebpf_required"]:
        add("ebpf-missing", "UNKNOWN", "Required eBPF telemetry absent")
    if ebpf:
        if (
            ebpf.get("status") != "ok"
            or now - ebpf.get("at", 0) > cfg["ebpf_max_age"]
            or ebpf.get("at", 0) > now
        ):
            add("ebpf-coverage", "UNKNOWN", "eBPF unavailable/stale/future-dated")
        else:
            for dev, m in ebpf.get("devices", {}).items():
                if dev not in s["disks"]:
                    add("ebpf-map:" + dev, "UNKNOWN", "Unmapped eBPF block device")
                    continue
                if m.get("errors", 0):
                    add("ebpf-errors:" + dev, "CRITICAL", dev + ": eBPF I/O errors")
                if m.get("long_io_count", 0) > 0:
                    add(
                        "ebpf-long:" + dev,
                        "WARN",
                        dev + ": eBPF observed I/O >1s; workload-dependent",
                    )
                if m.get("p99_ms", 0) > 1000:
                    add(
                        "ebpf-slow:" + dev,
                        "WARN",
                        dev + ": eBPF p99 latency >1s (workload dependent)",
                    )
            if ebpf.get("lost", 0):
                add("ebpf-loss", "UNKNOWN", "eBPF events lost")
    # Prior hardware incidents cannot disappear merely through telemetry failure.
    if any(f["severity"] == "UNKNOWN" for f in findings):
        for key, f in previous.get("active", {}).items():
            if f["severity"] == "CRITICAL" and not any(x["key"] == key for x in findings):
                findings.append(
                    dict(f, message="Unresolved; incomplete telemetry: " + f["message"])
                )
    # Bounded retained incidents: overflow stays explicit, never silently report OK.
    if len(findings) > 1000:
        findings = sorted(findings, key=lambda x: x["severity"] != "CRITICAL")[:999]
        findings.append(
            dict(
                key="overflow",
                severity="UNKNOWN",
                message="Finding limit exceeded; inspect source evidence",
            )
        )
    active = {f["key"]: f for f in findings}
    transitions = [
        dict(f, event="NEW" if k not in previous.get("active", {}) else "UPDATE")
        for k, f in active.items()
        if previous.get("active", {}).get(k) != f
    ]
    transitions += [
        dict(f, event="RECOVERED") for k, f in previous.get("active", {}).items() if k not in active
    ]
    state["active"] = active
    state["history"] = (
        previous.get("history", [])
        + [
            dict(
                at=now,
                transitions=transitions[:50],
                disk_counters={k: v["counters"] for k, v in state["disks"].items()},
            )
        ]
    )[-24:]
    levels = {f["severity"] for f in findings}
    level = next((x for x in ["CRITICAL", "UNKNOWN", "WARN"] if x in levels), "OK")
    report = dict(
        schema=VERSION,
        at=now,
        severity=level,
        exit_code={"OK": 0, "WARN": 1, "CRITICAL": 2, "UNKNOWN": 3}[level],
        findings=findings,
        transitions=transitions,
        disks=dict(
            {
                k: dict(dev=d["dev"], serial=d["serial"], fresh=False)
                for k, d in state["disks"].items()
            },
            **current_details,
        ),
    )
    return report, state


def text_report(report):
    lines = ["DrivesKeeper: " + report["severity"]]
    for disk in report.get("disks", {}).values():
        metrics = disk.get("metrics", {})
        wanted = [
            "percentage_used",
            "available_spare",
            "media_errors",
            "data_bytes_written",
            "data_bytes_read",
            "unsafe_shutdowns",
        ]
        present = [k + "=" + str(metrics[k]) for k in wanted if k in metrics]
        if present:
            lines.append(disk["dev"] + " " + " ".join(present))
    lines += [f["severity"] + " " + f["message"] for f in report["findings"]]
    lines += [t["event"] + " " + t["key"] for t in report["transitions"]]
    return "\n".join(lines) + "\n"


def atomic(path, value, cfg):
    raw = (
        value.encode()
        if isinstance(value, str)
        else (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
    )
    if len(raw) > cfg["max_state"]:
        raise ValueError("Local state/report budget exceeded")
    parent = Path(path).parent
    st = os.statvfs(str(parent))
    if (
        st.f_bavail * st.f_frsize < cfg["reserve_bytes"] + len(raw)
        or st.f_favail < cfg["reserve_inodes"]
    ):
        raise OSError("Not enough free bytes/inodes for safe report/state write")
    fd, tmp = tempfile.mkstemp(prefix=".driveskeeper-", dir=str(parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        d = os.open(str(parent), os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def collect(cfg, previous):
    if not sys.platform.startswith("linux"):
        raise ValueError("Live collection requires Linux")
    s = dict(
        schema=VERSION,
        at=time.time(),
        boot=read("/proc/sys/kernel/random/boot_id"),
        hostname=os.uname().nodename,
        disks={},
        arrays={},
        events=[],
        coverage=[],
        mounts={},
        backoff={},
    )
    deadline = time.monotonic() + cfg["collection_budget"]

    def query(args):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return dict(error="collection budget exhausted")
        return run(args, min(cfg["command_timeout"], remaining), cfg["max_output"])

    query_targets = {}
    for dev in cfg["devices"]:
        if not re.fullmatch(r"/dev/[A-Za-z0-9_./-]+", dev):
            raise ValueError("Invalid device path")
        hint = cfg.get("protocol_hint")
        target = nvme.controller_path(dev)
        if target in query_targets:
            query_targets[target].setdefault("aliases", []).append(dev)
            continue
        old = previous.get("backoff", {}).get(target, previous.get("backoff", {}).get(dev, {}))
        if old.get("until", 0) > s["at"] or (
            old.get("stuck_pid") and Path("/proc/" + str(old["stuck_pid"])).exists()
        ):
            s["disks"][dev] = dict(
                commands={"basic": dict(error="backoff until " + str(old["until"]))}
            )
            s["backoff"][target] = old
            query_targets[target] = s["disks"][dev]
            continue
        cmds = {}
        known_nvme = hint == "nvme" or bool(re.fullmatch(r"/dev/nvme\d+", target))
        basic_args = (
            ["smartctl", "-j=v", "-a", target]
            if known_nvme
            else ["smartctl", "-j", "-n", "standby,3", "-a", target]
        )
        cmds["basic"] = query(basic_args)
        basic = cmds["basic"]
        actual_nvme = nvme.is_device(basic.get("json", {}))
        if (
            not (known_nvme or actual_nvme)
            and not basic.get("error")
            and type(basic.get("rc")) is int
            and not basic["rc"] & 7
        ):
            for name, args in [("statistics", ["-l", "devstat"]), ("phy", ["-l", "sataphy"])]:
                c = query(["smartctl", "-j", "-n", "standby,3"] + args + [target])
                cmds[name] = c
                if c.get("error") or c.get("rc", 0) & 7:
                    if ssd.is_device(basic.get("json", {}), hint) and ssd.unsupported(c, name):
                        continue
                    break
        s["disks"][dev] = dict(
            commands=cmds,
            protocol_hint=hint,
            ssd_profile=cfg.get("ssd_profile", "auto"),
            query_device=target,
            kernel_name=Path(os.path.realpath(dev)).name,
            path=str(
                (Path("/sys/class/block") / Path(os.path.realpath(dev)).name / "device").resolve()
            ),
        )
        query_targets[target] = s["disks"][dev]
        if smart(s["disks"][dev])["problems"]:
            failures = min(old.get("failures", 0) + 1, 8)
            s["backoff"][target] = dict(
                failures=failures, until=s["at"] + min(300 * 2 ** (failures - 1), 21600)
            )
            stuck = next((x["stuck_pid"] for x in cmds.values() if x.get("stuck_pid")), None)
            if stuck:
                s["backoff"][target]["stuck_pid"] = stuck
    for dev in cfg["arrays"]:
        name = Path(dev).name
        p = Path("/sys/class/block") / name / "md"
        d = {k: read(p / k) for k in ["degraded", "sync_action", "array_state", "sync_completed"]}
        c = query(["mdadm", "--detail", "--export", dev])
        props = dict(line.split("=", 1) for line in c.get("stdout", "").splitlines() if "=" in line)
        d["uuid"] = props.get("MD_UUID")
        d["members"] = {x.name: read(x / "state") or "unknown" for x in p.glob("dev-*")}
        s["arrays"][dev] = d
    for path in cfg["mounts"]:
        try:
            st = os.statvfs(path)
            s["mounts"][path] = dict(
                available_bytes=st.f_bavail * st.f_frsize, available_inodes=st.f_favail
            )
        except OSError as e:
            s["mounts"][path] = dict(error=str(e))
    cursor = previous.get("journal_cursor")
    args = ["journalctl", "--no-pager", "-o", "json", "-n", str(cfg["journal_limit"])]
    if cursor:
        args += ["--after-cursor", cursor]
    else:
        args += ["--since", "-24h"]
        s["coverage"].append(
            "Initial journal scan covers only last 24h; older incidents not assessed"
        )
    args += ["_TRANSPORT=kernel", "+", "SYSLOG_IDENTIFIER=smartd"]
    c = query(args)
    if c.get("error") or c.get("rc") != 0:
        s["coverage"].append("Journal unavailable/cursor invalid; explicit rescan required")
    else:
        rows = c.get("stdout", "").splitlines()
        if len(rows) >= cfg["journal_limit"]:
            s["coverage"].append("Journal row limit reached; possible gap")
        for line in rows:
            try:
                e = json.loads(line)
            except ValueError:
                s["coverage"].append("Malformed journal entry")
                continue
            s["journal_cursor"] = e.get("__CURSOR", s.get("journal_cursor"))
            msg = e.get("MESSAGE", "")
            if isinstance(msg, str) and ERROR.search(msg):
                s["events"].append(
                    dict(
                        id=e.get("__CURSOR") or hashlib.sha256(line.encode()).hexdigest(),
                        message=msg[:4000],
                        at=int(e.get("__REALTIME_TIMESTAMP", "0")) / 1e6,
                    )
                )
    return s


def capabilities():
    root = Path("/sys/kernel/tracing/events")
    if not root.exists():
        root = Path("/sys/kernel/debug/tracing/events")
    return dict(
        kernel=os.uname().release,
        btf=Path("/sys/kernel/btf/vmlinux").exists(),
        bcc_biolatency=next(
            (
                str(p)
                for p in [
                    Path("/usr/share/bcc/tools/biolatency"),
                    Path("/usr/sbin/biolatency-bpfcc"),
                ]
                if p.exists()
            ),
            None,
        ),
        tracefs_readable=os.access(str(root), os.R_OK),
        tracepoints={
            n: (root / n / "format").is_file()
            for n in [
                "block/block_rq_issue",
                "block/block_rq_complete",
                "block/block_rq_requeue",
                "scsi/scsi_dispatch_cmd_error",
            ]
        },
        note="Presence is not proof of attach permissions or ABI compatibility; no program attached",
    )


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="driveskeeper",
        description=__doc__,
        epilog="Scheduling: driveskeeper watch --help. Optional tracing: driveskeeper ebpf-sample --help",
    )
    p.add_argument("--version", action="version", version="DrivesKeeper " + __version__)
    p.add_argument("mode", choices=["replay", "once", "capabilities"])
    p.add_argument("--input")
    p.add_argument("--config")
    p.add_argument("--directory", default="./driveskeeper-output")
    p.add_argument(
        "--ebpf-input", help="Optional normalized passive telemetry JSON; does not attach BPF"
    )
    p.add_argument(
        "--firmware-input", help="Recorded WD sense/UEC JSON bound to selected serial/model"
    )
    a = p.parse_args(argv)
    cfg = dict(DEFAULTS)
    if a.config:
        cfg.update(load(a.config))
    if a.mode == "capabilities":
        print(json.dumps(capabilities(), indent=2))
        return 0
    folder = Path(a.directory)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError("State directory must not be a symlink")
    st = folder.stat()
    if st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise ValueError("State directory must be owned by collector and not group/world writable")
    fd = os.open(str(folder / "lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another collector owns the lock")
        state_path = folder / "latest.json"
        previous = load(state_path)["state"] if state_path.exists() else {}
        s = normalize(load(a.input)) if a.mode == "replay" else collect(cfg, previous)
        if a.firmware_input:
            wd.attach(s, load(a.firmware_input))
        if a.ebpf_input:
            s["ebpf"] = load(a.ebpf_input)
        report, state = evaluate(s, previous, cfg)
        # One atomic envelope means report and state cannot disagree after a crash.
        atomic(folder / "latest.txt", text_report(report), cfg)
        atomic(state_path, dict(report=report, state=state), cfg)
        print(text_report(report), end="")
        return report["exit_code"]


def cli(argv=None):
    try:
        return main(argv)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print("DrivesKeeper: UNKNOWN: " + str(e), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(cli())
