# Changelog

## 0.2.0a1

- Standard NVMe health/endurance/error counters and all Critical Warning bits.
- Controller-wide collection, namespace deduplication and exact 128-bit counter handling.
- SATA SSD standard endurance plus model-gated wear/error/spare and host-write units.
- WD Ultrastar sense/UEC imports and independent ShowStop count/history alarms, including unknown CCB reason codes.
- Saved synthetic flash/firmware fixtures and cross-protocol replay tests. No production device access or deployment.

## 0.1.0a1

- Initial DrivesKeeper open-source alpha under MIT.
- SATA/ATA and optional Linux MD metadata collection; standalone disks supported.
- Persistent identity-aware counters, journal findings and explicit UNKNOWN state.
- Bounded commands/state, local reports, locking, backoff and low-space protection.
- Optional installed-BCC histogram adapter and offline fixtures.
- SSD endurance and NVMe backends specified as future work, not claimed as supported.

### Extended alpha work

- Per-device adaptive scheduling, policy reload, bounded heartbeat and SMTP notifications.
- Optional read-only LVM/block topology; HW RAID and BSD backend stubs.
- GUI/Docker SPA reserved with a disabled control contract; no privileged service exposed.

- Added model-bound WD Ultrastar firmware-evidence decoder with explicit unknown CCB9/CCB10 coverage.
