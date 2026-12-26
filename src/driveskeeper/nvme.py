"""NVMe standard SMART/Health decoding. Consume smartctl JSON, never raw admin commands."""

import json
import os
from pathlib import Path
import re

WARNINGS = {
    0: "spare below threshold",
    1: "temperature outside threshold",
    2: "reliability degraded",
    3: "media read-only",
    4: "volatile-memory backup failed",
    5: "persistent-memory region unreliable/read-only",
}
REQUIRED = [
    "critical_warning",
    "temperature",
    "available_spare",
    "available_spare_threshold",
    "percentage_used",
    "media_errors",
    "num_err_log_entries",
    "data_units_read",
    "data_units_written",
    "unsafe_shutdowns",
    "power_cycles",
    "power_on_hours",
]
OPTIONAL_COUNTERS = [
    "host_reads",
    "host_writes",
    "controller_busy_time",
    "warning_temp_time",
    "critical_comp_time",
    "thermal_mgmt_temperature_1_transition_count",
    "thermal_mgmt_temperature_2_transition_count",
    "thermal_mgmt_temperature_1_total_time",
    "thermal_mgmt_temperature_2_total_time",
]


def integer(data, key, maximum=(1 << 128) - 1):
    """Use verbose smartctl exact decimal strings; never baseline rounded floats."""
    value = data.get(key + "_s", data.get(key))
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,39}", value):
        value = int(value)
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("Missing/invalid/excessively imprecise " + key)
    numeric = data.get(key)
    if key + "_s" in data and type(numeric) is int and numeric != value:
        raise ValueError("Conflicting numeric/exact-string " + key)
    return value


def is_device(data):
    return (
        data.get("device", {}).get("protocol", "").lower() == "nvme"
        or "nvme_smart_health_information_log" in data
    )


def controller_path(device):
    name = Path(os.path.realpath(device)).name
    match = re.fullmatch(r"(nvme\d+)(?:c\d+)?(?:n\d+)?(?:p\d+)?", name)
    if not match:
        return device
    linked = (Path("/sys/class/block") / name / "device").resolve().name
    return "/dev/" + (linked if re.fullmatch(r"nvme\d+", linked) else match.group(1))


def decode(raw):
    command = raw.get("commands", {}).get("basic", {})
    j = command.get("json", {})
    problems = []
    alerts = []
    rc = command.get("rc", command.get("exit", j.get("smartctl", {}).get("exit_status")))
    if command.get("error") or command.get("timeout") or type(rc) is not int or rc < 0 or rc & 7:
        problems.append("NVMe query unavailable: " + str(command.get("error", rc)))
    if type(rc) is int and rc >= 0 and rc & 248:
        alerts.append(
            ("CRITICAL" if rc & 24 else "WARN", "NVMe SMART status bits " + str(rc & 248))
        )
    problems += [
        m.get("string", "smartctl error")
        for m in j.get("smartctl", {}).get("messages", [])
        if m.get("severity") == "error"
    ]
    serial = j.get("serial_number")
    model = j.get("model_name")
    log = j.get("nvme_smart_health_information_log", {})
    if not isinstance(log, dict):
        problems.append("Malformed NVMe health log")
        log = {}
    metrics = {}
    for key in REQUIRED + OPTIONAL_COUNTERS:
        if key not in REQUIRED and key not in log and key + "_s" not in log:
            continue
        try:
            if key == "temperature" and type(log.get(key)) is int and -273 <= log[key] <= 255:
                metrics[key] = log[key]
            else:
                metrics[key] = integer(log, key)
        except ValueError as error:
            problems.append(str(error))
    for key, limit in [
        ("critical_warning", 255),
        ("available_spare", 100),
        ("available_spare_threshold", 100),
        ("percentage_used", 255),
        ("temperature", 255),
    ]:
        if key in metrics and metrics[key] > limit:
            problems.append("Out-of-range NVMe " + key)
            metrics.pop(key)
    # smartctl uses Celsius; no Kelvin/namespace-sector-size guessing.
    if type(j.get("smart_status", {}).get("passed")) is not bool:
        problems.append("NVMe health unavailable")
    if (
        not isinstance(serial, str)
        or not serial.strip()
        or not isinstance(model, str)
        or not model.strip()
    ):
        problems.append("NVMe controller serial/model unavailable")
    if log.get("nsid", -1) not in [-1, 0xFFFFFFFF]:
        problems.append("Namespace-local health log: collect the NVMe controller for global health")
    metrics.update(
        {
            k: metrics[k.replace("_bytes", "_units")] * 512000
            for k in ["data_bytes_read", "data_bytes_written"]
            if k.replace("_bytes", "_units") in metrics
        }
    )
    error_log = j.get("nvme_error_information_log", {})
    if not isinstance(error_log, dict) or not isinstance(error_log.get("table", []), list):
        problems.append("Malformed NVMe error log")
        error_log = {}
    return dict(
        id="nvme:" + json.dumps([model, serial]) if serial and model else None,
        serial=serial,
        kind="nvme",
        profile="nvme-standard-health",
        merged=j,
        attrs={},
        counters={},
        phy={},
        problems=problems,
        alerts=alerts,
        seconds=command.get("seconds", 0),
        metrics=metrics,
        coverage={
            "endurance": "standard NVMe percentage_used",
            "error_details": "available"
            if "nvme_error_information_log" in j
            else "not in capture/smartctl version",
        },
        error_log=error_log,
    )


def assess(d, old, cfg):
    metrics = d["metrics"]
    previous = old.get("metrics", {})
    findings = []

    def add(key, level, message):
        findings.append(dict(key=key, severity=level, message=message))

    warning = metrics.get("critical_warning", 0)
    for bit, label in WARNINGS.items():
        if warning & (1 << bit):
            add("nvme-warning:" + str(bit), "CRITICAL", "Firmware critical warning: " + label)
    if warning & ~0x3F:
        add(
            "nvme-warning:unknown",
            "CRITICAL",
            "Unknown NVMe Critical Warning bits: " + hex(warning & ~0x3F),
        )
    for flag in [
        "media_read_only",
        "reliability_degraded",
        "volatile_memory_backup_failed",
        "persistent_memory_region_unreliable",
    ]:
        if d["merged"].get("smart_status", {}).get("nvme", {}).get(flag) is True:
            add("nvme-firmware:" + flag, "CRITICAL", "Firmware reports " + flag)
    used = metrics.get("percentage_used")
    if used is not None and used >= cfg.get("endurance_warn", 90):
        add(
            "nvme-endurance",
            "CRITICAL" if used >= cfg.get("endurance_critical", 100) else "WARN",
            "Rated endurance used=" + str(used) + "%; not an estimate of remaining operating time",
        )
    spare = metrics.get("available_spare")
    threshold = metrics.get("available_spare_threshold")
    if spare is not None and threshold is not None and (spare < threshold or spare == 0):
        add(
            "nvme-spare",
            "CRITICAL",
            "Available spare=" + str(spare) + "%, threshold=" + str(threshold) + "%",
        )
    for key in [
        "media_errors",
        "num_err_log_entries",
        "unsafe_shutdowns",
        "warning_temp_time",
        "critical_comp_time",
    ] + OPTIONAL_COUNTERS[5:]:
        val = metrics.get(key)
        before = previous.get(key)
        if val is None:
            continue
        if key == "media_errors" and val:
            add("nvme-media", "CRITICAL", "Lifetime media/data-integrity errors=" + str(val))
        if before is not None and val < before:
            add("reset:nvme:" + key, "WARN", "NVMe counter decreased: " + key)
        if before is not None and val > before:
            level = "CRITICAL" if key in ["media_errors", "critical_comp_time"] else "WARN"
            if key == "num_err_log_entries":
                continue  # classified separately below, not all entries are device faults.
            add("growth:nvme:" + key, level, key + " increased by " + str(val - before))
    entries = d["error_log"].get("table", [])
    benign = []
    unclassified = []
    for entry in entries:
        if not isinstance(entry, dict):
            add("nvme-error:invalid", "UNKNOWN", "Malformed NVMe error entry")
            continue
        status = entry.get("status_field", {})
        if not isinstance(status, dict):
            unclassified.append(entry)
            continue
        typ = status.get("status_code_type")
        code = status.get("status_code")
        if typ is None or code is None:
            value = status.get("value")
            if type(value) is int:
                typ = (value >> 8) & 7
                code = value & 255
        if typ == 0 and code in [0, 1, 2]:
            benign.append(entry)
            continue
        if typ == 2:
            add(
                "nvme-error:media",
                "CRITICAL",
                "NVMe error log records a media/data-integrity status",
            )
        elif typ == 0 and code == 6:
            add("nvme-error:internal", "CRITICAL", "NVMe error log records internal device failure")
        else:
            unclassified.append(entry)
    count = metrics.get("num_err_log_entries", 0)
    if count and (not entries or unclassified):
        add(
            "nvme-error-log",
            "WARN",
            "Error Information entries="
            + str(count)
            + "; unclassified details, not automatically media damage",
        )
    if count > previous.get("num_err_log_entries", count) and (not entries or unclassified):
        add(
            "growth:nvme:error-log",
            "WARN",
            "Error Information count increased; inspect status codes",
        )
    return findings
