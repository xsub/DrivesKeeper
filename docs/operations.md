# Operations and alpha limits

## Local state

Use an administrator-owned private directory. Do not reuse it across hosts, independent input streams or backwards replay. Do not delete the whole baseline to silence an incident. There is not yet a selective ACK interface; retain an audit copy and review inventory/state changes explicitly.

`latest.json` is authoritative. `latest.txt` is a derivative and may be one generation ahead after a crash. Atomic replace and fsync protect against partial writes, not physical storage failure. State keeps 24 cycle summaries, up to 4096 seen event IDs and 1000 findings. Input/output/state limits are explicit. Source journals and the service manager need their own retention policy.

Writes check available bytes/inodes and fail UNKNOWN without deleting the previous JSON envelope. The default write reserve is 128 MiB/1000 inodes; the example config uses 2 GiB/20000. Set host-appropriate reserves; this is not a capacity-planning service.

## Counters and thresholds

Operational defaults: temperature WARN 55°C/CRITICAL 60°C; high lifetime read-recovery count CRITICAL at 10000; historical hardware/PHY resets WARN at 100; positive CRC/recovery counters WARN; a fresh read-recovery increase CRITICAL. Thresholds are heuristics and must be reviewed per drive model and workload. They are not vendor failure limits. A low current rate or idle sample does not resolve past hardware concerns.

## Commands and retry policy

Only fixed metadata queries are run: smartctl JSON, mdadm `--detail --export`, journalctl, and sysfs reads. Live collection requires Linux. Sleeping ATA devices are not intentionally woken. Deadline/output failures are visible; device failures back off from 5 minutes to 6 hours. An unkillable query PID blocks new attempts while that PID exists. PID reuse may conservatively prolong the block; inspect it rather than clearing state blindly. OS-level stuck I/O cannot be solved by a Python timeout.

The overall query budget does not make an arbitrary blocked filesystem syscall interruptible. Keep configured state/mount paths local and responsive. This alpha has not been validated as a complete containment mechanism for all kernel/device hangs.

## Journal coverage

Only kernel and smartd messages are selected. First polling covers the last 24 hours and reports that limitation. Subsequent queries use the saved cursor. Invalid cursors, malformed entries and row/output limits are explicit coverage errors. Possible gaps remain visible; no automatic lossless backfill is claimed. Historical path-level incidents are not definitively tied to the current drive serial.

## Alerts and scheduling

The included examples do not install or activate anything. Choose systemd timer or cron. Single `once` collection does not send notifications; the optional `watch` scheduler supports administrator-configured SMTP. Independently monitor missing cycles, delivery failures and stale reports; running the monitor successfully is not evidence that someone received an alert. A timestamped JSON report is the integration boundary.

No automatic remediation, RAID actions or application shutdowns are implemented. Keep independent verified backups. Validate this alpha on healthy test systems before considering production use.
