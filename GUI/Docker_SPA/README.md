# DrivesKeeper GUI — TODO / architecture stub only

No dashboard, HTTP server, Docker service, privileged API or socket is implemented or started. This directory reserves the future Docker SPA layout. Core scheduling, local reports and opt-in mail live in the CLI package and work without a GUI.

## Proposed boundary

```text
unprivileged browser SPA → unprivileged gateway → local authenticated Unix socket
                                                  ↓
                                   separately installed host agent
                                                  ↓
                              fixed device policy / known operations
```

A container must never receive `/dev`, host root, Docker socket, `privileged: true`, or a general-purpose root execution endpoint. No `sudo sh`, arbitrary command, executable, argument list, file path, SMTP target or plugin name from a web request. User systemd units cannot grant themselves root: a separately administered root service/policy or narrowly scoped broker is required. This is a future design, not an installed privilege mechanism.

## Future control contract (not served)

- GET status/reports from a bounded cache; reads must not trigger device work.
- GET selected device IDs and allowed schedule bounds, not credentials.
- POST schedule: exactly `device_id`, `interval_seconds`, `enabled`, `expected_revision`.
- IDs must already exist in root-owned policy. Bounds/rate limits are root-owned.
- No disk discovery that adds monitoring automatically, no paths/plugins/mail configuration from the GUI.
- Peer credential authorization, explicit operator role, bounded bodies, request timeouts, revision checks, audit trail and rate limits.
- Browser gateway: authentication, same-origin/CSRF checks, strict Host/Origin checks, loopback-only by default; no wildcard CORS.
- Snapshot delivery failure/staleness is UNKNOWN, not cached OK.
- Reconfiguration changes scheduling only. No repair, migration, self-test, firmware or RAID management operations.

Read `control_stub.py`: it deliberately raises `NotImplementedError`. There is no Docker Compose file that could accidentally mount production devices or expose a root service. A real gateway and Docker setup are deferred until separately implemented and tested.
