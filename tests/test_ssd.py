import copy
from pathlib import Path
import unittest
from unittest.mock import patch
from driveskeeper import core

FIXTURE = Path(__file__).parent / "fixtures/sata-ssd-wd.json"


def snapshot():
    return core.load(FIXTURE)


def disk(s):
    return s["disks"]["/dev/sda"]


def basic(s):
    return disk(s)["commands"]["basic"]["json"]


def attr(s, n):
    return next(a for a in basic(s)["ata_smart_attributes"]["table"] if a["id"] == n)


def use(s, value):
    disk(s)["commands"]["statistics"]["json"]["ata_device_statistics"]["pages"][0]["table"][0][
        "value"
    ] = value


class SSDTests(unittest.TestCase):
    def setUp(self):
        self.s = snapshot()

    def evaluate(self, old=None):
        return core.evaluate(self.s, old)

    def test_wd_standard_health(self):
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_no_hdd_mechanical_requirement(self):
        self.assertEqual(core.smart(disk(self.s))["kind"], "sata-ssd")

    def test_wd_gib_unit(self):
        d = core.smart(disk(self.s))
        self.assertEqual(d["metrics"]["data_bytes_written"], 100 * 2**30)

    def test_wd_230_not_life(self):
        d = core.smart(disk(self.s))
        self.assertEqual(d["metrics"]["percentage_used"], 2)
        self.assertNotEqual(d["metrics"]["percentage_used"], 99)

    def test_wd_233_nand_not_life(self):
        attr(self.s, 233)["value"] = 1
        self.assertEqual(core.smart(disk(self.s))["metrics"]["percentage_used"], 2)

    def test_wd_without_percentage_not_guessed(self):
        disk(self.s)["commands"].pop("statistics")
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_used_100(self):
        use(self.s, 100)
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_used_over_100(self):
        use(self.s, 130)
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_used_warn(self):
        use(self.s, 90)
        self.assertEqual(self.evaluate()[0]["severity"], "WARN")

    def test_used_bool_invalid(self):
        use(self.s, False)
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_used_out_of_range(self):
        use(self.s, 256)
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_normalized_name_not_raw_id(self):
        basic(self.s)["model_name"] = "Samsung SSD 870 EVO EXAMPLE"
        disk(self.s)["commands"].pop("statistics")
        basic(self.s)["ata_smart_attributes"]["table"].append(
            {"id": 177, "name": "Unknown_Attribute", "value": 99, "thresh": 0, "raw": {"value": 0}}
        )
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def profile(self, model, number, name, value, raw=0):
        basic(self.s)["model_name"] = model
        disk(self.s)["commands"].pop("statistics")
        basic(self.s)["ata_smart_attributes"]["table"].append(
            {"id": number, "name": name, "value": value, "thresh": 0, "raw": {"value": raw}}
        )

    def test_samsung_remaining_not_raw_cycles(self):
        self.profile("Samsung SSD 870 EVO EXAMPLE", 177, "Wear_Leveling_Count", 95, 10000)
        self.assertEqual(core.smart(disk(self.s))["metrics"]["percentage_used"], 5)
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_samsung_lba_512_not_assumed_4k(self):
        self.profile("Samsung SSD 870 EVO EXAMPLE", 177, "Wear_Leveling_Count", 95)
        attr(self.s, 241)["name"] = "Total_LBAs_Written"
        attr(self.s, 241)["raw"]["value"] = 100
        basic(self.s)["logical_block_size"] = 4096
        self.assertEqual(core.smart(disk(self.s))["metrics"]["data_bytes_written"], 51200)

    def test_micron_remaining_normalized(self):
        self.profile("CT1000MX500SSD1", 202, "Percent_Lifetime_Remain", 94, 6)
        self.assertEqual(core.smart(disk(self.s))["metrics"]["percentage_used"], 6)

    def test_intel_floor_one_means_rated_limit(self):
        self.profile("INTEL SSDSA2CW160G3", 233, "Media_Wearout_Indicator", 1)
        # Remove the WD-specific same-ID attribute from this synthetic profile.
        basic(self.s)["ata_smart_attributes"]["table"] = [
            a
            for a in basic(self.s)["ata_smart_attributes"]["table"]
            if a["id"] != 233 or a["name"] == "Media_Wearout_Indicator"
        ]
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_intel_explicit_32mib_unit(self):
        self.profile("INTEL SSDSA2CW160G3", 233, "Media_Wearout_Indicator", 90)
        attr(self.s, 241)["name"] = "Host_Writes_32MiB"
        self.assertEqual(
            core.smart(disk(self.s))["metrics"]["data_bytes_written"], 100 * 32 * 2**20
        )

    def test_unknown_model_standard_endurance(self):
        basic(self.s)["model_name"] = "UNKNOWN SSD"
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_unknown_model_no_guessed_wear(self):
        basic(self.s)["model_name"] = "UNKNOWN SSD"
        disk(self.s)["commands"].pop("statistics")
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_profile_mismatch(self):
        disk(self.s)["ssd_profile"] = "samsung-sata"
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_program_fail_growth(self):
        _, old = self.evaluate()
        attr(self.s, 171)["raw"]["value"] = 1
        r, _ = self.evaluate(old)
        self.assertEqual(r["severity"], "CRITICAL")
        self.assertTrue(
            any(f["key"].startswith("growth:ssd:program_failures") for f in r["findings"])
        )

    def test_erase_fail_growth(self):
        _, old = self.evaluate()
        attr(self.s, 172)["raw"]["value"] = 1
        self.assertEqual(self.evaluate(old)[0]["severity"], "CRITICAL")

    def test_uncorrectable_override_passed(self):
        attr(self.s, 187)["raw"]["value"] = 1
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_unknown_model_uncorrectable_not_ignored(self):
        basic(self.s)["model_name"] = "UNKNOWN SSD"
        attr(self.s, 187)["raw"]["value"] = 1
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_interface_crc_is_warning(self):
        attr(self.s, 199)["raw"]["value"] = 1
        self.assertEqual(self.evaluate()[0]["severity"], "WARN")

    def test_unsafe_shutdown_history_not_failure(self):
        attr(self.s, 174)["raw"]["value"] = 9
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_unsafe_shutdown_growth(self):
        _, old = self.evaluate()
        attr(self.s, 174)["raw"]["value"] = 1
        self.assertEqual(self.evaluate(old)[0]["severity"], "WARN")

    def test_error_counter_reset(self):
        attr(self.s, 199)["raw"]["value"] = 5
        _, old = self.evaluate()
        attr(self.s, 199)["raw"]["value"] = 0
        self.assertEqual(self.evaluate(old)[0]["severity"], "WARN")

    def test_endurance_reset(self):
        use(self.s, 50)
        _, old = self.evaluate()
        use(self.s, 2)
        self.assertEqual(self.evaluate(old)[0]["severity"], "WARN")

    def test_attribute_threshold_overrides_endurance(self):
        attr(self.s, 232).update(value=3, thresh=4)
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_ata_device_fault(self):
        basic(self.s)["ata_smart_error_log"] = {
            "summary": {"count": 1, "table": [{"completion_registers": {"status": 0x21}}]}
        }
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_optional_unsupported_stats_with_verified_wear(self):
        self.profile("Samsung SSD 870 EVO EXAMPLE", 177, "Wear_Leveling_Count", 97)
        disk(self.s)["commands"]["statistics"] = {
            "rc": 4,
            "json": {
                "smartctl": {
                    "messages": [{"severity": "error", "string": "Device Statistics not supported"}]
                }
            },
        }
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_optional_timeout_is_not_unsupported(self):
        disk(self.s)["commands"]["statistics"] = {"rc": None, "error": "timeout"}
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_missing_host_bytes_not_zero(self):
        basic(self.s)["ata_smart_attributes"]["table"] = [
            a for a in basic(self.s)["ata_smart_attributes"]["table"] if a["id"] not in [241, 242]
        ]
        d = core.smart(disk(self.s))
        self.assertNotIn("data_bytes_written", d["metrics"])
        self.assertIn("unavailable", d["coverage"]["host_writes"])

    def test_rotating_disk_not_ssd_by_force(self):
        basic(self.s)["rotation_rate"] = 7200
        disk(self.s)["protocol_hint"] = "sata-ssd"
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_standard_sector_count_declared_size(self):
        basic(self.s)["logical_block_size"] = 4096
        disk(self.s)["commands"]["statistics"]["json"]["ata_device_statistics"]["pages"][0][
            "table"
        ].append({"name": "Logical Sectors Written", "value": 3, "flags": {"valid": True}})
        self.assertEqual(core.smart(disk(self.s))["metrics"]["data_bytes_written"], 12288)

    def test_collect_skips_explicitly_unsupported_optional_page(self):
        captured = copy.deepcopy(disk(self.s)["commands"])
        captured["statistics"] = {
            "rc": 4,
            "json": {
                "smartctl": {
                    "messages": [{"severity": "error", "string": "Device Statistics not supported"}]
                }
            },
        }
        captured["basic"]["json"]["endurance_used"] = {"current_percent": 2}
        calls = []

        def fake(args, *unused):
            calls.append(args)
            if args[0] != "smartctl":
                return {"rc": 0, "stdout": ""}
            return copy.deepcopy(
                captured[
                    "statistics" if "devstat" in args else "phy" if "sataphy" in args else "basic"
                ]
            )

        cfg = dict(core.DEFAULTS, devices=["/dev/sda"], mounts=[])
        with patch.object(core.sys, "platform", "linux"), patch.object(
            core, "run", side_effect=fake
        ):
            s = core.collect(cfg, {})
        self.assertTrue(any("sataphy" in c for c in calls))
        self.assertEqual(s["backoff"], {})

    def test_sata_ssd_temperature_limits(self):
        basic(self.s)["temperature"]["current"] = 55
        self.assertEqual(self.evaluate()[0]["severity"], "OK")
        basic(self.s)["temperature"]["current"] = 70
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_samsung_reserve_indicator(self):
        self.profile("Samsung SSD 870 EVO EXAMPLE", 177, "Wear_Leveling_Count", 95)
        basic(self.s)["ata_smart_attributes"]["table"].append(
            {
                "id": 179,
                "name": "Used_Rsvd_Blk_Cnt_Tot",
                "value": 0,
                "thresh": 0,
                "raw": {"value": 1000},
            }
        )
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")


if __name__ == "__main__":
    unittest.main()
