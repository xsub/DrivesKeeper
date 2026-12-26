"""SATA SSD indicators with explicit units and model-gated vendor semantics."""

import re
from . import nvme

PROFILES = {
    "wd-sandisk": r"(?:WDC )?WDS[A-Z0-9-]+|WD (?:Blue|Green|Red) .+|SanDisk SDSSD[A-Z0-9 .-]+",
    "samsung-sata": r"Samsung SSD (?:8[4567]0|845DC|850|860|870).+",
    "micron-client": r"(?:Crucial_)?CT[A-Z0-9]+(?:MX|BX)[0-9A-Z]+|Crucial_CT.+(?:MX|BX).+|Micron_[A-Z0-9_]+",
    "intel-sata": r"INTEL SSD[A-Z0-9 ]+",
}
WEAR = {
    "samsung-sata": (177, {"Wear_Leveling_Count"}),
    "micron-client": (
        202,
        {"Percent_Lifetime_Remain", "Percent_Lifetime_Remaining", "Percent_Lifetime_Used"},
    ),
    "intel-sata": (233, {"Media_Wearout_Indicator"}),
}
ERROR_NAMES = {
    "Program_Fail_Count": "program_failures",
    "Program_Fail_Cnt_Total": "program_failures",
    "Erase_Fail_Count": "erase_failures",
    "Erase_Fail_Count_Total": "erase_failures",
    "Reported_Uncorrect": "uncorrectable_errors",
    "Uncorrectable_Error_Cnt": "uncorrectable_errors",
    "Offline_Uncorrectable": "uncorrectable_errors",
    "Current_Pending_Sector": "pending_sectors",
    "Reallocated_Sector_Ct": "reallocated_blocks",
    "Reallocated_Sector_Count": "reallocated_blocks",
    "Grown_Bad_Blocks": "grown_bad_blocks",
    "Runtime_Bad_Block": "grown_bad_blocks",
    "UDMA_CRC_Error_Count": "interface_crc_errors",
    "SATA_CRC_Error_Count": "interface_crc_errors",
    "Unexpected_Power_Loss": "unsafe_shutdowns",
    "Unexpect_Power_Loss_Ct": "unsafe_shutdowns",
    "Unsafe_Shutdown_Count": "unsafe_shutdowns",
    "End-to-End_Error": "end_to_end_errors",
}
UNITS = {
    "Host_Writes_GiB": ("data_bytes_written", 2**30),
    "Total_Writes_GiB": ("data_bytes_written", 2**30),
    "Host_Reads_GiB": ("data_bytes_read", 2**30),
    "Total_Reads_GiB": ("data_bytes_read", 2**30),
    "Host_Writes_32MiB": ("data_bytes_written", 32 * 2**20),
    "Host_Reads_32MiB": ("data_bytes_read", 32 * 2**20),
}


def is_device(j, hint=None):
    return (type(j.get("rotation_rate")) is int and j["rotation_rate"] == 0) or hint in [
        "sata-ssd",
        "ssd-endurance",
    ]


def unsupported(command, name):
    if command.get("error") or command.get("timeout"):
        return False
    if command.get("rc") != 4:
        return False
    messages = " ".join(
        m.get("string", "") for m in command.get("json", {}).get("smartctl", {}).get("messages", [])
    )
    label = "Device Statistics" if name == "statistics" else "SATA Phy"
    return bool(re.search(re.escape(label) + r".*(?:not supported|unsupported)", messages, re.I))


def enrich(d, hint="auto"):
    j = d["merged"]
    model = j.get("model_name", "")
    attrs = d["attrs"]
    stats = d["counters"]
    metrics = {}
    notes = []
    matched = next((k for k, p in PROFILES.items() if re.fullmatch(p, model, re.I)), None)
    profile = matched or "standard"
    if hint != "auto" and hint != profile:
        notes.append("Requested SSD profile does not match model")
        matched = None
        profile = "unmatched"
    source = None
    if "Percentage Used Endurance Indicator" in stats:
        v = stats["Percentage Used Endurance Indicator"]
        if type(v) is int and 0 <= v <= 255:
            metrics["percentage_used"] = v
            source = "ATA Device Statistics page 7"
        else:
            notes.append("Invalid standard SSD endurance statistic")
    elif "endurance_used" in j:
        v = j["endurance_used"].get("current_percent")
        if type(v) is int and 0 <= v <= 255:
            metrics["percentage_used"] = v
            source = "smartctl endurance_used"
        else:
            notes.append("Invalid decoded SSD endurance field")
    elif matched in WEAR:
        number, names = WEAR[matched]
        a = attrs.get(str(number), {})
        if a.get("name") in names:
            v = a.get("value")
            if type(v) is int and 0 <= v <= 100:
                metrics["percentage_used"] = 100 - v if matched != "intel-sata" or v > 1 else 100
                metrics["remaining_endurance_indicator"] = v
                source = matched + " normalized attribute " + str(number)
            else:
                notes.append("Invalid normalized SSD wear indicator")
    if source is None:
        notes.append(
            "Endurance percentage unavailable: no verified statistic/model mapping; not assumed zero"
        )
    for number, a in attrs.items():
        name = a.get("name", "")
        if name in UNITS:
            metric, scale = UNITS[name]
            try:
                metrics[metric] = nvme.integer(a.get("raw", {}), "value", 2**64 - 1) * scale
            except ValueError:
                notes.append("Invalid byte-volume counter " + name)
        elif matched == "samsung-sata" and number == "241" and name == "Total_LBAs_Written":
            try:
                metrics["data_bytes_written"] = (
                    nvme.integer(a.get("raw", {}), "value", 2**64 - 1) * 512
                )
            except ValueError:
                notes.append("Invalid Samsung host-write counter")
        # WD 230 and 233 are intentionally NOT generalized into life percentages.
        if name in ERROR_NAMES:
            try:
                metrics[ERROR_NAMES[name]] = nvme.integer(a.get("raw", {}), "value", 2**64 - 1)
            except ValueError:
                notes.append("Invalid SSD error counter " + name)
        if matched and name in ["Available_Reservd_Space", "Available_Reserved_Space"]:
            value = a.get("value")
            if type(value) is int and 0 <= value <= 100:
                metrics["available_spare"] = value
    if matched == "samsung-sata":
        a = attrs.get("179", {})
        if (
            a.get("name") == "Used_Rsvd_Blk_Cnt_Tot"
            and type(a.get("value")) is int
            and 0 <= a["value"] <= 100
        ):
            metrics["available_spare"] = a["value"]
    logical = j.get("logical_block_size")
    if type(logical) is int and 512 <= logical <= 65536 and logical & (logical - 1) == 0:
        for name, metric in [
            ("Logical Sectors Written", "data_bytes_written"),
            ("Logical Sectors Read", "data_bytes_read"),
        ]:
            value = stats.get(name)
            if type(value) is int and value >= 0:
                metrics[metric] = value * logical
    summary = j.get("ata_smart_error_log", {}).get("summary", {})
    if type(summary.get("count")) is int and summary["count"] >= 0:
        metrics["ata_error_log_entries"] = summary["count"]
    d.update(
        kind="sata-ssd",
        profile=profile,
        metrics=metrics,
        coverage=dict(
            endurance=source or "unavailable",
            host_writes="available"
            if "data_bytes_written" in metrics
            else "unavailable (raw attributes retained)",
            notes=notes,
        ),
    )
    if type(j.get("rotation_rate")) is int and j["rotation_rate"] > 0:
        d["problems"].append("SATA SSD backend selected for a rotating disk")
    return d


def assess(d, old, cfg):
    metrics = d["metrics"]
    before = old.get("metrics", {})
    findings = []

    def add(key, level, message):
        findings.append(dict(key=key, severity=level, message=message))

    for note in d["coverage"].get("notes", []):
        add("ssd-coverage:" + note, "UNKNOWN", note)
    used = metrics.get("percentage_used")
    if used is not None and used >= cfg.get("endurance_warn", 90):
        add(
            "ssd-endurance",
            "CRITICAL" if used >= cfg.get("endurance_critical", 100) else "WARN",
            "Rated endurance used=" + str(used) + "%; not a remaining-time prediction",
        )
    spare = metrics.get("available_spare")
    if spare is not None and spare <= cfg.get("ssd_spare_warn", 10):
        add(
            "ssd-spare",
            "CRITICAL" if spare == 0 else "WARN",
            "SSD available spare indicator=" + str(spare) + "%",
        )
    for key in set(ERROR_NAMES.values()):
        value = metrics.get(key)
        prior = before.get(key)
        if value is None:
            continue
        critical = key in ["uncorrectable_errors", "pending_sectors", "end_to_end_errors"]
        if value and key != "unsafe_shutdowns":
            add(
                "ssd-history:" + key,
                "CRITICAL" if critical else "WARN",
                "SSD " + key + "=" + str(value),
            )
        if prior is not None and value < prior:
            add("reset:ssd:" + key, "WARN", "SSD counter decreased: " + key)
        if prior is not None and value > prior:
            add(
                "growth:ssd:" + key,
                "WARN" if key in ["unsafe_shutdowns", "interface_crc_errors"] else "CRITICAL",
                key + " increased by " + str(value - prior),
            )
    if (
        used is not None
        and before.get("percentage_used") is not None
        and used < before["percentage_used"]
    ):
        add(
            "reset:ssd:endurance",
            "WARN",
            "SSD endurance percentage decreased; inspect reset/profile changes",
        )
    return findings


def ata_firmware_findings(j):
    """ATA Device Fault is a documented status bit, not an invented vendor wear flag."""
    found = []
    for section in ["summary", "extended"]:
        part = j.get("ata_smart_error_log", {}).get(section, {})
        for record in part.get("table", []):
            status = record.get("completion_registers", {}).get("status")
            if type(status) is int and status & 0x20:
                found.append(
                    dict(
                        key="ata-device-fault",
                        severity="CRITICAL",
                        message="Recorded ATA Device Fault status in error log",
                    )
                )
    return found
