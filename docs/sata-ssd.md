# SATA SSD health, endurance and units

SATA SSD attributes are vendor-specific: the same number can be a wear value, NAND writes, temperature or something unrelated. DrivesKeeper reuses decoded smartctl names plus model gates; it does not apply a universal ID-to-life-percentage table. Rotation rate zero or an explicit SATA SSD backend selects this parser. Rotating-disk retry/mechanical counters are not treated as flash endurance.

## Wear sources, in order

1. Standard ATA Device Statistics page 7: `Percentage Used Endurance Indicator` (validated integer 0..255).
2. An explicit smartctl `endurance_used.current_percent` field, when supplied.
3. Verified normalized vendor attributes for recognized models and decoded names:

| Profile | Model family | Wear source |
|---|---|---|
| `samsung-sata` | Listed Samsung 8xx SATA/845DC families | Normalized 177 Wear Leveling Count, remaining P/E budget |
| `micron-client` | Crucial MX/BX and Micron client families | Normalized 202 remaining lifetime, not the raw counter |
| `intel-sata` | Intel SATA SSD identifiers | Normalized 233 Media Wearout Indicator; 1 is the rated-cycle floor |
| `wd-sandisk` | WD WDS/Blue/Green/Red and SanDisk SATA identifiers | Standard/explicit endurance when available; no generalized conversion of 230 or 233 |
| `standard` | Other models | Standard/explicit source only; otherwise endurance UNKNOWN |

A profile requires matching model and decoded attribute name. A requested mismatching profile is UNKNOWN. Missing or invalid wear is not 0% used. In particular WD 230 may be packed/vendor-specific data and WD 233 may describe NAND writes: neither becomes a fake “99% worn” verdict. Firmware/drive-database variants can add semantics that need another reviewed profile. This is not a claim that every SSD vendor's private counter is decoded.

WARN defaults to 90% rated endurance used; CRITICAL to 100%. Valid values may exceed 100. These are operational replacement-planning limits, not a prediction of instantaneous failure or remaining runtime. Intel's normalized indicator stops at 1 at the rated cycle limit; that floor is reported as exhausted rated budget. Temperature uses separate SATA SSD defaults: WARN 60°C / CRITICAL 70°C, configurable with `ssd_temperature_warn`/`ssd_temperature_critical`.

## Errors and spare

Decoded program/erase failures, uncorrectable errors, pending/reallocated/grown blocks, CRC, end-to-end errors and unsafe shutdowns are tracked when their named fields are present. Uncorrectable/pending/end-to-end events and fresh program/erase failures are severe even with PASSED. CRC remains a link-warning clue; it does not by itself prove NAND failure. Unsafe-shutdown history is informational; a fresh increase warns. Counter decreases remain visible.

Available reserve uses a verified normalized percentage for named reserve attributes and the Samsung reserved-block indicator. Manufacturer SMART thresholds are still evaluated independently. A recorded ATA Device Fault status is critical regardless of a healthy summary. These generic status bits do not require entering vendor service mode.

## Transfer volume

Explicit units are mandatory. Named GiB and 32 MiB counters use those units. Samsung's documented host-LBA counter uses 512-byte units. A generic bare `Total_LBAs_Written` is not multiplied by an arbitrary sector size on unrelated models. Standard Device Statistics logical-sector counts use the reported logical block size. Missing host-byte conversion stays `unavailable`, with raw attributes retained; it does not become zero.

WD/SanDisk NAND-write attributes are not converted into wear percentages or write amplification without verified units and a matching definition. Host bytes written do not by themselves reveal NAND wear or rated lifetime consumed.

## Optional log support and testing

SSD Device Statistics and SATA PHY are optional. An explicitly unsupported optional page is skipped; a timeout, checksum/read failure or missing primary SMART remains an error with backoff. An unsupported page is not reinterpreted as a successful read. Full primary SMART/threshold checks continue using verified supported indicators.

```sh
driveskeeper replay --input tests/fixtures/sata-ssd-wd.json --directory /tmp/dk-ssd
```

The fixture is a saved synthetic smartctl-format sample, including the WD 230/233 ambiguity. Tests cover units/directions, profile/name gates, unsupported optional pages versus timeouts, counter changes/resets, firmware faults and existing HDD regressions. Real SSD hardware was not queried for these tests; per-firmware/model integration should be verified before deployment.

Sources: [smartmontools drive database](https://github.com/smartmontools/smartmontools/blob/main/drivedb/drivedb.h) (external dependency; not vendored), [Samsung SMART attribute guide](https://s7d2.scene7.com/is/content/SamsungUS/b2b/resource/2016/05/31/b2b_resource_WHP-SSD-SSDSMARTATTRIBUTES-APR16J.pdf), [Intel 320 specification](https://www.intel.com/content/dam/www/public/us/en/documents/product-specifications/ssd-320-specification.pdf), [Micron TN-FD-22 reference](https://www.lingolingo.pt/system/files/tnfd22_client_ssd_smart_attributes.pdf), [standard Device Statistics decoder fields](https://github.com/smartmontools/smartmontools/blob/main/src/ataprint.cpp).
