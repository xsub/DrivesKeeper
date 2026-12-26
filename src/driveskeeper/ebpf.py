#!/usr/bin/env python3
"""Optional explicit BCC biolatency adapter. Never called by the normal collector."""

import argparse
import fcntl
import os
import ast
import json
from pathlib import Path
import re
import sys
import time
from driveskeeper.core import DEFAULTS, atomic, run


def parse_histograms(output):
    devices = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        # BCC versions print either JSON or Python dictionary literals for -j.
        try:
            d = json.loads(line)
        except ValueError:
            try:
                d = ast.literal_eval(line)
            except (ValueError, SyntaxError):
                raise ValueError("Unsupported BCC output; no metrics assumed")
        if not isinstance(d, dict) or d.get("val_type") != "msecs":
            raise ValueError("Expected millisecond histogram")
        name = d.get("disk", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("Missing/invalid disk identity")
        buckets = d.get("data")
        if not isinstance(buckets, list):
            raise ValueError("Missing histogram")
        total = slow = 0
        for bucket in buckets:
            low, high, count = (bucket.get(k) for k in ["interval-start", "interval-end", "count"])
            if not all(isinstance(x, int) and x >= 0 for x in [low, high, count]) or low > high:
                raise ValueError("Invalid histogram bucket")
            total += count
            if low > 1000:
                slow += count
        devices["/dev/" + name] = dict(
            observed_histogram_samples=total, long_io_count=slow, buckets=buckets
        )
    return devices


def main(argv=None):
    p = argparse.ArgumentParser(prog="driveskeeper ebpf-sample", description=__doc__)
    p.add_argument("--tool", default="/usr/share/bcc/tools/biolatency")
    p.add_argument("--seconds", type=int, default=10)
    p.add_argument("--directory", default="./driveskeeper-output")
    p.add_argument("--parse", help="Offline BCC output file; does not execute/attach anything")
    a = p.parse_args(argv)
    if not 1 <= a.seconds <= 60:
        raise ValueError("Duration must be 1..60 seconds")
    folder = Path(a.directory)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if folder.is_symlink() or folder.stat().st_uid != os.geteuid() or folder.stat().st_mode & 0o022:
        raise ValueError("Unsafe state directory")
    fd = os.open(str(folder / "ebpf.lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another eBPF sample is active")
        value = dict(
            at=time.time(),
            status="unavailable",
            devices={},
            source="BCC biolatency",
            coverage="Latency histograms only; no error/requeue/timeout/lost-event counters and no lifespan estimate",
        )
        if a.parse is not None:
            with open(a.parse, "rb") as f:
                data = f.read(4 * 1024 * 1024 + 1)
            if len(data) > 4 * 1024 * 1024:
                raise ValueError("BCC output too large")
            output = data.decode()
        else:
            tool = Path(a.tool)
            if not tool.is_absolute() or not tool.is_file():
                raise ValueError("Installed BCC tool absolute path required")
            h = run([str(tool), "--help"], timeout=5)
            if (
                h.get("error")
                or h.get("rc")
                or not all(
                    x in h.get("stdout", "") for x in ["--disks", "--json", "--milliseconds"]
                )
            ):
                raise ValueError("Installed BCC version lacks required interface")
            c = run([str(tool), "-D", "-j", "-m", str(a.seconds), "1"], timeout=a.seconds + 20)
            if c.get("error") or c.get("rc"):
                value["error"] = c.get("error", c.get("stderr", "BCC failed"))
                output = None
            else:
                output = c["stdout"]
        if output is not None:
            value["devices"] = parse_histograms(output)
            value["status"] = (
                "ok"
                if any(x["observed_histogram_samples"] for x in value["devices"].values())
                else "no-samples"
            )
        value["at"] = time.time()
        folder = Path(a.directory)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic(folder / "ebpf.json", value, DEFAULTS)
        print(json.dumps(value, indent=2))
        return 0 if value["status"] == "ok" else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as e:
        print("eBPF UNKNOWN: " + str(e), file=sys.stderr)
        sys.exit(3)
