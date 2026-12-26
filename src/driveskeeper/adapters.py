"""Platform/topology extension seams. No arbitrary commands accepted from clients."""

import sys
from . import core


class UnsupportedBackend:
    def __init__(self, name):
        self.name = name

    def collect(self, config, previous):
        raise NotImplementedError(self.name + " backend is TODO; no healthy verdict available")


# Explicit stubs: no Linux-specific probes are run on BSD, or via a hardware-RAID placeholder.
class SmartctlBackend:
    def __init__(self, hint):
        self.hint = hint

    def collect(self, config, previous):
        return core.collect(dict(config, protocol_hint=self.hint), previous)


BACKENDS = {
    "openbsd": UnsupportedBackend("OpenBSD"),
    "netbsd": UnsupportedBackend("NetBSD"),
    "freebsd": UnsupportedBackend("FreeBSD"),
    "hardware-raid": UnsupportedBackend("hardware RAID plugin"),
    "nvme": SmartctlBackend("nvme"),
    "ssd-endurance": SmartctlBackend("sata-ssd"),
    "sata-ssd": SmartctlBackend("sata-ssd"),
}


def collect(config, previous, backend="smartctl"):
    platform = next(
        (name for name in ["openbsd", "netbsd", "freebsd"] if sys.platform.startswith(name)), None
    )
    if platform:
        return BACKENDS[platform].collect(config, previous)
    if backend != "smartctl":
        return BACKENDS[backend].collect(config, previous)
    return core.collect(config, previous)


def topology(query=None):
    """Metadata only. LVM/MD maps relationships; it is not extra physical-drive health."""
    if query is None and not sys.platform.startswith("linux"):
        return {
            "schema": 1,
            "severity": "UNKNOWN",
            "sources": {},
            "coverage": ["Topology backend is TODO on this platform"],
        }
    query = query or core.run
    commands = {
        "block": [
            "lsblk",
            "--json",
            "--bytes",
            "--output",
            "NAME,KNAME,PATH,TYPE,PKNAME,WWN,SERIAL,FSTYPE",
        ],
        "physical_volumes": [
            "pvs",
            "--readonly",
            "--reportformat",
            "json",
            "-o",
            "pv_uuid,pv_name,vg_name",
        ],
        "logical_volumes": [
            "lvs",
            "--readonly",
            "--reportformat",
            "json",
            "-o",
            "lv_uuid,lv_path,vg_name,devices",
        ],
    }
    result = {"schema": 1, "coverage": [], "sources": {}}
    for key, args in commands.items():
        response = query(args, timeout=10, limit=1024 * 1024)
        if response.get("error") or response.get("rc") != 0 or "json" not in response:
            result["coverage"].append(key + ": metadata unavailable")
        else:
            result["sources"][key] = response["json"]
    result["severity"] = "UNKNOWN" if result["coverage"] else "OK"
    return result
