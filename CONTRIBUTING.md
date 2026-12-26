# Contributing

Open an issue or pull request at https://github.com/xsub/DrivesKeeper. Describe the observable problem, expected result and reproducible input. For source changes:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m unittest discover -s tests -v
```

Keep Python 3.8 syntax/runtime compatibility. The core uses the standard library only. Keep collection separate from evaluation; new backends need offline fixtures and tests for missing, stale and inconsistent data. Do not equate missing telemetry with OK or reset known bad history on a failed read.

Do not submit raw server captures. Remove serials, WWNs, hostnames, filesystem paths, network addresses, usernames and command arguments that identify private infrastructure. Prefer hand-built synthetic fixtures and explain their schema/version. Tests must never require root, attach BPF, change RAID, start self-tests or access production devices.

Changes to BPF adapters must document kernel/tool versions, event-loss limitations and overhead. Hardware-dependent integration tests must be opt-in and separate from CI. Do not introduce automatic remediation, notifications or installation side effects into the collector.

Contributions are made under the repository's MIT license. Do not copy upstream GPL/Apache code into this project without an explicit licensing review and notices. Existing tools are external process dependencies, not vendored source.
