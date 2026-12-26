# Roadmap

## Before production use

- Validate runtime on Python 3.8/Linux 5.4 with smartctl 7.1 and healthy test devices.
- Validate target BCC/kernel/header combinations and tracing overhead separately.
- Selectively acknowledge retained incidents without deleting counter history.
- Backfill journal gaps after rotation while preserving visible coverage warnings.
- Expand notification routing beyond opt-in SMTP; add durable delivery queues and independent missed-cycle monitoring.

## Drive backends

- **HDD:** refine model-aware counter policies and peer comparisons.
- **SATA SSD:** extend the implemented standard/model-gated backend with more verified models and private vendor fields; retain unknown coverage instead of guessing TBW units.
- **NVMe:** standard health/endurance/error counters and controller deduplication are implemented. Future work: reviewed private vendor logs and additional model/firmware integration captures.
- **Optional arrays:** Linux MD first; other software/hardware RAID needs separate adapters and test data.

## Passive telemetry

- Separate queue time from device/driver completion time.
- Optional error, requeue and timeout adapters with explicit loss accounting.
- Stable tracepoints first; direct libATA kprobes only for validated kernel builds.
- No remaining-life predictions from latency alone, no generated disk workload, no automatic remediation.

## Platform and control architecture

- OpenBSD, NetBSD and FreeBSD backends are explicit disabled stubs. Reuse platform metadata tools where suitable; validate device naming, identity and privilege models separately. Linux eBPF/sysfs must not be assumed portable.
- LVM/block topology mapping is implemented; thin-pool, cache and snapshot capacity health needs a dedicated backend.
- HW RAID exposes an extension seam/stub; vendor adapters must have fixed metadata-only operations and tests, never a generic command runner.
- GUI/Docker SPA and a narrowly scoped privilege broker remain TODO-only architecture stubs. No active API is part of this release.
