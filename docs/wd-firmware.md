# Western Digital / HGST firmware evidence

DrivesKeeper decodes selected, publicly documented Ultrastar fault codes from **recorded sense data**. It does not enter service mode, read private system areas, send vendor commands, clear error latches or implement a PC-3000 replacement. Standard SMART PASSED does not override a documented firmware fault.

## Documented profiles

| Profile | Model scope | Evidence |
|---|---|---|
| `wd-hc580-sas-1.2` | WUH722422AL5201/4, WUH722424AL5201/4 | HC580 SAS specification rev. 1.2, sections 12.2/12.3 and appendix 13 |
| `wd-hc650-sata-1.3` | WSH722020ALN6L1/4 | HC650 SATA specification rev. 1.3, sense-key/ASC/ASCQ appendix |
| `wd-ccb9`, `wd-ccb10` | Reserved architecture labels | No model-specific table yet: UNKNOWN, never inherits another family's map |

HC580 supports fixed sense with vendor UEC bytes 20–21 and descriptor sense with type 0x80/length 2. Selected UECs cover EPO ShowStop/replay faults and uncorrectable flash ECC. **ShowStop presence/count is independently CRITICAL**, even when a CCB9/CCB10 reason code is not mapped. HC650 uses documented sense tuples for layout/indirection/internal-target faults and helium leakage. This is a deliberately bounded subset, not the complete vendor error dictionary. Unknown codes remain visible.

CCB9 and CCB10 need their matching model/firmware specifications and sample captures before adding mappings. Sharing an architecture name or a hexadecimal code does not prove that the interpretation is identical. Some sense-retrieval commands consume pending information; no such acquisition commands are issued automatically by this decoder.

## Offline decoding

```sh
driveskeeper firmware --input tests/fixtures/wd-showstop.json \
  --directory /tmp/driveskeeper-wd
```

The synthetic fixture returns CRITICAL and writes `firmware.json`/`firmware.txt`. It is not a production firmware dump. Evidence contains `schema: 1`, numeric `captured_at`, exact `model` and `serial`, optional `profile`, and up to 256 records. A record can carry `sense_hex`, a four-digit hexadecimal `uec`, or numeric `sense_key`, `asc`, `ascq`. Conflicting fields, truncation and model/profile mismatches are rejected.

To correlate a capture with a selected disk:

```sh
driveskeeper replay --input /path/to/snapshot.json \
  --firmware-input /path/to/wd-evidence.json --directory /tmp/driveskeeper-report
```

Exactly one selected model+serial must match. A known historical fatal record remains a recorded firmware fault requiring review; it is not proof that the fault is active at this instant. No records is not a successful hardware health check. Unknown CCB codes, malformed evidence and future timestamps cannot give a healthy firmware verdict.

## Sources and mapping scope

- [WD HC580 SAS rev. 1.2](https://documents.westerndigital.com/content/dam/doc-library/en_us/assets/public/western-digital/product/data-center-drives/ultrastar-dc-hc500-series/product-manual-ultrastar-dc-hc580-sas-oem-spec.pdf): fixed/descriptor UEC layouts (sections 12.2/12.3), selected fault entries (appendix 13, printed pages 388–389).
- [WD HC650 SATA rev. 1.3](https://documents.westerndigital.com/content/dam/doc-library/en_us/assets/public/western-digital/product/data-center-drives/ultrastar-dc-hc600-series/product-manual-ultrastar-dc-hc650-sata-spec.pdf): sense tuple list (printed page 355).

Only short code facts and selected descriptions are mapped; no vendor manual or proprietary code database is bundled. Full SAS collection and private CCB acquisition are separate capabilities and are not implied by this offline decoder.

## Count semantics

`showstop_count` optionally supplies the drive's reported cumulative count. A record can have `event_type: "showstop"` and an integer `count` for explicitly identified events even if the reason code is unknown. A known ShowStop code also identifies an event. The decoder reports cumulative and supplied-record counts separately and does not add them together. A declared total smaller than the supplied ShowStop records is marked inconsistent and excluded from counter baselines; confirmed positive events still alarm.

Positive counts remain a fault indicator despite SMART PASSED. The core compares successive cumulative counts and emits `growth:wd-showstop` (CRITICAL) or a counter-reset warning. Record-window sizes are not compared as lifetime deltas. Unknown code coverage remains visible separately; it never suppresses a positively observed ShowStop.

Firmware count history is stored independently of primary SMART availability. Thus a SAS/CCB firmware export can retain and compare ShowStops even when the general SAS health backend is not implemented. Older captures cannot replace newer count history. Clearing/resetting a counter does not erase the fact that ShowStops were observed. The standalone firmware command uses the same local exclusion lock.
