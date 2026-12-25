"""Read-only legacy install preflight, private backup verification and recovery plan."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("legacy_migrate", ROOT / "packaging/linux/migrate.py")
migrate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migrate)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.local_bin = self.base / "local-bin"
        self.local_bin.mkdir()
        self.manual = self.base / "usr/local/lib/android-workspace"
        self.manual.mkdir(parents=True)

    def runner_for(self, service_output="", tmux_output="", tmux_rc=0, tmux_error=""):
        def run(args, **_kwargs):
            if any("systemctl" in arg for arg in args):
                return CompletedProcess(args, 0, service_output, "")
            return CompletedProcess(args, tmux_rc, tmux_output, tmux_error)
        return run

    def test_preflight_defers_for_active_app_or_attached_tmux_client(self):
        runner = self.runner_for(
            "android-workspace@7.service loaded active running Demo\n",
            "0\n1\n",
        )
        result = migrate.preflight(self.home, manual_root=self.manual, local_bin=self.local_bin, runner=runner)
        self.assertTrue(result["defer"])
        self.assertEqual(result["active_service_count"], 1)
        self.assertEqual(result["tmux_session_count"], 2)
        self.assertEqual(result["attached_client_count"], 1)
        self.assertTrue(any("attached" in reason for reason in result["defer_reasons"]))

    def test_multiple_displays_can_attach_to_the_same_tmux_session(self):
        result = migrate.preflight(self.home, manual_root=self.manual, local_bin=self.local_bin,
                                   runner=self.runner_for(tmux_output="0\n0\n2\n0\n"))
        self.assertTrue(result["defer"])
        self.assertEqual(result["tmux_session_count"], 4)
        self.assertEqual(result["attached_client_count"], 2)

    def test_preflight_defers_when_state_cannot_be_checked(self):
        def unavailable(*_args, **_kwargs):
            raise FileNotFoundError("mocked")
        result = migrate.preflight(self.home, manual_root=self.manual, local_bin=self.local_bin, runner=unavailable)
        self.assertTrue(result["defer"])
        self.assertIsNone(result["tmux_session_count"])

    def test_preflight_allows_quiet_state_and_inventories_named_links(self):
        path = self.local_bin / "android-ssh"
        path.symlink_to("/usr/lib/android-workspace/legacy/src/android_workspace/transport.py")
        units = self.home / ".config/systemd/user"
        (units / "default.target.wants").mkdir(parents=True)
        (units / "default.target.wants/android-workspace-hub.service").symlink_to(
            "/usr/lib/systemd/user/android-workspace-hub.service"
        )
        runner = self.runner_for(tmux_rc=1, tmux_error="no server running")
        result = migrate.preflight(self.home, manual_root=self.manual, local_bin=self.local_bin, runner=runner)
        self.assertFalse(result["defer"])
        self.assertEqual({Path(item["path"]).name for item in result["owned_links"]},
                         {"android-ssh", "android-workspace-hub.service"})
        self.assertTrue(any(item["path"] == str(self.manual) for item in [result["manual_install"]]))


class BackupRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.local_bin = self.base / "local-bin"
        self.local_bin.mkdir()
        config = self.home / ".config/android-workspace"
        config.mkdir(parents=True)
        (config / "devices.json").write_text("{}\n", encoding="utf-8")
        units = self.home / ".config/systemd/user"
        units.mkdir(parents=True)
        (units / "android-workspace-hub.service").write_text("ExecStart=/old/hub.py\n", encoding="utf-8")
        dropin = units / "android-workspace@.service.d"
        dropin.mkdir()
        (dropin / "override.conf").write_text("[Service]\nRestartSec=7\n", encoding="utf-8")
        (units / "unrelated.service").write_text("Keep me\n", encoding="utf-8")

    def test_backup_includes_only_app_units_and_verifies(self):
        destination = self.base / "private-backup"
        _, plan = migrate.backup(self.home, destination, local_bin=self.local_bin)
        self.assertIn(".config/systemd/user/android-workspace-hub.service", {x["path"] for x in plan})
        self.assertIn(".config/systemd/user/android-workspace@.service.d/override.conf", {x["path"] for x in plan})
        self.assertNotIn(".config/systemd/user/unrelated.service", {x["path"] for x in plan})
        migrate.backup(self.home, destination, apply=True, local_bin=self.local_bin, revision="1.0.0-rc1")
        manifest = migrate.verify_backup(destination)
        self.assertEqual(len(manifest["files"]), 3)
        self.assertEqual(manifest["revision"], "1.0.0-rc1")
        self.assertTrue(manifest["created_utc"].endswith("+00:00"))
        self.assertIsNone(manifest["review_date"])
        self.assertTrue(all(item["backup_mode"] == 0o600 for item in manifest["files"]))

    def test_verification_detects_changed_backup_content(self):
        destination = self.base / "private-backup"
        migrate.backup(self.home, destination, apply=True, local_bin=self.local_bin)
        (destination / ".config/android-workspace/devices.json").write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            migrate.verify_backup(destination)

    def test_recovery_dry_run_reports_conflicts_without_writing(self):
        destination = self.base / "private-backup"
        migrate.backup(self.home, destination, apply=True, local_bin=self.local_bin)
        before = (self.home / ".config/android-workspace/devices.json").read_bytes()
        plan = migrate.recovery_plan(destination, self.home)
        self.assertTrue(all(item["conflict"] for item in plan))
        self.assertEqual((self.home / ".config/android-workspace/devices.json").read_bytes(), before)

    def test_backup_records_link_target_without_following_it(self):
        link = self.local_bin / "android-ssh"
        link.symlink_to("/usr/local/lib/android-workspace/transport.py")
        destination = self.base / "private-backup"
        migrate.backup(self.home, destination, apply=True, local_bin=self.local_bin,
                       package_bin=self.base / "empty-package-bin")
        manifest = migrate.verify_backup(destination)
        saved = next(item for item in manifest["owned_links"] if item["path"] == str(link))
        self.assertEqual(saved["target"], "/usr/local/lib/android-workspace/transport.py")
        self.assertFalse((destination / "usr/local/lib/android-workspace/transport.py").exists())


if __name__ == "__main__":
    unittest.main()
