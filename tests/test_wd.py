import unittest
from driveskeeper import core, wd
from test_monitor import healthy


def payload(profile=wd.HC580):
    return dict(
        schema=1,
        profile=profile,
        model="WUH722424AL5204" if profile == wd.HC580 else "WSH722020ALN6L4",
        serial="EXAMPLE-WD-FIRMWARE",
        captured_at=1767265200,
        records=[{"uec": "FF24"}]
        if profile == wd.HC580
        else [{"sense_key": 3, "asc": 0x32, "ascq": 1}],
    )


class WDTests(unittest.TestCase):
    def test_hc580_showstop(self):
        d = wd.decode(payload())
        self.assertEqual(d["findings"][0]["severity"], "CRITICAL")
        self.assertIn("ShowStop", d["findings"][0]["message"])

    def test_hc650_showstop(self):
        d = wd.decode(payload(wd.HC650))
        self.assertEqual(d["findings"][0]["severity"], "CRITICAL")

    def test_hc650_internal_failure(self):
        p = payload(wd.HC650)
        p["records"] = [{"sense_key": 4, "asc": 0x44, "ascq": 0}]
        self.assertIn("Internal target", wd.decode(p)["findings"][0]["message"])

    def test_hc650_helium(self):
        p = payload(wd.HC650)
        p["records"] = [{"sense_key": 4, "asc": 0x45, "ascq": 0}]
        self.assertIn("Helium", wd.decode(p)["findings"][0]["message"])

    def test_fixed_sense_uec(self):
        raw = bytearray(22)
        raw[0] = 0x70
        raw[7] = 14
        raw[2] = 4
        raw[20:22] = b"\xff\x24"
        self.assertEqual(wd.sense(raw.hex(), True)["uec"], "FF24")

    def test_descriptor_uec(self):
        raw = bytes([0x72, 4, 0x44, 0, 0, 0, 0, 4, 0x80, 2, 0xFF, 0x27])
        self.assertEqual(wd.sense(raw.hex(), True)["uec"], "FF27")

    def test_no_private_bytes_for_sata(self):
        raw = bytearray(22)
        raw[0] = 0x70
        raw[7] = 14
        raw[20:22] = b"\xff\x24"
        self.assertNotIn("uec", wd.sense(raw.hex(), False))

    def test_truncated(self):
        with self.assertRaises(ValueError):
            wd.sense("7000000000000012")

    def test_descriptor_overrun(self):
        with self.assertRaises(ValueError):
            wd.sense("72000000000000048008ff24", True)

    def test_bad_hex(self):
        with self.assertRaises(ValueError):
            wd.sense("not hex")

    def test_model_gate(self):
        p = payload()
        p["model"] = "unrelated model"
        with self.assertRaises(ValueError):
            wd.decode(p)

    def test_ccb9_not_assumed(self):
        p = payload()
        p.update(profile="wd-ccb9", model="EXAMPLE CCB9")
        d = wd.decode(p)
        self.assertEqual(d["findings"][0]["severity"], "UNKNOWN")
        self.assertTrue(d["coverage"])

    def test_ccb10_not_assumed(self):
        p = payload()
        p.update(profile="wd-ccb10", model="EXAMPLE CCB10")
        self.assertEqual(wd.decode(p)["findings"][0]["severity"], "UNKNOWN")

    def test_unknown_uec_not_ok(self):
        p = payload()
        p["records"] = [{"uec": "ABCD"}]
        self.assertEqual(wd.decode(p)["findings"][0]["severity"], "UNKNOWN")

    def test_foreign_serial(self):
        with self.assertRaises(ValueError):
            wd.decode(payload(), serial="other")

    def test_empty_records_not_health(self):
        p = payload()
        p["records"] = []
        self.assertTrue(wd.decode(p)["coverage"])

    def test_zero_counter_skips(self):
        p = payload()
        p["records"][0]["count"] = 0
        self.assertEqual(wd.decode(p)["findings"], [])

    def test_conflicting_uec(self):
        p = payload()
        p["records"] = [{"uec": "FF24", "sense_hex": "72044400000000048002ff27"}]
        with self.assertRaises(ValueError):
            wd.decode(p)

    def test_passed_does_not_hide_firmware(self):
        s = healthy()
        basic = s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        p = payload()
        basic.update(model_name=p["model"], serial_number=p["serial"])
        wd.attach(s, p)
        r, _ = core.evaluate(s)
        self.assertEqual(r["severity"], "CRITICAL")

    def test_attach_wrong_device(self):
        with self.assertRaises(ValueError):
            wd.attach(healthy(), payload())

    def test_schema(self):
        p = payload()
        p["schema"] = 2
        with self.assertRaises(ValueError):
            wd.decode(p)

    def test_unknown_ccb_showstop_still_critical(self):
        p = payload()
        p.update(profile="wd-ccb10", model="EXAMPLE CCB10", showstop_count=5)
        self.assertTrue(any(f["severity"] == "CRITICAL" for f in wd.decode(p)["findings"]))

    def test_observed_not_added_to_cumulative(self):
        p = payload()
        p["showstop_count"] = 10
        d = wd.decode(p)
        self.assertEqual(d["showstop_count"], 10)
        self.assertEqual(d["observed_showstop_count"], 1)

    def test_unmapped_explicit_showstop(self):
        p = payload()
        p["records"] = [{"event_type": "showstop", "uec": "ABCD", "count": 3}]
        d = wd.decode(p)
        self.assertEqual(d["observed_showstop_count"], 3)
        self.assertEqual(d["findings"][0]["severity"], "CRITICAL")

    def test_inconsistent_count_does_not_hide_positive_showstop(self):
        p = payload()
        p["showstop_count"] = 0
        result = wd.decode(p)
        self.assertIsNone(result["showstop_count"])
        self.assertTrue(result["coverage"])
        self.assertTrue(any(f["severity"] == "CRITICAL" for f in result["findings"]))

    def test_count_growth_and_reset(self):
        s = healthy()
        basic = s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        p = payload()
        p["showstop_count"] = 2
        basic.update(model_name=p["model"], serial_number=p["serial"])
        wd.attach(s, p)
        _, old = core.evaluate(s)
        p["showstop_count"] = 7
        wd.attach(s, p)
        r, new = core.evaluate(s, old)
        self.assertTrue(any(f["key"].startswith("growth:wd-showstop:") for f in r["findings"]))
        p["showstop_count"] = 1
        wd.attach(s, p)
        r, _ = core.evaluate(s, new)
        self.assertTrue(any(f["key"].startswith("reset:wd-showstop:") for f in r["findings"]))

    def test_count_tracking_without_primary_smart(self):
        s = healthy()
        basic = s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        p = payload()
        p["showstop_count"] = 2
        basic.update(model_name=p["model"], serial_number=p["serial"])
        basic.pop("ata_smart_attributes")
        wd.attach(s, p)
        _, old = core.evaluate(s)
        p["showstop_count"] = 4
        wd.attach(s, p)
        r, _ = core.evaluate(s, old)
        self.assertTrue(any(f["key"].startswith("growth:wd-showstop") for f in r["findings"]))

    def test_old_capture_does_not_reset_counts(self):
        p = payload()
        p["showstop_count"] = 9
        old, _ = wd.track(wd.decode(p))
        p["captured_at"] -= 10
        p["showstop_count"] = 1
        new, findings = wd.track(wd.decode(p), old)
        self.assertEqual(new["showstop_count"], 9)
        self.assertEqual(findings[0]["severity"], "UNKNOWN")

    def test_cleared_counter_is_not_repair(self):
        p = payload()
        p["showstop_count"] = 5
        old, _ = wd.track(wd.decode(p))
        p["showstop_count"] = 0
        p["records"] = []
        new, findings = wd.track(wd.decode(p), old)
        self.assertTrue(new["had_showstop"])
        self.assertTrue(any(f["severity"] == "CRITICAL" for f in findings))

    def test_record_window_not_lifetime_delta(self):
        p = payload()
        p["records"][0]["count"] = 10
        old, _ = wd.track(wd.decode(p))
        p["records"][0]["count"] = 2
        new, findings = wd.track(wd.decode(p), old)
        self.assertIsNone(new["showstop_count"])
        self.assertFalse(any(f["key"].startswith("reset:") for f in findings))

    def test_legacy_bound_firmware_state_upgrades(self):
        s = healthy()
        basic = s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        p = payload()
        p["showstop_count"] = 2
        basic.update(model_name=p["model"], serial_number=p["serial"])
        wd.attach(s, p)
        _, old = core.evaluate(s)
        old.pop("firmware_evidence")
        state = next(v for v in old["disks"].values() if v["serial"] == p["serial"])
        state["firmware"].pop("model")
        state["firmware"].pop("serial")
        p["showstop_count"] = 3
        wd.attach(s, p)
        report, _ = core.evaluate(s, old)
        self.assertTrue(any(f["key"].startswith("growth:wd-showstop") for f in report["findings"]))

    def test_missing_export_does_not_clear_showstop(self):
        s = healthy()
        basic = s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        p = payload()
        p["showstop_count"] = 2
        basic.update(model_name=p["model"], serial_number=p["serial"])
        wd.attach(s, p)
        _, old = core.evaluate(s)
        s["disks"]["/dev/sdb"].pop("vendor_firmware")
        r, _ = core.evaluate(s, old)
        self.assertEqual(r["severity"], "CRITICAL")

    def test_nonfinite_capture_time(self):
        p = payload()
        p["captured_at"] = float("nan")
        with self.assertRaises(ValueError):
            wd.decode(p)

    def test_missing_firmware_identity_keeps_alarm(self):
        s = healthy()
        raw = s["disks"]["/dev/sdb"]
        basic = raw["commands"]["basic"]["json"]
        p = payload()
        p["showstop_count"] = 2
        basic.update(model_name=p["model"], serial_number=p["serial"])
        basic.pop("wwn")
        basic.pop("ata_smart_attributes")
        wd.attach(s, p)
        _, old = core.evaluate(s)
        report, _ = core.evaluate(healthy(), old)
        self.assertEqual(report["severity"], "CRITICAL")


if __name__ == "__main__":
    unittest.main()
