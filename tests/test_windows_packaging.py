"""Windows archive and installer-generation tests; no Windows host required."""

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "packaging" / "windows" / "package.py"
SPEC = importlib.util.spec_from_file_location("windows_package", MODULE_PATH)
package = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package)


class WindowsPackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.payload = self.root / "payload"
        self.payload.mkdir()
        (self.payload / "AndroidWorkspace.exe").write_bytes(b"app-binary")
        (self.payload / "runtime.dll").write_bytes(b"runtime")
        lib = self.payload / "runtime"
        lib.mkdir()
        (lib / "helper.dll").write_bytes(b"helper")

    def test_portable_zip_has_root_executable_metadata_and_only_payload(self):
        files = package.payload_files(self.payload)[1]
        data = package.metadata("1.0.0", files)
        target = self.root / "portable.zip"
        package.write_zip(target, files, data)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.namelist(),
                ["AndroidWorkspace.exe", "runtime/helper.dll", "runtime.dll", "android-workspace-package.json"],
            )
            self.assertEqual(archive.read("AndroidWorkspace.exe"), b"app-binary")
            manifest = json.loads(archive.read("android-workspace-package.json"))
        self.assertEqual(manifest["version"], "1.0.0")
        self.assertEqual(manifest["architecture"], "x86_64")
        self.assertEqual(manifest["portable_settings"], "%LOCALAPPDATA%\\AndroidWorkspace\\Portable")
        self.assertNotIn("pairing", json.dumps(manifest).lower())
        entry = next(row for row in manifest["files"] if row["path"] == "AndroidWorkspace.exe")
        self.assertEqual(entry["sha256"], hashlib.sha256(b"app-binary").hexdigest())

    def test_zip_is_reproducible(self):
        files = package.payload_files(self.payload)[1]
        data = package.metadata("1.0.0", files)
        first, second = self.root / "first.zip", self.root / "second.zip"
        package.write_zip(first, files, data)
        package.write_zip(second, files, data)
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_payload_rejects_missing_root_executable(self):
        (self.payload / "AndroidWorkspace.exe").unlink()
        with self.assertRaisesRegex(ValueError, "AndroidWorkspace.exe"):
            package.payload_files(self.payload)

    def test_payload_rejects_local_pairing_material(self):
        private = self.payload / ".android"
        private.mkdir()
        (private / "adbkey").write_bytes(b"not a real key")
        with self.assertRaisesRegex(ValueError, "credential directory"):
            package.payload_files(self.payload)

    def test_payload_rejects_local_identity_map(self):
        (self.payload / "devices.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "credential file"):
            package.payload_files(self.payload)

    def test_payload_rejects_reserved_or_unsafe_windows_names(self):
        for name, message in (("CON.txt", "reserved Windows device"), ("unsafe?.dll", "Windows-unsafe")):
            with self.subTest(name=name):
                path = self.payload / name
                path.write_bytes(b"fixture")
                with self.assertRaisesRegex(ValueError, message):
                    package.payload_files(self.payload)
                path.unlink()

    def test_payload_rejects_symlinks(self):
        link = self.payload / "linked.dll"
        link.symlink_to(self.payload / "runtime.dll")
        with self.assertRaisesRegex(ValueError, "symlinks"):
            package.payload_files(self.payload)

    def test_payload_rejects_case_collisions_when_filesystem_allows_them(self):
        alternate = self.payload / "RUNTIME.DLL"
        alternate.write_bytes(b"duplicate")
        paths = {path.name for path in self.payload.iterdir()}
        if "RUNTIME.DLL" not in paths or "runtime.dll" not in paths:
            self.skipTest("filesystem is case-insensitive")
        with self.assertRaisesRegex(ValueError, "case-insensitive"):
            package.payload_files(self.payload)

    def test_version_format_and_bounds(self):
        self.assertEqual(package.version_parts("1.0.0"), (1, 0, 0))
        self.assertEqual(package.version_parts("1.0.0-preview.1"), (1, 0, 0))
        for version in ("1.0", "v1.0.0", "01.0.0", "1.0.65536", "1.0.0-beta"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                package.version_parts(version)

    def test_nsis_manifest_only_deletes_listed_files_and_empty_directories(self):
        files = package.payload_files(self.payload)[1]
        include = self.root / "payload-files.nsh"
        package.write_payload_include(include, files)
        content = include.read_text(encoding="utf-8")
        self.assertIn("!macro PreflightPayload", content)
        self.assertIn('payload_dir_safe_0', content)
        self.assertIn('IfFileExists "$INSTDIR\\runtime\\."', content)
        self.assertIn('!macro RegisterPayload', content)
        self.assertIn('ReadRegDWORD $0 SHCTX', content)
        self.assertIn('WriteRegDWORD SHCTX', content)
        self.assertIn(hashlib.sha256(b"file:runtime/helper.dll").hexdigest(), content)
        self.assertNotIn("NEW_PAYLOAD_MANIFEST", content)
        self.assertIn('File "/oname=AndroidWorkspace.exe"', content)
        self.assertIn('Delete "$INSTDIR\\runtime\\helper.dll"', content)
        self.assertIn('RMDir "$INSTDIR\\runtime"', content)
        self.assertNotIn('RMDir /r', content)
        self.assertNotIn("LOCALAPPDATA", content)

    def test_full_size_payload_keeps_nsis_lines_bounded(self):
        entries = [(self.payload / "runtime.dll", f"runtime/module/{i}.py") for i in range(1400)]
        include = self.root / "payload.nsh"
        package.write_payload_include(include, entries)
        lines = include.read_text().splitlines()
        self.assertLess(max(map(len, lines)), 1024)
        self.assertEqual(sum(line.startswith("WriteRegDWORD SHCTX") for line in lines), 1402)

    def test_payload_paths_with_spaces_are_quoted_for_nsis_and_zip(self):
        spaced = self.root / "payload with spaces"
        shutil.copytree(self.payload, spaced)
        files = package.payload_files(spaced)[1]
        include = self.root / "includes with spaces.nsh"
        package.write_payload_include(include, files)
        content = include.read_text(encoding="utf-8")
        self.assertIn('"' + str(next(path for path, rel in files if rel == "AndroidWorkspace.exe")) + '"', content)
        archive = self.root / "portable with spaces.zip"
        package.write_zip(archive, files, package.metadata("1.0.0", files))
        with zipfile.ZipFile(archive) as zip_file:
            self.assertIn("AndroidWorkspace.exe", zip_file.namelist())
            self.assertIn("runtime/helper.dll", zip_file.namelist())

    def test_installer_has_per_user_default_and_keeps_user_data_outside_uninstall(self):
        content = (ROOT / "packaging" / "windows" / "installer.nsi").read_text(encoding="utf-8")
        self.assertIn("RequestExecutionLevel user", content)
        self.assertGreaterEqual(content.count("SetRegView 64"), 3)
        self.assertIn('StrCpy $INSTDIR "$LOCALAPPDATA\\Programs\\Android Workspace"', content)
        self.assertIn('"Anyone who uses this computer (administrator permission required)"', content)
        self.assertIn('ExecShell "runas" "$EXEPATH"', content)
        self.assertIn('CreateShortcut "$SMPROGRAMS\\Android Workspace\\Android Workspace.lnk"', content)
        self.assertIn('CreateShortcut "$DESKTOP\\Android Workspace.lnk"', content)
        self.assertIn('DeleteRegKey HKLM', content)
        self.assertIn('DeleteRegKey HKCU', content)
        self.assertIn("The selected install directory already exists and is not owned", content)
        self.assertIn("!insertmacro RegisterPayload", content)
        self.assertNotIn("OldOwnedPayload", content)
        self.assertNotIn("InstallDirRegKey", content)
        self.assertIn('IfFileExists "$INSTDIR\\." 0 preflight_install_fresh', content)
        self.assertIn("StartMenuShortcutOwned", content)
        self.assertIn("DesktopShortcutOwned", content)
        self.assertIn('IfFileExists "$SMPROGRAMS\\Android Workspace\\Android Workspace.lnk" start_link_exists', content)
        self.assertNotIn("RMDir /r", content)
        self.assertNotIn('Delete "$LOCALAPPDATA', content)
        self.assertNotIn('RMDir "$LOCALAPPDATA', content)

    def test_build_emits_named_artifacts_and_compiles_nsis(self):
        out = self.root / "dist with spaces"
        args = type("Args", (), {"payload": self.payload, "version": "1.0.0", "output": out})()

        def fake_compile(command, check):
            self.assertTrue(check)
            target = next(item.split("=", 1)[1] for item in command if item.startswith("-DOUTPUT_FILE="))
            Path(target).write_bytes(b"mock-installer")

        with patch.object(package.shutil, "which", return_value="/mock/makensis"), patch.object(
            package.subprocess, "run", side_effect=fake_compile
        ) as run:
            setup, portable = package.build(args)
        self.assertEqual(setup.name, "android-workspace-1.0.0-windows-x86_64-setup.exe")
        self.assertEqual(portable.name, "android-workspace-1.0.0-windows-x86_64.zip")
        self.assertTrue(setup.is_file())
        self.assertTrue(portable.is_file())
        self.assertEqual(run.call_count, 1)

    def test_missing_compiler_does_not_leave_partial_outputs(self):
        out = self.root / "dist"
        args = type("Args", (), {"payload": self.payload, "version": "1.0.0", "output": out})()
        with patch.object(package.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "makensis"):
                package.build(args)
        self.assertEqual(list(out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
