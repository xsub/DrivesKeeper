# Design

## Reuse, not another ATA decoder

DrivesKeeper calls installed smartctl for decoded JSON, mdadm for MD metadata, and journalctl for existing logs/cursors. It reads sysfs for array/member state. It adds identity, deltas, explicit coverage errors and bounded reporting. It does not replace smartd or start/modify mdadm's monitor/spare-management policy.

For larger deployments, a maintained metrics/alerting stack may be more appropriate: smartctl_exporter/node_exporter, rules and a notification service. This alpha chooses a standard-library local process for older Linux hosts. It does not claim to implement a complete monitoring platform.

## Pipeline

1. Acquire a private local lock; load the last atomic report/state envelope.
2. Collect metadata under per-command and overall deadlines; apply per-device backoff.
3. Normalize identity (WWN/serial, MD UUID), attributes and standard ATA statistics.
4. Evaluate current state, counter changes, telemetry availability and path-level logs.
5. Produce active findings and NEW/UPDATE/RECOVERED transitions.
6. Write a bounded text derivative and one authoritative JSON report/state envelope.

Telemetry failures preserve the last valid counters. A new baseline must not erase already-bad counters. Serial changes under an unchanged WWN are a conflict. Previously monitored missing identities are not silently forgotten. Explicit inventory changes need operator review.

## Identity and time

Device paths are locations, not identities. Historical ata-port messages are explicitly path-level: this version does not prove which serial occupied that path at event time. Counter decreases are reported rather than interpreted as negative errors. An expected power-cycle increment across a boot change differs from an increment in the same boot. Older snapshots cannot overwrite newer persisted state, and state from a different host cannot be reused silently.

## Findings and uncertainty

Heuristics are configurable, not manufacturer guarantees. A lifetime recovery count can be concerning without proving damaged sectors. Vendor-specific raw values are not interpreted as physical sector counts. No growth with no reads is not evidence of repair. A healthy SMART summary does not override timeouts or significant counter anomalies.

Log incidents remain visible after the cursor advances. Journal gaps are explicit and retained; automatic lossless rotation backfill and selective ACK are future work. Device Mapper `dm-N` error messages are excluded from physical-drive findings in this backend, so this is not comprehensive Device Mapper monitoring.

## Interfaces

- `schema: 1` snapshots contain `at`, `boot`, `hostname`, `disks`, `arrays`, `events`, `coverage`, and `mounts`.
- `disks` maps paths to metadata-query envelopes: `commands.basic`, `.statistics`, `.phy`; each holds smartctl `json`, `rc`, `seconds` and optional `error`.
- `arrays` maps locations to `uuid`, `degraded`, `array_state`, `sync_action`, `sync_completed`, and member states.
- Events have stable `id`, Unix `at`, and `message`. Journal cursors provide live deduplication.
- The replay adapter also accepts the documented native-style fixture layout in `tests/fixtures/native-sample.json`; its missing MD UUID is a visible coverage limitation.

The local envelope has `report` and `state`. It is not a stable external archival format yet; the package remains alpha.

## Dependencies and sources

- [smartctl manual: JSON, Device Statistics, SATA PHY and bitmask](https://manpages.debian.org/bullseye/smartmontools/smartctl.8.en.html)
- [mdadm manual](https://man7.org/linux/man-pages/man8/mdadm.8.html)
- [Linux libATA error handling](https://www.kernel.org/doc/html/v6.12/driver-api/libata.html)
- [BCC biolatency](https://github.com/iovisor/bcc/blob/master/tools/biolatency.py)

See [third-party notices](../THIRD_PARTY_NOTICES.md) and [eBPF design](ebpf.md).
