import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from test_monitor import healthy, stat
from driveskeeper import adapters, core, notify, watch


def policy():
    return {
        "schema": 1,
        "devices": {
            "disk-a": {"path": "/dev/sda", "interval": 3600, "minimum_interval": 300},
            "disk-b": {"path": "/dev/sdb", "interval": 21600, "minimum_interval": 900},
        },
        "mounts": [],
    }


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = [10000.0]

    def collector(self, cfg, old, backend):
        s = healthy()
        s["at"] = self.now[0]
        s["arrays"] = {}
        s["disks"] = {k: v for k, v in s["disks"].items() if k in cfg["devices"]}
        return s

    def scheduler(self, p=None, collector=None, **kw):
        return watch.Scheduler(
            p or policy(),
            self.tmp.name,
            collector=collector or self.collector,
            clock=lambda: self.now[0],
            **kw,
        )

    def test_selected_devices_and_intervals(self):
        s = self.scheduler()
        self.assertEqual(set(s.step()), {"disk-a", "disk-b"})
        self.now[0] += 3600
        self.assertEqual(set(s.step()), {"disk-a"})

    def test_not_due(self):
        s = self.scheduler()
        s.step()
        self.assertEqual(s.step(), {})

    def test_persistent_schedule(self):
        self.scheduler().step()
        self.assertEqual(self.scheduler().step(), {})

    def test_disabled(self):
        p = policy()
        p["devices"]["disk-a"]["enabled"] = False
        self.assertEqual(set(self.scheduler(p).step()), {"disk-b"})

    def test_growing_escalates(self):
        d = policy()["devices"]["disk-a"]
        r = {"severity": "CRITICAL", "findings": [{"key": "growth:counter"}]}
        s = {"disks": {}, "backoff": {}}
        delay, level, _, reason = watch.interval_for(d, r, s, {}, 100)
        self.assertEqual(delay, 1800)
        self.assertEqual(level, 1)
        self.assertEqual(reason, "adaptive-metadata")
        delay, level, _, _ = watch.interval_for(d, r, s, {"level": 2}, 100)
        self.assertEqual(level, 3)
        self.assertEqual(delay, 450)

    def test_adaptive_minimum(self):
        d = policy()["devices"]["disk-b"]
        d["minimum_interval"] = 10000
        delay, *_ = watch.interval_for(
            d, {"severity": "CRITICAL", "findings": [{"key": "growth:x"}]}, {}, {"level": 2}, 0
        )
        self.assertEqual(delay, 10000)

    def test_backoff_overrides_escalation(self):
        d = policy()["devices"]["disk-a"]
        r = {"severity": "CRITICAL", "findings": [{"key": "growth:x"}]}
        s = {
            "disks": {"x": {"commands": {"basic": {"error": "timeout"}}}},
            "backoff": {"x": {"until": 20000}},
        }
        delay, _, _, reason = watch.interval_for(d, r, s, {"level": 3}, 10000)
        self.assertEqual(delay, 10000)
        self.assertEqual(reason, "telemetry-backoff")

    def test_stable_relaxes(self):
        delay, level, _, _ = watch.interval_for(
            policy()["devices"]["disk-a"],
            {"severity": "OK", "findings": []},
            {},
            {"level": 2, "stable_cycles": 2},
            0,
        )
        self.assertEqual(level, 1)
        self.assertEqual(delay, 1800)

    def test_adaptive_disabled(self):
        d = dict(policy()["devices"]["disk-a"], adaptive=False)
        delay, level, _, _ = watch.interval_for(
            d, {"severity": "CRITICAL", "findings": [{"key": "growth:x"}]}, {}, {"level": 3}, 0
        )
        self.assertEqual((delay, level), (3600, 0))

    def test_bad_interval(self):
        p = policy()
        p["devices"]["disk-a"]["interval"] = 1
        with self.assertRaises(ValueError):
            watch.validate_policy(p)

    def test_boolean_interval_rejected(self):
        p = policy()
        p["devices"]["disk-a"]["interval"] = True
        with self.assertRaises(ValueError):
            watch.validate_policy(p)

    def test_unknown_command_key(self):
        p = policy()
        p["devices"]["disk-a"]["command"] = "sh"
        with self.assertRaises(ValueError):
            watch.validate_policy(p)

    def test_path_traversal(self):
        p = policy()
        p["devices"]["disk-a"]["path"] = "/dev/../etc/shadow"
        with self.assertRaises(ValueError):
            watch.validate_policy(p)

    def test_unknown_plugin(self):
        p = policy()
        p["devices"]["disk-a"]["backend"] = "some.python.module"
        with self.assertRaises(ValueError):
            watch.validate_policy(p)

    def test_bsd_stubs_fail_closed(self):
        for name in ["freebsd", "netbsd", "openbsd"]:
            with patch.object(adapters.sys, "platform", name + "14"):
                with self.assertRaises(NotImplementedError):
                    adapters.collect({}, {})

    def test_hw_raid_stub(self):
        with self.assertRaises(NotImplementedError):
            adapters.collect({}, {}, "hardware-raid")

    def test_topology_metadata_only(self):
        calls = []

        def query(args, **kw):
            calls.append(args)
            return {"rc": 0, "json": {"report": []}}

        r = adapters.topology(query)
        self.assertEqual(r["severity"], "OK")
        self.assertEqual({x[0] for x in calls}, {"lsblk", "pvs", "lvs"})
        self.assertFalse(any("--activate" in x for row in calls for x in row))

    def test_topology_unavailable(self):
        self.assertEqual(
            adapters.topology(lambda *a, **kw: {"error": "missing"})["severity"], "UNKNOWN"
        )

    def test_event_attribution(self):
        s = {
            "disks": {"/dev/sdb": {"path": "/sys/devices/ata5/host4"}},
            "events": [
                {"message": "ata5: hard resetting link"},
                {"message": "I/O error dev sda"},
                {"message": "I/O error dev sdb1"},
            ],
        }
        self.assertEqual(len(watch.select_events(s, {"path": "/dev/sdb"})), 2)

    def test_no_idle_write_storm(self):
        s = self.scheduler()
        s.step()
        with patch.object(core, "atomic") as write:
            s.step()
            write.assert_not_called()

    def test_policy_reload_shorter_interval(self):
        s = self.scheduler()
        s.step()
        self.now[0] += 600
        s.policy["devices"]["disk-a"]["interval"] = 600
        self.assertIn("disk-a", s.step())

    def test_email_disabled(self):
        with patch.object(notify.smtplib, "SMTP_SSL") as smtp:
            self.assertFalse(notify.send_mail({}, "disk", {}))
            smtp.assert_not_called()

    def test_email_tls_and_login(self):
        cfg = {
            "enabled": True,
            "host": "smtp.example.invalid",
            "from": "a@example.invalid",
            "to": ["b@example.invalid"],
            "username": "a",
            "password_env": "DK_TEST",
        }
        report = {
            "severity": "WARN",
            "findings": [{"severity": "WARN", "message": "counter increase"}],
        }
        with patch.dict(notify.os.environ, {"DK_TEST": "test-only"}), patch.object(
            notify.smtplib, "SMTP_SSL"
        ) as smtp:
            self.assertTrue(notify.send_mail(cfg, "disk-a", report))
            smtp.return_value.login.assert_called_once()
            smtp.return_value.send_message.assert_called_once()

    def test_insecure_smtp_rejected(self):
        with self.assertRaises(ValueError):
            notify.send_mail({"enabled": True, "transport": "plain"}, "x", {})

    def test_email_failure_visible(self):
        p = policy()
        p["mail"] = {"enabled": True}
        mailer = MagicMock(side_effect=OSError("offline"))

        def bad(cfg, old, backend):
            s = self.collector(cfg, old, backend)
            if "/dev/sdb" in s["disks"]:
                stat(s, "Read Recovery Attempts", 12000)
            return s

        result = self.scheduler(p, collector=bad, mailer=mailer).step()
        self.assertIn("delivery-failed", result["disk-b"]["schedule"]["notification"])

    def test_offline_never_sends_mail(self):
        p = policy()
        p["mail"] = {"enabled": True}
        mailer = MagicMock()
        fixture = Path(__file__).parent / "fixtures/native-sample.json"
        self.scheduler(p, mailer=mailer, replay=str(fixture)).step()
        mailer.assert_not_called()

    def test_policy_symlink_rejected(self):
        p = Path(self.tmp.name)
        (p / "real").write_text(json.dumps(policy()))
        (p / "link").symlink_to(p / "real")
        with self.assertRaises(OSError):
            watch.load_policy(p / "link")

    def test_gui_stub_disabled(self):
        import runpy

        api = runpy.run_path(
            str(Path(__file__).resolve().parents[1] / "GUI/Docker_SPA/control_stub.py")
        )
        with self.assertRaises(NotImplementedError):
            api["configure_schedule"]("disk-a", 300, True, 1)

    def test_mail_deduplicated(self):
        p = policy()
        p["mail"] = {"enabled": True}
        p["devices"]["disk-b"]["interval"] = 900
        mailer = MagicMock(return_value=True)

        def bad(cfg, old, backend):
            snapshot = self.collector(cfg, old, backend)
            if "/dev/sdb" in snapshot["disks"]:
                stat(snapshot, "Read Recovery Attempts", 12000)
            return snapshot

        scheduler = self.scheduler(p, collector=bad, mailer=mailer)
        scheduler.step()
        self.now[0] += 900
        scheduler.step()
        self.assertEqual(mailer.call_count, 1)

    def test_scheduler_unsupported_backend_unknown(self):
        def unsupported(*args):
            raise NotImplementedError("TODO backend")

        result = self.scheduler(collector=unsupported).step()
        self.assertTrue(all(v["report"]["severity"] == "UNKNOWN" for v in result.values()))

    def test_topology_disabled_no_processes(self):
        with patch.object(adapters, "topology") as topology:
            self.scheduler().step()
            topology.assert_not_called()

    def test_lvm_readonly_flags(self):
        calls = []

        def query(args, **kw):
            calls.append(args)
            return {"rc": 0, "json": {}}

        adapters.topology(query)
        self.assertTrue(all("--readonly" in row for row in calls if row[0] in ["pvs", "lvs"]))

    def test_empty_replay_never_falls_back_to_live(self):
        collector = MagicMock()
        mailer = MagicMock()
        p = policy()
        p["mail"] = {"enabled": True}
        p["topology"] = {"enabled": True}
        with patch.object(adapters, "topology") as topology:
            self.scheduler(p, collector=collector, mailer=mailer, replay="").step()
            collector.assert_not_called()
            mailer.assert_not_called()
            topology.assert_not_called()

    def test_empty_bpf_parse_never_attaches(self):
        from driveskeeper import ebpf

        with patch.object(ebpf, "run") as command:
            with self.assertRaises(OSError):
                ebpf.main(["--parse", "", "--directory", self.tmp.name])
            command.assert_not_called()

    def test_bsd_topology_does_not_run_linux_tools(self):
        with patch.object(adapters.sys, "platform", "openbsd8"), patch.object(
            core, "run"
        ) as command:
            self.assertEqual(adapters.topology()["severity"], "UNKNOWN")
            command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
