"""Documented Ultrastar sense/UEC decoding. No drive commands or service-mode access."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import time

HC580 = "wd-hc580-sas-1.2"
HC650 = "wd-hc650-sata-1.3"
PROFILES = {
    HC580: r"(?:WDC |HGST )?WUH7224(?:22|24)AL520[14]",
    HC650: r"(?:WDC |HGST )?WSH722020ALN6L[14]",
}
# Facts from the public model specifications, not a copied proprietary code database.
UEC = {
    "FF24": "ShowStop during EPO",
    "FF27": "ShowStop during EPO replay",
    "FF22": "Indirection replay failed",
    "FF61": "Uncorrectable flash ECC error",
}
SENSE = {
    (3, 0x32, 1): "Layout manager ShowStop",
    (3, 0x31, 1): "Indirection system failure",
    (4, 0x44, 0): "Internal target failure",
    (4, 0x45, 0): "Helium leak alert",
}


def profile_for(model):
    return next((p for p, pattern in PROFILES.items() if re.fullmatch(pattern, model)), None)


def sense(data, uec_supported=False):
    if not isinstance(data, str) or len(data) > 512 or not re.fullmatch(r"[0-9a-fA-F\s]+", data):
        raise ValueError("Expected bounded hexadecimal SCSI sense bytes")
    raw = bytes.fromhex(data)
    if len(raw) < 8:
        raise ValueError("Truncated sense header")
    total = 8 + raw[7]
    if total > len(raw):
        raise ValueError("Truncated sense payload")
    kind = raw[0] & 0x7F
    result = {}
    if kind in [0x70, 0x71]:
        if total < 14:
            raise ValueError("Truncated fixed sense")
        result.update(sense_key=raw[2] & 0xF, asc=raw[12], ascq=raw[13])
        if uec_supported and total >= 22:
            result["uec"] = raw[20:22].hex().upper()
    elif kind in [0x72, 0x73]:
        result.update(sense_key=raw[1] & 0xF, asc=raw[2], ascq=raw[3])
        index = 8
        while index < total:
            if index + 2 > total or index + 2 + raw[index + 1] > total:
                raise ValueError("Truncated sense descriptor")
            if uec_supported and raw[index] == 0x80:
                if raw[index + 1] != 2:
                    raise ValueError("Unexpected WD UEC descriptor length")
                result["uec"] = raw[index + 2 : index + 4].hex().upper()
            index += 2 + raw[index + 1]
    else:
        raise ValueError("Unsupported sense response code")
    return result


def decode(payload, model=None, serial=None):
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        raise ValueError("Unsupported firmware evidence schema")
    model = model or payload.get("model", "")
    serial = serial or payload.get("serial")
    if not serial or payload.get("serial") != serial or payload.get("model") != model:
        raise ValueError("Firmware evidence model/serial mismatch")
    if (
        not isinstance(payload.get("captured_at"), (int, float))
        or type(payload["captured_at"]) is bool
        or not math.isfinite(payload["captured_at"])
        or payload["captured_at"] < 0
    ):
        raise ValueError("Firmware evidence needs numeric captured_at")
    requested = payload.get("profile")
    matched = profile_for(model)
    if requested not in [None, HC580, HC650, "wd-ccb9", "wd-ccb10"]:
        raise ValueError("Unknown WD profile")
    if requested in PROFILES and requested != matched:
        raise ValueError("WD profile does not match the documented model")
    profile = requested or matched
    notes = []
    records = payload.get("records")
    if not isinstance(records, list) or len(records) > 256:
        raise ValueError("Expected at most 256 records")
    if profile not in PROFILES:
        notes.append(
            "CCB9/CCB10-specific code mapping is unavailable; no cross-family UEC interpretation"
        )
    total = payload.get("showstop_count")
    if total is not None and (type(total) is not int or total < 0):
        raise ValueError("Invalid cumulative ShowStop count")
    observed = 0
    findings = []
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError("Invalid firmware record")
        count = rec.get("count", 1)
        if type(count) is not int or count < 0:
            raise ValueError("Invalid record count")
        if not count:
            continue
        fields = sense(rec["sense_hex"], profile == HC580) if "sense_hex" in rec else {}
        for k in ["sense_key", "asc", "ascq"]:
            if k in rec:
                v = rec[k]
                if type(v) is not int or not 0 <= v <= 255:
                    raise ValueError("Invalid sense field")
                if k in fields and fields[k] != v:
                    raise ValueError("Conflicting sense fields")
                fields[k] = v
        code = rec.get("uec", fields.get("uec"))
        if code is not None:
            if not isinstance(code, str) or not re.fullmatch(r"(?:0x)?[0-9a-fA-F]{4}", code):
                raise ValueError("Invalid UEC")
            code = (code[2:] if code.startswith("0x") else code).upper()
            if fields.get("uec") not in [None, code]:
                raise ValueError("Conflicting WD UEC")
        triplet = tuple(fields.get(k) for k in ["sense_key", "asc", "ascq"])
        description = (
            UEC.get(code) if profile == HC580 else SENSE.get(triplet) if profile == HC650 else None
        )
        is_showstop = rec.get("event_type") == "showstop" or bool(
            description and "showstop" in description.lower()
        )
        if is_showstop:
            observed += count
        if is_showstop and not description:
            level = "CRITICAL"
            message = "Recorded ShowStop; reason code is unmapped, event remains a fault indicator"
        elif description:
            level = "CRITICAL"
            message = (
                "Recorded WD firmware fault: "
                + description
                + "; inspect current drive state separately"
            )
        elif code not in [None, "0000"] or any(v is not None and v != 0 for v in triplet):
            level = "UNKNOWN"
            message = "Unmapped WD firmware code; no healthy verdict inferred"
        elif fields or code == "0000":
            continue
        else:
            raise ValueError("Empty firmware record")
        eid = hashlib.sha256(
            json.dumps(
                {"profile": profile, "code": code, "sense": triplet}, sort_keys=True
            ).encode()
        ).hexdigest()[:16]
        findings.append(
            dict(
                key="firmware:" + eid,
                severity=level,
                message=message,
                uec=code,
                sense=list(triplet),
            )
        )
    if total is not None and total < observed:
        notes.append(
            "Inconsistent cumulative ShowStop count; not baselined, positive events remain faults"
        )
        total = None
    count = total if total is not None else observed
    if count:
        findings.append(
            dict(
                key="firmware:showstop-count",
                severity="CRITICAL",
                message="Recorded ShowStops="
                + str(count)
                + (" (reported cumulative)" if total is not None else " (supplied records only)"),
            )
        )
    if not records:
        notes.append("No firmware records supplied; absence is not a hardware health check")
    return dict(
        profile=profile,
        showstop_count=total,
        observed_showstop_count=observed,
        serial=serial,
        model=model,
        captured_at=payload["captured_at"],
        findings=findings,
        coverage=notes,
        acquisition="imported evidence only; no service-mode commands",
    )


def track(decoded, previous=None):
    previous = previous or {}
    if previous and (
        previous.get("serial") != decoded["serial"] or previous.get("model") != decoded["model"]
    ):
        raise ValueError("Firmware tracking identity mismatch")
    if previous and decoded["captured_at"] < previous.get("captured_at", 0):
        return previous, [
            dict(
                key="firmware-order",
                severity="UNKNOWN",
                message="Older firmware capture did not replace count history",
            )
        ]
    result = {
        k: decoded[k]
        for k in [
            "profile",
            "serial",
            "model",
            "captured_at",
            "showstop_count",
            "observed_showstop_count",
        ]
    }
    count = decoded["showstop_count"]
    before = previous.get("showstop_count")
    findings = []
    result["had_showstop"] = bool(
        previous.get("had_showstop") or count or decoded["observed_showstop_count"]
    )
    if count is not None and before is not None and count != before:
        findings.append(
            dict(
                key="growth:wd-showstop" if count > before else "reset:wd-showstop",
                severity="CRITICAL" if count > before else "WARN",
                message="Cumulative ShowStops " + str(before) + " -> " + str(count),
            )
        )
    if count is None:
        result["showstop_count"] = before
    if result["had_showstop"]:
        findings.append(
            dict(
                key="firmware:showstop-history",
                severity="CRITICAL",
                message="ShowStops have been observed on this identity; reset/empty log is not proof of repair",
            )
        )
    return result, findings


def attach(snapshot, payload):
    matched = []
    for raw in snapshot.get("disks", {}).values():
        basic = raw.get("commands", {}).get("basic", {}).get("json", {})
        if basic.get("serial_number") == payload.get("serial") and basic.get(
            "model_name"
        ) == payload.get("model"):
            raw["vendor_firmware"] = payload
            matched.append(raw)
    if len(matched) != 1:
        raise ValueError("Firmware evidence must match exactly one selected model/serial")


def main(argv=None):
    from . import core

    parser = argparse.ArgumentParser(prog="driveskeeper firmware", description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--directory", default="./driveskeeper-output")
    args = parser.parse_args(argv)
    payload = core.load(args.input)
    decoded = decode(payload)
    findings = decoded["findings"] + [
        dict(key="firmware-coverage:" + n, severity="UNKNOWN", message=n)
        for n in decoded["coverage"]
    ]
    if payload["captured_at"] > time.time() + 300:
        findings.append(
            dict(key="firmware-time", severity="UNKNOWN", message="Future-dated firmware evidence")
        )
    level = next(
        (x for x in ["CRITICAL", "UNKNOWN", "WARN"] if any(f["severity"] == x for f in findings)),
        "UNKNOWN",
    )
    code = {"CRITICAL": 2, "UNKNOWN": 3, "WARN": 1}[level]
    report = dict(
        schema=1,
        at=time.time(),
        severity=level,
        exit_code=code,
        findings=findings,
        transitions=[],
        firmware=decoded,
    )
    directory = Path(args.directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    import os

    if (
        directory.is_symlink()
        or directory.stat().st_uid != os.geteuid()
        or directory.stat().st_mode & 0o022
    ):
        raise ValueError("Unsafe report directory")
    import fcntl

    fd = os.open(str(directory / "lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another collector owns the firmware lock")
        previous = (
            core.load(directory / "firmware.json").get("tracking", {})
            if (directory / "firmware.json").exists()
            else {}
        )
        tracking, changes = track(decoded, previous)
        report["tracking"] = tracking
        report["findings"] += changes
        if tracking.get("had_showstop"):
            report.update(severity="CRITICAL", exit_code=2)
        elif any(f["severity"] == "UNKNOWN" for f in report["findings"]):
            report.update(severity="UNKNOWN", exit_code=3)
        core.atomic(directory / "firmware.json", report, core.DEFAULTS)
        core.atomic(directory / "firmware.txt", core.text_report(report), core.DEFAULTS)
    print(core.text_report(report), end="")
    return report["exit_code"]
