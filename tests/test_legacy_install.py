"""Fresh Debian paths and SSH key setup stay local and config-independent."""

import base64
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import phones
import ssh_config
import transport
import launch
from phones import Phone


PUBLIC = base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + b"d" * 32).decode("ascii")
PUBLIC_LINE = "ssh-ed25519 " + PUBLIC + " android-workspace\n"


class InstallPaths(unittest.TestCase):
    def test_debian_layout_uses_package_root_for_binaries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            module = root / "legacy" / "src" / "android_workspace"
            module.mkdir(parents=True)
            (root / "usbssh-amd64").touch()
            self.assertEqual(phones.helper_root(module), root.resolve())
            self.assertEqual(phones.helper_root(module / "not-an-install"), (module / "not-an-install").resolve())

    def test_flat_manual_install_keeps_helpers_beside_modules(self):
        with tempfile.TemporaryDirectory() as temp:
            module = Path(temp) / "android-workspace"
            module.mkdir()
            self.assertEqual(phones.helper_root(module), module.resolve())

    def test_status_uses_packaged_command_path(self):
        results = [CompletedProcess([], 0), CompletedProcess([], 0)]
        with (
            patch.dict(os.environ, {"DISPLAY": ":7"}),
            patch("sys.argv", ["android-workspace", "--status"]),
            patch.object(launch.subprocess, "run", side_effect=results) as run,
        ):
            self.assertEqual(launch.main(), 0)
        self.assertEqual(run.call_args_list[1].args[0], ["/usr/bin/android-ssh", "--list"])

    def test_ssh_args_ignore_user_config_and_keep_ephemeral_host_pinning(self):
        phone = Phone("synthetic", "device", "17", "1-2", "Synthetic Phone")
        with patch.object(transport, "CLIENT", Path("/tmp/fixture/id_ed25519")), patch.object(
            transport, "ensure_client_key"
        ) as ensure:
            args = transport.ssh_args(phone, ["uname", "-a"])
        ensure.assert_called_once_with(Path("/tmp/fixture/id_ed25519"))
        self.assertEqual(args[1:3], ["-F", "/dev/null"])
        options = [args[i + 1] for i, value in enumerate(args[:-1]) if value == "-o"]
        self.assertIn("User=shell", options)
        self.assertIn("StrictHostKeyChecking=yes", options)
        self.assertIn("HostKeyAlias=android-usb", options)
        self.assertIn("UserKnownHostsFile=/dev/null", options)
        self.assertIn("GlobalKnownHostsFile=/dev/null", options)
        self.assertIn("IdentitiesOnly=yes", options)
        self.assertTrue(any("KnownHostsCommand=" in value and "known %I" in value for value in options))
        self.assertTrue(any("ProxyCommand=" in value and "proxy 17 " in value for value in options))
        self.assertEqual(args[-3:], ["android", "uname", "-a"])

    @unittest.skipUnless(Path("/usr/bin/ssh").is_file(), "OpenSSH client is unavailable")
    def test_openssh_accepts_the_explicit_options_without_connecting(self):
        phone = Phone("synthetic", "device", "17", "1-2", "Synthetic Phone")
        with patch.object(transport, "CLIENT", Path("/tmp/fixture/id_ed25519")), patch.object(
            transport, "ensure_client_key"
        ):
            args = transport.ssh_args(phone)
        result = subprocess.run(
            [args[0], "-G", *args[1:]],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("user shell", result.stdout)
        self.assertIn("hostkeyalias android-usb", result.stdout)
        self.assertIn("stricthostkeychecking true", result.stdout)


class LocalClientKey(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.key = Path(self.temp.name) / "android-workspace" / "id_ed25519"

    def keygen(self, argv, **kwargs):
        if "-t" in argv:
            path = Path(argv[-1])
            path.write_text("synthetic private key\n", encoding="ascii")
            path.with_suffix(".pub").write_text(PUBLIC_LINE, encoding="ascii")
        return CompletedProcess(argv, 0, stdout=PUBLIC_LINE, stderr="")

    def test_generates_once_and_reuses_matching_key(self):
        with patch.object(ssh_config.subprocess, "run", side_effect=self.keygen) as run:
            ssh_config.ensure_client_key(self.key)
            ssh_config.ensure_client_key(self.key)
        self.assertEqual(run.call_count, 3)  # generate, derive, derive
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.key.with_suffix(".pub").read_text("ascii"), PUBLIC_LINE)
        self.assertEqual(self.key.parent.stat().st_mode & 0o077, 0)

    def test_existing_pair_is_not_regenerated(self):
        self.key.parent.mkdir(parents=True, mode=0o700)
        self.key.write_text("synthetic private key\n", encoding="ascii")
        self.key.with_suffix(".pub").write_text(PUBLIC_LINE, encoding="ascii")
        with patch.object(ssh_config.subprocess, "run", side_effect=self.keygen) as run:
            ssh_config.ensure_client_key(self.key)
        self.assertEqual(run.call_count, 1)
        self.assertFalse(any("-t" in call.args[0] for call in run.call_args_list))

    def test_public_only_identity_is_not_overwritten(self):
        self.key.parent.mkdir(parents=True, mode=0o700)
        public = self.key.with_suffix(".pub")
        public.write_text(PUBLIC_LINE, encoding="ascii")
        with patch.object(ssh_config.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "without its private key"):
                ssh_config.ensure_client_key(self.key)
        run.assert_not_called()
        self.assertEqual(public.read_text("ascii"), PUBLIC_LINE)

    def test_mismatched_public_identity_is_rejected(self):
        self.key.parent.mkdir(parents=True, mode=0o700)
        self.key.write_text("synthetic private key\n", encoding="ascii")
        self.key.with_suffix(".pub").write_text("ssh-ed25519 mismatch comment\n", encoding="ascii")
        with patch.object(ssh_config.subprocess, "run", side_effect=self.keygen):
            with self.assertRaisesRegex(ValueError, "do not match"):
                ssh_config.ensure_client_key(self.key)

    def test_key_symlink_is_rejected(self):
        self.key.parent.mkdir(parents=True, mode=0o700)
        target = self.key.parent / "target"
        target.write_text("synthetic key\n", encoding="ascii")
        self.key.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "regular user-owned"):
            ssh_config.ensure_client_key(self.key)


if __name__ == "__main__":
    unittest.main()
