# NVMe health and endurance

The NVMe backend uses the standard SMART/Health Information log through existing **smartctl JSON**. It supports the 7.1 log shape and newer optional fields. It does not depend on NVMe vendor identity for standard firmware warnings. Vendor-private telemetry, namespace-local health and proprietary firmware internals are not silently treated as covered.

## Collection and identity

Select a controller or one of its namespaces. Live collection resolves normal Linux namespace paths to the controller character device, requests `smartctl -j=v -a`, and observes broadcast/controller health. No `-n`, ATA Device Statistics or SATA PHY commands are issued to known NVMe devices. Multiple paths for one controller are coalesced within collection; the watch policy rejects two observation IDs for the same controller. One controller has one global health schedule, not separate duplicated lifetime counters per namespace.

Identity uses model plus controller serial. A namespace EUI-64 is not assumed to be a controller-wide identity. Conflicting captures of the same controller are UNKNOWN; identical aliases do not double-count. A namespace-specific health log is explicitly incomplete for controller-level monitoring.

## Indicators

- All defined Critical Warning bits: spare, temperature, reliability, read-only media, volatile-memory backup and persistent-memory health. Unknown set bits are also CRITICAL.
- Available spare versus its threshold and exhaustion.
- Estimated percentage of rated endurance used: configurable WARN 90 / CRITICAL 100 defaults. Values above 100 can be valid. This is a replacement-planning threshold, not an instantaneous failure prediction or remaining-hours estimate.
- Media/data-integrity errors: existing errors and fresh increases remain critical regardless of a PASSED summary.
- Unsafe shutdowns, warning/critical temperature exposure and optional thermal-management counters: deltas and counter resets.
- Host data/read-write command counts, power cycles/hours and busy time when provided.
- Error Information statuses: unsupported opcode/invalid-field command entries are not automatically media failures. Media/data-integrity and internal device statuses are severe; unclassified/missing details remain visible.

Required missing, malformed, boolean or rounded floating-point counters are UNKNOWN. `-j=v` preserves exact decimal strings for large integers. Python retains arbitrary integer precision; JSON reports include `exact_integers` strings for values above the browser-safe range. A data unit always represents 512000 bytes, independent of namespace LBA size. The byte-equivalent inherits the hardware log's rounding granularity; it is not exact NAND writes or write amplification.

Default temperature limits are separate from HDDs: NVMe WARN 70°C / CRITICAL 85°C, configurable through `nvme_temperature_warn`/`nvme_temperature_critical`. Firmware temperature warning bits are authoritative even if a generic threshold differs. Controller/namespace-local counters, unsigned data units and Celsius temperatures are not mixed with SATA semantics.

## Offline examples

```sh
driveskeeper replay --input tests/fixtures/nvme-healthy.json --directory /tmp/dk-nvme-ok
# Expected CRITICAL (exit 2), even though this synthetic snapshot says PASSED:
driveskeeper replay --input tests/fixtures/nvme-firmware-fault.json --directory /tmp/dk-nvme-fault
```

Fixtures are hand-built saved smartctl-format data. No production NVMe capture was available locally and no live disk was queried to generate them. Mocked collection verifies command selection, alias coalescing and shared backoff. Hardware/firmware-version integration must be validated separately on healthy test devices.

Sources: [smartctl manual](https://manpages.debian.org/bullseye/smartmontools/smartctl.8.en.html), [upstream JSON fields](https://github.com/smartmontools/smartmontools/blob/main/src/nvmeprint.cpp), [NVMe error-reporting overview](https://nvmexpress.org/wp-content/uploads/June-2020-NVMe%E2%84%A2-SSD-Management-Error-Reporting-and-Logging-Capabilities.pdf). No upstream implementation is copied or bundled.
