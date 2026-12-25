import importlib.util
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import io
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "packaging/linux/package.py"
spec = importlib.util.spec_from_file_location("linux_package", SCRIPT)
linux_package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(linux_package)
MIGRATE_SCRIPT = ROOT / "packaging/linux/migrate.py"
migrate_spec = importlib.util.spec_from_file_location("linux_migrate", MIGRATE_SCRIPT)
linux_migrate = importlib.util.module_from_spec(migrate_spec)
migrate_spec.loader.exec_module(linux_migrate)


class LinuxPackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.payload = self.base / "payload"
        (self.payload / "bin").mkdir(parents=True)
        executable = self.payload / "bin/android-workspace"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        (self.payload / "lib/runtime.dat").parent.mkdir()
        (self.payload / "lib/runtime.dat").write_bytes(b"runtime")
        helpers = self.payload / "helpers"
        helpers.mkdir()
        for arch in linux_package.HELPERS:
            (helpers / ("usbssh-" + arch)).write_bytes(b"helper-" + arch.encode())
        (helpers / "scrcpy-server").write_bytes(b"server")
        pycache = self.payload / "app/__pycache__"
        pycache.mkdir(parents=True)
        (pycache / "ignored.pyc").write_bytes(b"bytecode")
        self.output = self.base / "out"

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def ar_members(path):
        members = {}
        with path.open("rb") as stream:
            if stream.read(8) != b"!<arch>\n":
                raise AssertionError("invalid ar archive")
            while True:
                header = stream.read(60)
                if not header:
                    break
                name = header[:16].decode("ascii").strip().rstrip("/")
                size = int(header[48:58].decode("ascii").strip())
                members[name] = stream.read(size)
                if size % 2:
                    stream.read(1)
        return members

    def test_payload_requires_executable_entrypoint(self):
        (self.payload / "bin/android-workspace").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "executable bin/android-workspace"):
            linux_package.payload_files(self.payload)

    def test_payload_rejects_symlink(self):
        (self.payload / "link").symlink_to("lib/runtime.dat")
        with self.assertRaisesRegex(ValueError, "symlinks are not supported"):
            linux_package.payload_files(self.payload)

    def test_payload_rejects_local_pairing_material(self):
        private_dir = self.payload / ".android"
        private_dir.mkdir()
        (private_dir / "adbkey").write_text("local-only", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "credential or pairing"):
            linux_package.payload_files(self.payload)

    def test_payload_rejects_unsafe_filename(self):
        (self.payload / "bad\\name").write_text("bad", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unsafe path"):
            linux_package.payload_files(self.payload)

    def test_portable_only_archive_has_payload_root_and_manifest(self):
        linux_package.build(type("Args", (), {"version": "1.0.0", "payload": self.payload,
                                               "output": self.output, "only": "portable"})())
        archive = self.output / "android-workspace-1.0.0-linux-x86_64.tar.gz"
        with tarfile.open(archive, "r:gz") as tf:
            names = set(tf.getnames())
        prefix = "android-workspace-1.0.0-linux-x86_64/"
        self.assertIn(prefix + "bin/android-workspace", names)
        self.assertIn(prefix + "lib/runtime.dat", names)
        self.assertIn(prefix + "android-workspace-package.json", names)
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), [archive.name])

    def test_deb_contains_expected_integrations_and_five_helpers(self):
        linux_package.build(type("Args", (), {"version": "1.0.0", "payload": self.payload,
                                               "output": self.output, "only": "deb"})())
        archive = self.output / "android-workspace-1.0.0-linux-x86_64.deb"
        members = self.ar_members(archive)
        self.assertEqual(members["debian-binary"], b"2.0\n")
        with tarfile.open(fileobj=io.BytesIO(members["data.tar.gz"]), mode="r:gz") as tf:
            names = set(tf.getnames())
            templated = {
                "usr/lib/systemd/user/android-workspace-hub.service": "ExecStart=/usr/bin/python3 -Bu /usr/lib/android-workspace/legacy/src/android_workspace/hub.py",
                "usr/lib/systemd/user/android-workspace-tmux.service": "ExecStart=/usr/bin/tmux -L android -f /usr/lib/android-workspace/legacy/src/android_workspace/tmux.conf -D",
                "usr/lib/systemd/user/android-workspace@.service": "ExecStart=/usr/bin/python3 -Bu /usr/lib/android-workspace/legacy/src/android_workspace/dashboard.py",
                "etc/xdg/autostart/android-workspace.desktop": "OnlyShowIn=XFCE;",
                "usr/share/applications/android-workspace.desktop": "Exec=android-workspace",
            }
            for member, expected in templated.items():
                self.assertIn(member, names)
                content = tf.extractfile(member).read().decode("utf-8")
                self.assertIn(expected, content)
                self.assertNotIn("@APP_SOURCE_DIR@", content)
                self.assertNotIn("/usr/local/lib/android-workspace", content)
                self.assertNotIn("/Users/", content)
        tf = tarfile.open(fileobj=io.BytesIO(members["data.tar.gz"]), mode="r:gz")
        for arch in linux_package.HELPERS:
            self.assertIn("usr/lib/android-workspace/usbssh-" + arch, names)
        self.assertIn("usr/share/icons/hicolor/scalable/apps/android-workspace.svg", names)
        self.assertIn("usr/share/applications/android-workspace.desktop", names)
        for command in linux_package.COMMANDS:
            self.assertIn("usr/bin/" + command, names)
        self.assertIn("usr/lib/android-workspace/helpers/scrcpy-server", names)
        for arch in linux_package.HELPERS:
            self.assertIn("usr/lib/android-workspace/helpers/usbssh-" + arch, names)
            self.assertIn("usr/lib/android-workspace/usbssh-" + arch, names)
            self.assertEqual(tf.getmember("usr/lib/android-workspace/usbssh-" + arch).mode & 0o777, 0o755)
        self.assertFalse(any("__pycache__" in name or name.endswith((".pyc", ".pyo")) for name in names))
        self.assertIn("usr/lib/android-workspace/backup-user-state.py", names)
        launcher = tf.extractfile("usr/bin/android-workspace").read().decode("utf-8")
        self.assertIn('qt_modes = {"--version", "--self-test", "--capture-synthetic", "--import-identities", "--dashboard", "--verify-live", "--desktop-check"}', launcher)
        self.assertIn('"xfce" not in desktops.casefold()', launcher)
        self.assertIn('legacy + "/launch.py"', launcher)
        self.assertIn('arg for arg in args if arg != "--dashboard"', launcher)
        commands = {
            "android-ssh": "transport.py",
            "android-tmux": "mux.py",
            "android-wireless": "wireless.py",
            "android-restore-sound": "restore_sound.py",
        }
        for command, module in commands.items():
            script = tf.extractfile("usr/bin/" + command).read().decode("utf-8")
            self.assertIn("/usr/bin/python3 -Bu", script)
            self.assertIn("/legacy/src/android_workspace/" + module, script)
            self.assertIn('"$@"', script)
        control = tarfile.open(fileobj=io.BytesIO(members["control.tar.gz"]), mode="r:gz")
        depends = control.extractfile("./control").read().decode("utf-8")
        self.assertIn("openssh-client", depends)
        self.assertIn("gir1.2-vte-2.91", depends)
        self.assertIn("xfce4-session", depends)
        self.assertNotIn("Depends: adb, scrcpy, tmux, systemd, xfce4,", depends)

    def test_deb_data_tar_has_ordered_root_directories_and_preserves_files(self):
        notice = self.payload / "THIRD_PARTY_NOTICES.txt"
        notice.write_text("notice contents stay intact\n", encoding="utf-8")
        linux_package.build(type("Args", (), {"version": "1.0.0", "payload": self.payload,
                                               "output": self.output, "only": "deb"})())
        archive = self.output / "android-workspace-1.0.0-linux-x86_64.deb"
        members = self.ar_members(archive)
        with tarfile.open(fileobj=io.BytesIO(members["data.tar.gz"]), mode="r:gz") as tf:
            records = tf.getmembers()
            directories = [member for member in records if member.isdir()]
            regular_files = [member for member in records if member.isfile()]
            self.assertTrue(directories)
            self.assertEqual(records, directories + regular_files)
            self.assertEqual([member.name for member in directories], sorted(
                (member.name for member in directories), key=lambda name: (name.count("/"), name)))
            directory_names = {member.name for member in directories}
            self.assertNotIn("/", {member.name for member in directories})
            for expected_dir in (
                    "etc", "etc/xdg", "etc/xdg/autostart", "usr", "usr/bin", "usr/lib",
                    "usr/lib/android-workspace", "usr/lib/systemd/user", "usr/share",
                    "usr/share/applications", "usr/share/icons/hicolor/scalable/apps"):
                self.assertIn(expected_dir, directory_names)
            for member in directories:
                self.assertEqual((member.uid, member.gid), (0, 0))
                self.assertEqual((member.uname, member.gname), ("root", "root"))
                self.assertEqual(member.mode & 0o777, 0o755)

            by_name = {member.name: member for member in regular_files}
            self.assertEqual(tf.extractfile(by_name["usr/lib/android-workspace/THIRD_PARTY_NOTICES.txt"])
                             .read(), b"notice contents stay intact\n")
            self.assertEqual(tf.extractfile(by_name["usr/lib/android-workspace/lib/runtime.dat"])
                             .read(), b"runtime")
            self.assertEqual(tf.extractfile(by_name["usr/lib/android-workspace/helpers/scrcpy-server"])
                             .read(), b"server")

    def test_deb_runtime_paths_longer_than_tar_name_field(self):
        # Plugin paths trigger extended headers even when a minimal payload fits.
        relative = Path("lib") / ("plugin-" + "a" * 84) / ("decoder-" + "b" * 105 + ".so")
        runtime = self.payload / relative
        runtime.parent.mkdir(parents=True)
        runtime.write_bytes(b"test runtime")
        linux_package.build(type("Args", (), {"version": "1.0.0-preview.2", "payload": self.payload,
                                               "output": self.output, "only": "deb"})())
        package = self.output / "android-workspace-1.0.0-preview.2-linux-x86_64.deb"
        installed = Path("usr/lib/android-workspace") / relative
        with tarfile.open(fileobj=io.BytesIO(self.ar_members(package)["data.tar.gz"]),
                          mode="r:gz") as archive:
            self.assertGreater(len(installed.parent.as_posix()), 100)
            self.assertFalse(any(record.pax_headers for record in archive))
            self.assertEqual(archive.extractfile(installed.as_posix()).read(), runtime.read_bytes())
        if all(shutil.which(tool) for tool in ("dpkg", "dpkg-deb", "dpkg-query")):
            from ci.candidate import unpack_debian
            destination = self.base / "new-install"
            unpack_debian(package, destination, "1.0.0-preview.2")
            self.assertEqual((destination / installed).read_bytes(), runtime.read_bytes())

    def test_deb_directory_builder_rejects_unsafe_member_paths(self):
        for name in ("/usr/lib/android-workspace/file", "usr/lib/../etc/passwd",
                     "usr/lib//android-workspace/file", "usr/lib/./android-workspace/file",
                     "usr\\lib\\android-workspace\\file"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "unsafe Debian archive path"):
                linux_package.deb_data_entries([(None, name, 0o644)])

    def test_flatpak_appdir_uses_supported_runtime_and_scoped_permissions(self):
        _, files = linux_package.payload_files(self.payload)
        pairs = [(self.payload / rel, rel) for _, rel in files]
        appdir = self.base / "appdir"
        linux_package.write_flatpak_tree(ROOT, self.payload, pairs, "1.0.0", appdir)
        metadata = (appdir / "metadata").read_text()
        self.assertIn("org.freedesktop.Platform/x86_64/25.08", metadata)
        self.assertIn("shared=network", metadata)
        self.assertIn("sockets=wayland;fallback-x11;", metadata)
        self.assertNotIn("pipewire", metadata)
        self.assertNotIn("host", metadata)
        self.assertTrue((appdir / "files/bin/android-workspace").is_file())
        icon_path = appdir / "files/share/icons/hicolor/256x256/apps" / (linux_package.APP_ID + ".png")
        self.assertTrue(icon_path.is_file())
        self.assertEqual(icon_path.read_bytes(), (ROOT / "assets/android-workspace.png").read_bytes())
        self.assertNotIn("--disable-sandbox", metadata)

    def test_flatpak_export_and_bundle_commands_are_used(self):
        with mock.patch.object(linux_package.shutil, "which", return_value="flatpak"), \
             mock.patch.object(linux_package.subprocess, "run") as run:
            run.side_effect = lambda args, **kwargs: (Path(args[3]).write_bytes(b"bundle")
                                                      if args[1] == "build-bundle" else None)
            linux_package.make_flatpak(ROOT, self.payload, linux_package.payload_files(self.payload)[1],
                                       "1.0.0", self.output / "out.flatpak")
            commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual([cmd[1] for cmd in commands], ["build-finish", "build-export", "build-bundle"])
        self.assertIn("--command=android-workspace", commands[0])
        self.assertIn("--arch=x86_64", commands[1])
        self.assertEqual(commands[2][-1], "stable")
        self.assertEqual(commands[1][-1], "stable")


class MigrationBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        config = self.home / ".config/android-workspace"
        config.mkdir(parents=True)
        (config / "devices.json").write_text("{}\n", encoding="utf-8")
        (config / "wireless.json").write_text("{\"devices\": []}\n", encoding="utf-8")
        share = self.home / ".local/share/android-workspace"
        share.mkdir(parents=True)
        (share / "id_ed25519").write_text("private-key", encoding="utf-8")
        (share / "id_ed25519.pub").write_text("public-key", encoding="utf-8")
        (share / "sound-before-phone-1.json").write_text("{}\n", encoding="utf-8")
        (share / "unrelated.txt").write_text("leave alone", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_default_plan_is_read_only_and_allowlisted(self):
        destination = self.home / "state-backup"
        target, records = linux_migrate.backup(self.home, destination)
        self.assertEqual(target, destination)
        self.assertFalse(destination.exists())
        self.assertEqual({record["path"] for record in records}, {
            ".config/android-workspace/devices.json",
            ".config/android-workspace/wireless.json",
            ".local/share/android-workspace/id_ed25519",
            ".local/share/android-workspace/id_ed25519.pub",
            ".local/share/android-workspace/sound-before-phone-1.json",
        })

    def test_apply_creates_private_backup_and_preserves_source(self):
        destination = self.home / "state-backup"
        linux_migrate.backup(self.home, destination, apply=True)
        copied = destination / ".local/share/android-workspace/id_ed25519"
        self.assertEqual(copied.read_text(encoding="utf-8"), "private-key")
        self.assertEqual(copied.stat().st_mode & 0o777, 0o600)
        self.assertTrue((destination / "backup-manifest.json").is_file())
        self.assertTrue((self.home / ".config/android-workspace/devices.json").is_file())
        self.assertFalse((destination / ".local/share/android-workspace/unrelated.txt").exists())

    def test_existing_backup_is_never_overwritten(self):
        destination = self.home / "state-backup"
        destination.mkdir()
        marker = destination / "keep"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "already exists"):
            linux_migrate.backup(self.home, destination, apply=True)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_symlinked_user_state_is_rejected(self):
        config = self.home / ".config/android-workspace/devices.json"
        config.unlink()
        config.symlink_to(self.home / ".local/share/android-workspace/id_ed25519")
        with self.assertRaisesRegex(ValueError, "non-regular user state"):
            linux_migrate.backup(self.home, self.home / "state-backup")

    def test_symlinked_state_directory_is_rejected(self):
        config = self.home / ".config/android-workspace"
        config.rename(self.home / ".config/android-workspace-real")
        config.symlink_to(self.home / ".config/android-workspace-real", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "user state directory"):
            linux_migrate.backup(self.home, self.home / "state-backup")


if __name__ == "__main__":
    unittest.main()
