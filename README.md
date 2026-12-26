<p align="center">
  <img src="https://raw.githubusercontent.com/xsub/DrivesKeeper/main/assets/driveskeeper-icon.png?v=copper-unified-2" width="224" height="224" alt="DrivesKeeper: a friendly charcoal guardian with matching copper HDD platters and NAND chips">
</p>

# DrivesKeeper

[![CI](https://github.com/xsub/DrivesKeeper/actions/workflows/ci.yml/badge.svg)](https://github.com/xsub/DrivesKeeper/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Lightweight disk diagnostics and monitoring.**

DrivesKeeper correlates disk counters, query failures, kernel logs and optional Linux MD RAID state. A disk can report `SMART PASSED` while commands time out and read-recovery counters climb. DrivesKeeper makes those symptoms visible.

**Alpha software.** Current collection supports SATA/ATA disks, standard NVMe controller health/endurance and Linux MD. Standalone disks do not require RAID. Model-aware SATA SSD wear/error decoding is included; unsupported private vendor metrics remain explicit coverage gaps. Optional eBPF observes block-I/O latency; it does not predict remaining drive life.

[Polski](docs/README.pl.md) · [Design](docs/design.md) · [eBPF](docs/ebpf.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)

## Quick start: offline, no device access

Python 3.8 or newer on a POSIX system:

```sh
git clone https://github.com/xsub/DrivesKeeper.git
cd DrivesKeeper
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/driveskeeper --version
.venv/bin/driveskeeper replay \
  --input tests/fixtures/native-sample.json \
  --directory /tmp/driveskeeper-demo
```

The synthetic sample deliberately returns **exit code 2 / CRITICAL despite SMART PASSED**. It contains invented identifiers, not a production server dump. No server, disk, BPF program or application is accessed during replay.

## What it checks

- SMART health, thresholds, selected ATA attributes and smartctl's exit-status bitmask;
- ATA Device Statistics: read recovery, resets, uncorrectable errors and CRC;
- SATA PHY counters, missing telemetry and slow metadata queries;
- kernel/smartd timeout, read-error, reset and NCQ-disabled messages;
- optional MD degraded/faulty members, missing arrays and stalled recovery;
- free space/inodes and bounded local state/report writes;
- optional BCC latency histograms, explicitly requested by the operator.

It tracks disks by WWN/serial and MD arrays by UUID, rather than treating `/dev/sdb` as an identity. Query errors are **UNKNOWN**, not a healthy new baseline. A previously confirmed critical finding is retained when telemetry becomes incomplete. Historical log events are distinguished from fresh ones and retained for review.

## Reports and exit codes

Each cycle prints a text report and writes to a private directory:

- `latest.json`: authoritative atomic envelope containing report and persistent state;
- `latest.txt`: human-readable derivative of the same report;
- `lock`: prevents overlapping cycles.

| Code | State |
|---|---|
| 0 | OK |
| 1 | WARN |
| 2 | CRITICAL |
| 3 | UNKNOWN |

CRITICAL takes precedence over UNKNOWN. NEW/UPDATE/RECOVERED describe changes to individual findings, not proof that physical hardware has been repaired. State keeps bounded history rather than an unlimited append-only log. The text derivative can be one generation ahead of the JSON envelope if a write is interrupted.

## Live collection: Linux only

Review `examples/config.json` and configure the complete device inventory, expected identities, arrays and mounts. Set `"arrays": []` for standalone disks. Defaults do **not** automatically discover every drive/controller; they monitor `/dev/sda`, no arrays, and `/`.

After installing into an administrator-controlled virtual environment:

```sh
sudo /opt/driveskeeper/venv/bin/driveskeeper once \
  --config /etc/driveskeeper.json \
  --directory /var/lib/driveskeeper
```

Requires the existing `smartctl` JSON interface (target: 7.1), `mdadm` for MD, journalctl and sysfs. Commands query metadata only. DrivesKeeper does not issue self-tests, firmware updates, surface scans, resets, cache changes, RAID management commands or generated I/O. `-n standby,3` avoids intentionally waking sleeping ATA disks; unavailable readings remain UNKNOWN.

There is a command deadline, output limit, collection budget and exponential retry backoff. An uninterruptible kernel task cannot always be killed: a surviving query PID suppresses further queries for that device until it disappears. See [operational limits](docs/operations.md).

Inactive systemd/cron examples are provided. Nothing enables itself. Use a timer **or** cron, not both. The `watch` scheduler supports opt-in SMTP notifications using administrator-owned configuration; there is no webhook, remote control service or automatic repair. Arrange independent monitoring of missed cycles and verify notification delivery separately.

## Per-drive schedules and adaptive observation

```sh
# Offline demonstration: no device work and NO email, even if enabled in the policy.
driveskeeper watch --policy examples/monitor-policy.json \
  --replay tests/fixtures/native-sample.json --cycles 1 \
  --directory /tmp/driveskeeper-watch-demo

# Future live use after reviewing administrator-owned policy:
sudo driveskeeper watch --policy /etc/driveskeeper/monitor-policy.json \
  --directory /var/lib/driveskeeper
```

Each selected device has its own interval, minimum interval and enabled/adaptive flags. Fresh counter growth shortens metadata intervals in bounded steps. Three stable observations relax the interval; a persistent critical state retains at least an elevated observation level. **Timeouts and telemetry backoff take precedence**: a drive that stops responding is not hammered with increasingly heavy commands. No surface tests or extra generated I/O are added.

One scheduler polls due devices sequentially, avoiding overlapping diagnostic processes. Policy edits reload from the same service-owned, non-symlink file; GUI input is not accepted. State writes are bounded and idle scheduling passes do not fsync every second. `schedule.json` records per-device next times, reasons, status and mail delivery state. Use watch **or** once+timer, not both in the same state directory.

SMTP is disabled by default; see `examples/smtp.example.json` and [scheduler operations](docs/scheduling.md). It requires TLS/STARTTLS, fixed recipients and optional credentials from the service environment. Changes and recoveries are deduplicated/cooldown-limited; worsening counters can trigger a periodic reminder. Offline replay suppresses delivery unconditionally. No test sent real mail.

Optional `topology.enabled` performs bounded, read-only `lsblk`/LVM metadata queries at most hourly. It maps LVM/block relationships; it does not treat an LV as another physical disk or automatically add all PVs to monitoring. Missing LVM tools mean incomplete topology, not a healthy storage stack. HW RAID and OpenBSD/NetBSD/FreeBSD are explicit backend stubs, not working collectors.

The future GUI/control boundary is reserved at [GUI/Docker_SPA](GUI/Docker_SPA/README.md). It deliberately contains only documentation and a disabled stub: no dashboard, socket API, host mounts or privileged container is started.

## SATA SSD

Standard endurance plus model-gated wear, reserve, error and host-write counters are supported. WD packed attributes are not guessed into life percentages. See [SATA SSD sources, units and model limits](docs/sata-ssd.md).

## NVMe

Standard NVMe firmware warnings, endurance, spare and error counters are supported. Collection uses controller-wide health and coalesces namespaces rather than duplicating physical-drive counters. See [NVMe scope, exact counters and fixtures](docs/nvme.md).

## WD firmware faults

Selected, documented Ultrastar ShowStop/UEC and sense codes can be decoded from saved evidence with `driveskeeper firmware`. Model/serial binding prevents applying a capture to a different disk. CCB9/CCB10 profiles remain explicit UNKNOWN until model-specific mappings are supplied. No private service-mode commands are sent. See [WD decoder scope and examples](docs/wd-firmware.md).

## Optional eBPF

```sh
driveskeeper capabilities
# Explicit live tracing, only after host compatibility and overhead have been checked:
sudo driveskeeper ebpf-sample \
  --tool /usr/share/bcc/tools/biolatency --seconds 10 \
  --directory /var/lib/driveskeeper
sudo driveskeeper once --config /etc/driveskeeper.json \
  --directory /var/lib/driveskeeper \
  --ebpf-input /var/lib/driveskeeper/ebpf.json
```

`capabilities` only reads metadata. `ebpf-sample` is a separate opt-in wrapper around **installed BCC biolatency**, not part of normal polling. It samples existing I/O for a bounded interval without generating disk traffic. No BCC source is bundled. JSON and historical Python-dictionary output are parsed without `eval`.

The adapter provides coarse latency histograms, not accurate p99, request-error counts, complete loss accounting, NAND wear or remaining lifespan. Direct SATA/SCSI probes and continuous eBPF collection are not implemented. Compatibility with a particular Linux 5.4/BCC installation must be tested separately. [Details](docs/ebpf.md).

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Tests are self-contained and use synthetic fixtures: no root, real disks, network, running RAID or BPF attachment. They cover counter changes/resets, identity changes, SMART bitmasks, unknown data, degraded/stalled MD, journal deduplication/gaps, disk-full handling, locks, bounded commands, and optional BPF telemetry.

## Scope and limitations

This does not detect every failure or replace backups. Thresholds are configurable operational heuristics, not manufacturer failure thresholds. A stable counter while a disk is idle is not proof of health. Host telemetry cannot conclusively distinguish drive, SATA cable, port and power faults. Unsupported SCSI/hardware-RAID telemetry is not silently declared healthy.

Full vendor-specific SSD/BSD support, selective incident acknowledgement, continuous eBPF telemetry, advanced notification routing and lossless journal backfill remain [roadmap items](ROADMAP.md). Do not deploy this alpha as the sole protection for important data.
