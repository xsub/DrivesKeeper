# Per-drive scheduling

`driveskeeper watch` is a local sequential scheduler. It does not expose a server or accept GUI requests. The same chosen administrator-owned policy is revalidated/reloaded each pass. Unknown fields, unsafe paths/IDs, untrusted ownership, writable policy permissions and symlink policies are rejected.

## Policy

See `examples/monitor-policy.json`. Each stable local ID has:

- `path`: administrator-selected device location, optionally a stable `/dev/disk/by-id/...` path;
- `interval`: normal interval in seconds, up to 86400;
- `minimum_interval`: at least 60 seconds, never above the normal interval;
- `enabled`, `adaptive`: booleans;
- `arrays`: explicitly selected MD devices for this observation;
- `expected_serial`: optional pinned physical identity;
- `backend`: `smartctl` or an explicit unsupported-backend stub.

Do not change the path/identity behind an existing ID without reviewing its history. Each ID has an independent private report/state folder; old folders are retained rather than deleted on inventory edits. Directories and policy belong to the service account. Root service configuration is never writable by the future GUI user.

## Adaptive policy

Fresh `growth:` findings advance one of three levels; each level halves the normal metadata interval down to the configured minimum. A persistent critical finding retains at least level 1. Three stable noncritical observations reduce the level. This is a conservative heuristic, not a failure-probability model or proof of recovery.

Query failures retain core backoff (5 minutes to 6 hours); unavailable devices use at least the normal interval. More frequent observation never means more aggressive self-tests, full `smartctl -x`, SCT retries or data scanning. A stuck query PID still prevents another query for that device. Devices are observed sequentially; if several are slow, other due observations can be delayed. No exact real-time scheduling guarantee is claimed.

Normal `once` collection, watch and ad-hoc diagnostics must not share a live state directory concurrently. Watch owns the top-level lock. It writes the scheduler heartbeat at most once per minute when idle, not each one-second loop. Individual due observations write their reports. No service is installed/enabled automatically.

## Mail

Merge an administrator-reviewed `mail` section, shaped like `examples/smtp.example.json`, into the policy. Delivery is disabled by default. TLS or verified STARTTLS is required; there is no insecure transport option. Credentials can come from the configured service environment variable. Do not put credentials in the repository or GUI requests.

Changed finding signatures/recoveries have a five-minute cooldown. Continuing growth can produce a reminder after an hour. Delivery failures remain visible in `schedule.json` and retry on subsequent due observations; this is **not** a durable outbound queue or guarantee of delivery. The receiver and an independent monitor of stale/missing cycles must be tested separately. Offline `--replay` suppresses mail regardless of policy.

## Topology and plugins

Set `topology.enabled` to true for an hourly read-only map using fixed `lsblk`, `pvs` and `lvs` metadata queries. Missing tools, parsing errors or deadlines produce UNKNOWN coverage. This maps relationships, not LVM thin-pool/cache/snapshot health. Select the underlying physical drives explicitly; do not sum virtual/physical I/O as independent activity.

`adapters.py` is the extension seam: collectors receive fixed local configuration and previous state and return a canonical snapshot. Unsupported BSD, HW RAID, NVMe and SSD-endurance collectors deliberately raise `NotImplementedError`, which watch reports as UNKNOWN. There is no arbitrary Python-module/plugin/command loading from configuration or a GUI. A vendor plugin must be reviewed/installed by an administrator and registered in code, with read-only fixed operations and synthetic tests.

GUI, user-unit orchestration and a privilege broker are documented TODO stubs in `GUI/Docker_SPA/`. User units cannot elevate themselves. A future host agent must enforce a root-owned inventory and fixed-shape operations independently of any unprivileged gateway.
