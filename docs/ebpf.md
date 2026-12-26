# Optional passive eBPF telemetry

## What is implemented

`driveskeeper capabilities` reads kernel/BTF/tracefs metadata and checks selected tracepoint files plus common BCC tool paths. Presence does not prove permission to attach or ABI compatibility. It never loads a BPF program.

`driveskeeper ebpf-sample` explicitly invokes an installed BCC `biolatency` with `-D -j -m`, one interval, and a 1–60 second sampling duration. It validates `--help`, bounds process output/deadline, uses a separate lock and writes `ebpf.json`. Normal polling does not attach BPF. The code does not install BCC, change kernel configuration or generate I/O.

Offline parser test:

```sh
driveskeeper ebpf-sample --parse examples/bcc-histogram.txt \
  --directory /tmp/driveskeeper-bpf-demo
```

Installed BCC versions may print Python dictionary literals despite calling the option JSON. The bounded parser accepts JSON or `ast.literal_eval`, never `eval`. It reports observed histogram buckets entirely above 1 second. It does not claim exact p99 from coarse buckets. Unsupported output fails explicitly.

## Layer selection

| Layer | Useful signal | Current implementation |
|---|---|---|
| block/blk-mq issue → complete | Latency distribution per block device | Installed BCC biolatency wrapper |
| block requeue/completion errors | Retried requests and completion failures | Capability metadata/import interface only; no live collector |
| SCSI dispatch/error/timeout | Driver-command attribution | Existing logs; dedicated probes not implemented |
| libATA error handler/reset | Port recovery correlated with commands | Existing logs; no direct kprobes |
| Internal HDD retry/NAND wear | Firmware/media state | SMART/Device Statistics; not observable directly through host BPF |

Observe physical MD members separately from the virtual array. Do not add MD request counts to member counts: they can represent the same logical work. Issue→complete time includes the driver, controller, firmware and device. It is not pure media latency. Queue time would need a separate series; the adapter does not enable `-Q`.

## Limitations

This adapter does not collect request-error counts, requeues, timeouts, perf-buffer losses or BPF map saturation. Missing counters do not mean zero errors or zero losses. An optional normalized source may supply `errors` and `lost`; the evaluator can flag them, but the BCC histogram wrapper cannot generate them. No samples is not a healthy-drive verdict.

Live tracing is not tested by the offline suite. Kernel 5.4 may lack BTF/new helpers; BCC may work without BTF with matching headers, but LLVM, lockdown, privileges and kernel backports still matter. The installed tool's compatibility must be validated on the target host. Upstream BCC can consume CPU and kernel memory; this wrapper does not certify its overhead or bound upstream kernel-map memory itself.

Direct libATA kprobes depend on internal function signatures. Future custom probes must handle request reuse, partial completion, requeue, flush/discard, event losses and bounded maps. A completion tracepoint may represent only part of a request; naive start/finish accounting is unsafe. Stable tracepoints are preferable where available. `biosnoop` is useful for focused investigation but not enabled automatically because per-I/O logging is much larger.

No latency-based remaining-life estimates are produced. SSD/NVMe endurance belongs to model-aware SMART/NVMe backends, not the block-latency adapter.

Sources: [BCC biolatency](https://github.com/iovisor/bcc/blob/master/tools/biolatency.py), [BCC biosnoop](https://github.com/iovisor/bcc/blob/master/tools/biosnoop.py), [kernel tracepoint API](https://cdn.kernel.org/doc/html/latest/core-api/tracepoint.html).
