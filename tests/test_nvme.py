import copy
from pathlib import Path
import unittest
from unittest.mock import patch
from driveskeeper import core, watch

FIXTURE = Path(__file__).parent / "fixtures/nvme-healthy.json"


def snapshot():
    return core.load(FIXTURE)


def log(s):
    return s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"][
        "nvme_smart_health_information_log"
    ]


class NVMeTests(unittest.TestCase):
    def setUp(self):
        self.s = snapshot()

    def evaluate(self, old=None):
        return core.evaluate(self.s, old)

    def test_healthy(self):
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_no_ata_requirements(self):
        d = core.smart(self.s["disks"]["/dev/nvme0n1"])
        self.assertEqual(d["problems"], [])
        self.assertEqual(d["kind"], "nvme")

    def test_all_critical_bits_override_passed(self):
        for bit in range(8):
            with self.subTest(bit=bit):
                log(self.s)["critical_warning"] = 1 << bit
                self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_readonly_structured_firmware_flag(self):
        self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"]["smart_status"]["nvme"] = {
            "media_read_only": True
        }
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_spare_below_threshold(self):
        log(self.s)["available_spare"] = 9
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_spare_equal_threshold(self):
        log(self.s)["available_spare"] = 10
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_endurance_advisory(self):
        log(self.s)["percentage_used"] = 91
        self.assertEqual(self.evaluate()[0]["severity"], "WARN")

    def test_endurance_limit(self):
        log(self.s)["percentage_used"] = 100
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_endurance_can_exceed_100(self):
        log(self.s)["percentage_used"] = 137
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_invalid_percent_not_ok(self):
        log(self.s)["available_spare"] = 101
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_missing_health_field_not_zero(self):
        log(self.s).pop("media_errors")
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_boolean_counter_not_zero(self):
        log(self.s)["media_errors"] = False
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_float_counter_rejected(self):
        log(self.s)["data_units_written"] = 1e24
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_exact_128bit_counter(self):
        n = 2**100 + 123
        log(self.s)["data_units_written"] = float(n)
        log(self.s)["data_units_written_s"] = str(n)
        r, _ = self.evaluate()
        d = next(iter(r["disks"].values()))
        self.assertEqual(r["severity"], "OK")
        self.assertEqual(d["metrics"]["data_bytes_written"], n * 512000)
        self.assertEqual(d["exact_integers"]["data_units_written"], str(n))

    def test_conflicting_integer_strings(self):
        log(self.s)["data_units_written_s"] = "99"
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_4k_namespace_does_not_change_data_unit_size(self):
        j = self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"]
        j["logical_block_size"] = 4096
        r, _ = self.evaluate()
        self.assertEqual(
            next(iter(r["disks"].values()))["metrics"]["data_bytes_written"], 100 * 512000
        )

    def test_counter_growth(self):
        _, old = self.evaluate()
        log(self.s)["media_errors"] = 1
        r, _ = self.evaluate(old)
        self.assertTrue(any(f["key"].startswith("growth:nvme:media_errors") for f in r["findings"]))
        self.assertEqual(r["severity"], "CRITICAL")

    def test_counter_reset(self):
        log(self.s)["unsafe_shutdowns"] = 3
        _, old = self.evaluate()
        log(self.s)["unsafe_shutdowns"] = 0
        self.assertEqual(self.evaluate(old)[0]["severity"], "WARN")

    def test_unsafe_shutdown_growth(self):
        _, old = self.evaluate()
        log(self.s)["unsafe_shutdowns"] = 1
        self.assertEqual(self.evaluate(old)[0]["severity"], "WARN")

    def test_unsafe_shutdown_history_not_disk_failure(self):
        log(self.s)["unsafe_shutdowns"] = 15
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_invalid_command_entries_not_media_faults(self):
        j = self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"]
        log(self.s)["num_err_log_entries"] = 1
        j["nvme_error_information_log"] = {
            "table": [{"error_count": 1, "status_field": {"status_code_type": 0, "status_code": 1}}]
        }
        self.assertEqual(self.evaluate()[0]["severity"], "OK")

    def test_error_entries_without_details(self):
        log(self.s)["num_err_log_entries"] = 1
        self.assertEqual(self.evaluate()[0]["severity"], "WARN")

    def test_media_status_in_error_log(self):
        j = self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"]
        j["nvme_error_information_log"] = {"table": [{"status_field": {"value": 0x281}}]}
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_internal_error(self):
        j = self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"]
        j["nvme_error_information_log"] = {
            "table": [{"status_field": {"status_code_type": 0, "status_code": 6}}]
        }
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_new_warning_temperature_time(self):
        log(self.s)["warning_temp_time"] = 0
        _, old = self.evaluate()
        log(self.s)["warning_temp_time"] = 1
        self.assertEqual(self.evaluate(old)[0]["severity"], "WARN")

    def test_temperature_nvme_limits(self):
        j = self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"]
        j["temperature"]["current"] = 65
        log(self.s)["temperature"] = 65
        self.assertEqual(self.evaluate()[0]["severity"], "OK")
        j["temperature"]["current"] = 86
        log(self.s)["temperature"] = 86
        self.assertEqual(self.evaluate()[0]["severity"], "CRITICAL")

    def test_malformed_health_log(self):
        self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]["json"][
            "nvme_smart_health_information_log"
        ] = []
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_namespace_specific_not_silently_global(self):
        log(self.s)["nsid"] = 1
        self.assertEqual(self.evaluate()[0]["severity"], "UNKNOWN")

    def test_duplicate_aliases_not_double_counted(self):
        self.s["disks"]["/dev/nvme0n2"] = copy.deepcopy(self.s["disks"]["/dev/nvme0n1"])
        r, _ = self.evaluate()
        self.assertEqual(r["severity"], "OK")
        self.assertEqual(len(r["disks"]), 1)

    def test_controller_query_only_once(self):
        calls = []
        basic = self.s["disks"]["/dev/nvme0n1"]["commands"]["basic"]

        def fake(args, *unused):
            calls.append(args)
            if args[0] == "smartctl":
                return copy.deepcopy(basic)
            return {"rc": 0, "stdout": ""}

        cfg = dict(core.DEFAULTS, devices=["/dev/nvme0n1", "/dev/nvme0n2"], arrays=[], mounts=[])
        with patch.object(core.sys, "platform", "linux"), patch.object(
            core, "run", side_effect=fake
        ):
            s = core.collect(cfg, {})
        c = [x for x in calls if x[0] == "smartctl"]
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0][-1], "/dev/nvme0")
        self.assertNotIn("-n", c[0])
        self.assertNotIn("devstat", str(calls))
        self.assertEqual(len(s["disks"]), 1)

    def test_controller_alias_does_not_bypass_backoff(self):
        cfg = dict(core.DEFAULTS, devices=["/dev/nvme0n1", "/dev/nvme0n2"], arrays=[], mounts=[])
        with patch.object(core.sys, "platform", "linux"), patch.object(
            core, "run", return_value={"rc": 0, "stdout": ""}
        ) as run:
            core.collect(cfg, {"backoff": {"/dev/nvme0": {"until": 10**12}}})
        self.assertFalse(any(c.args[0][0] == "smartctl" for c in run.call_args_list))

    def test_policy_rejects_duplicate_controller(self):
        p = {
            "schema": 1,
            "devices": {"one": {"path": "/dev/nvme0n1"}, "two": {"path": "/dev/nvme0n2"}},
        }
        with self.assertRaises(ValueError):
            watch.validate_policy(p)

    def test_controller_log_attribution(self):
        s = {
            "disks": {"/dev/nvme0n1": {}},
            "events": [
                {"message": "nvme nvme0: I/O 42 timeout"},
                {"message": "nvme nvme1: controller is down"},
            ],
        }
        self.assertEqual(len(watch.select_events(s, {"path": "/dev/nvme0n1"})), 1)


if __name__ == "__main__":
    unittest.main()
