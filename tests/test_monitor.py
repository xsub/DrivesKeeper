import copy
import fcntl
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from driveskeeper import core as m
from driveskeeper import ebpf as b

ROOT = Path(__file__).resolve().parent / "fixtures"


def healthy():
    s = m.normalize(m.load(ROOT / "native-sample.json"))
    s["coverage"] = []
    s["events"] = []
    s["arrays"] = {
        "/dev/md0": dict(
            uuid="array-1",
            degraded="0",
            sync_action="idle",
            array_state="clean",
            members={"sda1": "in_sync"},
        )
    }
    for d in s["disks"].values():
        for c in d["commands"].values():
            c["seconds"] = 0.01
            j = c["json"]
            for page in j.get("ata_device_statistics", {}).get("pages", []):
                for x in page.get("table", []):
                    if x["name"] in m.COUNTERS:
                        x["value"] = 0
            for x in j.get("sata_phy_event_counters", {}).get("table", []):
                x["value"] = 0
            for x in j.get("ata_smart_attributes", {}).get("table", []):
                if str(x["id"]) in ["5", "196", "197", "198", "199"]:
                    x["raw"]["value"] = 0
    return s


def stat(s, name, value):
    for p in s["disks"]["/dev/sdb"]["commands"]["statistics"]["json"]["ata_device_statistics"][
        "pages"
    ]:
        for x in p.get("table", []):
            if x["name"] == name:
                x["value"] = value
                return
    raise AssertionError(name)


class Monitor(unittest.TestCase):
    def setUp(self):
        self.s = healthy()

    def check(self, s=None, old=None, cfg=None):
        return m.evaluate(s or self.s, old, dict({"arrays": ["/dev/md0"]}, **(cfg or {})))

    def keys(self, r):
        return [x["key"] for x in r["findings"]]

    def test_healthy(self):
        self.assertEqual(self.check()[0]["severity"], "OK")

    def test_sample_passed_still_critical(self):
        r, _ = self.check(m.normalize(m.load(ROOT / "native-sample.json")))
        self.assertEqual(r["severity"], "CRITICAL")
        self.assertTrue(any(x.startswith("media-history:") for x in self.keys(r)))

    def test_access_denied_not_healthy(self):
        r, _ = self.check(m.normalize(m.load(ROOT / "access-denied.json")))
        self.assertEqual(r["severity"], "UNKNOWN")

    def test_growth(self):
        _, old = self.check()
        stat(self.s, "Read Recovery Attempts", 1)
        self.assertEqual(self.check(old=old)[0]["severity"], "CRITICAL")

    def test_existing_small_count_not_hidden(self):
        stat(self.s, "Read Recovery Attempts", 1)
        self.assertEqual(self.check()[0]["severity"], "WARN")

    def test_identity_rename(self):
        _, old = self.check()
        self.s["disks"]["/dev/sdz"] = self.s["disks"].pop("/dev/sdb")
        self.assertEqual(self.check(old=old)[0]["severity"], "OK")

    def test_replacement(self):
        _, old = self.check()
        j = self.s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        j["serial_number"] = "new"
        j.pop("wwn")
        self.assertEqual(self.check(old=old)[0]["severity"], "CRITICAL")

    def test_duplicate_identity(self):
        self.s["disks"]["/dev/sdz"] = copy.deepcopy(self.s["disks"]["/dev/sdb"])
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_missing_disk(self):
        _, old = self.check()
        self.s["disks"].pop("/dev/sdb")
        self.assertEqual(self.check(old=old)[0]["severity"], "CRITICAL")

    def test_expected_serial(self):
        self.assertEqual(
            self.check(cfg={"expected_serials": ["missing"]})[0]["severity"], "CRITICAL"
        )

    def test_counter_reset(self):
        stat(self.s, "Read Recovery Attempts", 5)
        _, old = self.check()
        stat(self.s, "Read Recovery Attempts", 0)
        r, _ = self.check(old=old)
        self.assertTrue(any(x.startswith("reset:") for x in self.keys(r)))

    def test_reboot_same_serial(self):
        _, old = self.check()
        self.s["boot"] = "newboot"
        self.assertEqual(self.check(old=old)[0]["severity"], "OK")

    def test_smart_failed(self):
        self.s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]["smart_status"]["passed"] = False
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_smart_bitmask_8(self):
        self.s["disks"]["/dev/sdb"]["commands"]["basic"]["rc"] = 8
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_smart_bitmask_64(self):
        self.s["disks"]["/dev/sdb"]["commands"]["basic"]["rc"] = 64
        self.assertEqual(self.check()[0]["severity"], "WARN")

    def test_smart_bitmask_4(self):
        self.s["disks"]["/dev/sdb"]["commands"]["basic"]["rc"] = 4
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_timeout(self):
        self.s["disks"]["/dev/sdb"]["commands"]["basic"] = {"error": "timeout"}
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_partial_not_baselined(self):
        _, old = self.check()
        self.s["disks"]["/dev/sdb"]["commands"]["phy"] = {}
        r, new = self.check(old=old)
        self.assertEqual(new["disks"], old["disks"])
        self.assertNotEqual(r["severity"], "OK")

    def test_unknown_preserves_critical(self):
        stat(self.s, "Read Recovery Attempts", 10000)
        _, old = self.check()
        self.s["disks"]["/dev/sdb"]["commands"] = {}
        self.assertEqual(self.check(old=old)[0]["severity"], "CRITICAL")

    def test_empty(self):
        self.s["disks"] = {}
        self.s["arrays"] = {}
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_missing_arrays(self):
        _, old = self.check()
        self.s["arrays"] = {}
        self.assertEqual(self.check(old=old)[0]["severity"], "CRITICAL")

    def test_degraded(self):
        self.s["arrays"]["/dev/md0"]["degraded"] = "1"
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_faulty_member(self):
        self.s["arrays"]["/dev/md0"]["members"]["sda1"] = "faulty"
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_rebuild_stalled(self):
        a = self.s["arrays"]["/dev/md0"]
        a.update(sync_action="recover", sync_completed="100 / 1000")
        _, old = self.check()
        self.s["at"] += 2000
        self.assertEqual(self.check(old=old)[0]["severity"], "CRITICAL")

    def test_rebuild_progress(self):
        a = self.s["arrays"]["/dev/md0"]
        a.update(sync_action="recover", sync_completed="100 / 1000")
        _, old = self.check()
        self.s["at"] += 2000
        a["sync_completed"] = "200 / 1000"
        self.assertEqual(self.check(old=old)[0]["severity"], "WARN")

    def test_disk_full(self):
        self.s["mounts"]["/"] = dict(available_bytes=1, available_inodes=99999)
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_inode_full(self):
        self.s["mounts"]["/"] = dict(available_bytes=10**12, available_inodes=1)
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_fresh_log(self):
        self.s["events"] = [dict(id="x", at=self.s["at"], message="ata5: hard resetting link")]
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_old_log_and_dedup(self):
        self.s["events"] = [dict(id="x", at=0, message="ata5: hard resetting link")]
        r, old = self.check()
        r2, old2 = self.check(old=old)
        r3, _ = self.check(old=old2)
        self.assertEqual(r["severity"], "WARN")
        self.assertEqual(r2["transitions"], [])
        self.assertEqual(r3["transitions"], [])

    def test_cursor_advance_no_false_recovery(self):
        self.s["events"] = [dict(id="x", at=0, message="ata5: hard resetting link")]
        _, old = self.check()
        self.s["events"] = []
        r, _ = self.check(old=old)
        self.assertFalse(any(t["event"] == "RECOVERED" for t in r["transitions"]))

    def test_dm_fault_excluded(self):
        self.s["events"] = [dict(id="x", at=self.s["at"], message="I/O error, dev dm-9")]
        self.assertEqual(self.check()[0]["severity"], "OK")

    def test_future_snapshot_rejected(self):
        _, old = self.check()
        self.s["at"] -= 10
        with self.assertRaises(ValueError):
            self.check(old=old)

    def test_recovery(self):
        self.s["arrays"]["/dev/md0"]["degraded"] = "1"
        _, old = self.check()
        self.s["arrays"]["/dev/md0"]["degraded"] = "0"
        r, _ = self.check(old=old)
        self.assertTrue(any(t["event"] == "RECOVERED" for t in r["transitions"]))

    def test_vendor_raw_not_used(self):
        a = self.s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]["ata_smart_attributes"][
            "table"
        ][0]
        a["raw"]["value"] = 10**12
        self.assertEqual(self.check()[0]["severity"], "OK")

    def test_ebpf_missing(self):
        self.assertEqual(self.check(cfg={"ebpf_required": True})[0]["severity"], "UNKNOWN")

    def test_ebpf_stale(self):
        self.s["ebpf"] = dict(status="ok", at=0, devices={})
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_ebpf_error(self):
        self.s["ebpf"] = dict(status="ok", at=self.s["at"], devices={"/dev/sdb": {"errors": 1}})
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_ebpf_long_io(self):
        self.s["ebpf"] = dict(
            status="ok", at=self.s["at"], devices={"/dev/sdb": {"long_io_count": 1}}
        )
        self.assertEqual(self.check()[0]["severity"], "WARN")

    def test_ebpf_histogram(self):
        d = b.parse_histograms(
            "{'val_type':'msecs','disk':'sdb','data':[{'interval-start':2048,'interval-end':4095,'count':2}]}"
        )
        self.assertEqual(d["/dev/sdb"]["long_io_count"], 2)

    def test_ebpf_invalid_units(self):
        with self.assertRaises(ValueError):
            b.parse_histograms('{"val_type":"usecs"}')

    def test_ebpf_no_samples(self):
        self.assertEqual(b.parse_histograms(""), {})

    def test_atomic_enospc(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "state"
            p.write_text("old")
            with patch.object(m.os, "statvfs") as f:
                f.return_value.f_bavail = 0
                f.return_value.f_frsize = 4096
                with self.assertRaises(OSError):
                    m.atomic(p, {}, m.DEFAULTS)
            self.assertEqual(p.read_text(), "old")

    def test_atomic_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                m.atomic(Path(tmp) / "state", {"x": "long"}, dict(m.DEFAULTS, max_state=1))

    def test_runner_timeout(self):
        d = m.run([sys.executable, "-c", "import time;time.sleep(10)"], timeout=0.1)
        self.assertEqual(d["error"], "timeout")
        self.assertLess(d["seconds"], 2)

    def test_runner_output_budget(self):
        d = m.run([sys.executable, "-c", 'print("x"*100000)'], limit=100)
        self.assertEqual(d["error"], "output-limit")

    def test_cli_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(Path(tmp) / "lock", "w") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                p = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "driveskeeper",
                        "replay",
                        "--input",
                        str(ROOT / "native-sample.json"),
                        "--directory",
                        tmp,
                    ],
                    capture_output=True,
                    env=dict(
                        __import__("os").environ,
                        PYTHONPATH=str(Path(m.__file__).resolve().parents[1]),
                    ),
                )
            self.assertEqual(p.returncode, 3)
            self.assertIn(b"owns the lock", p.stderr)

    def test_config_pinned_uuid(self):
        self.assertEqual(
            self.check(cfg={"expected_array_uuids": ["missing"]})[0]["severity"], "CRITICAL"
        )

    def test_invalid_identity_coverage(self):
        j = self.s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        j.pop("serial_number")
        j.pop("wwn")
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_normal_boot_reset_counts(self):
        stat(self.s, "Number of Hardware Resets", 44)
        for c in self.s["disks"]["/dev/sdb"]["commands"]["phy"]["json"]["sata_phy_event_counters"][
            "table"
        ]:
            if "COMRESET" in c["name"]:
                c["value"] = 3
            if "PhyRdy" in c["name"]:
                c["value"] = 2
        self.assertEqual(self.check()[0]["severity"], "OK")

    def test_gap_not_forgotten(self):
        self.s["coverage"] = ["Journal row limit reached; possible gap"]
        _, old = self.check()
        self.s["coverage"] = []
        r, _ = self.check(old=old)
        self.assertEqual(r["severity"], "UNKNOWN")

    def test_history_bounded(self):
        _, old = self.check()
        for i in range(30):
            self.s["at"] += 1
            _, old = self.check(old=old)
        self.assertEqual(len(old["history"]), 24)

    def test_collector_readonly_and_backoff(self):
        calls = []

        def fake(args, *unused):
            calls.append(args)
            if args[0] == "smartctl":
                return dict(error="timeout", seconds=18)
            if args[0] == "journalctl":
                return dict(rc=0, stdout="")
            return dict(rc=0, stdout="MD_UUID=array-1")

        cfg = dict(m.DEFAULTS, devices=["/dev/sdb"], arrays=[], mounts=[])
        with patch.object(m.sys, "platform", "linux"), patch.object(m, "run", side_effect=fake):
            a = m.collect(cfg, {})
            b2 = m.collect(cfg, {"backoff": a["backoff"]})
        self.assertEqual(sum(x[0] == "smartctl" for x in calls), 1)
        self.assertIn("backoff", b2["disks"]["/dev/sdb"]["commands"]["basic"]["error"])
        self.assertFalse(any("scterc" in x or "-t" in x for row in calls for x in row))

    def test_ebpf_loss(self):
        self.s["ebpf"] = dict(status="ok", at=self.s["at"], devices={}, lost=1)
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_ebpf_unmapped(self):
        self.s["ebpf"] = dict(status="ok", at=self.s["at"], devices={"/dev/other": {}})
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")

    def test_array_frozen(self):
        self.s["arrays"]["/dev/md0"]["sync_action"] = "frozen"
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_pending_sector(self):
        for x in self.s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]["ata_smart_attributes"][
            "table"
        ]:
            if x["id"] == 197:
                x["raw"]["value"] = 1
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_python38_syntax(self):
        import ast

        for name in ["core.py", "ebpf.py"]:
            ast.parse((Path(m.__file__).parent / name).read_text(), feature_version=(3, 8))

    def test_temperature_critical(self):
        for c in self.s["disks"]["/dev/sdb"]["commands"].values():
            if "temperature" in c["json"]:
                c["json"]["temperature"]["current"] = 65
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_temperature_warning(self):
        for c in self.s["disks"]["/dev/sdb"]["commands"].values():
            if "temperature" in c["json"]:
                c["json"]["temperature"]["current"] = 56
        self.assertEqual(self.check()[0]["severity"], "WARN")

    def test_power_loss_same_boot(self):
        _, old = self.check()
        stat(self.s, "Lifetime Power-On Resets", 1)
        self.assertEqual(self.check(old=old)[0]["severity"], "WARN")

    def test_normal_power_history(self):
        stat(self.s, "Lifetime Power-On Resets", 24)
        self.assertEqual(self.check()[0]["severity"], "OK")

    def test_expected_powercycle_on_reboot(self):
        _, old = self.check()
        self.s["boot"] = "newboot"
        stat(self.s, "Lifetime Power-On Resets", 1)
        self.assertEqual(self.check(old=old)[0]["severity"], "OK")

    def test_mechanical_start_failure(self):
        stat(self.s, "Number of Mechanical Start Failures", 1)
        self.assertEqual(self.check()[0]["severity"], "CRITICAL")

    def test_text_matches_json_report(self):
        r, _ = self.check()
        self.assertIn("DrivesKeeper: OK", m.text_report(r))

    def test_standalone_disk_no_raid_required(self):
        self.s["arrays"] = {}
        self.assertEqual(self.check(cfg={"arrays": []})[0]["severity"], "OK")

    def test_nvme_not_falsely_complete(self):
        j = self.s["disks"]["/dev/sdb"]["commands"]["basic"]["json"]
        j.pop("ata_smart_attributes")
        j["nvme_smart_health_information_log"] = {"critical_warning": 0}
        self.assertEqual(self.check()[0]["severity"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
