"""Tests for the source-only runtime staging primitives."""

import importlib.util
import tempfile
from pathlib import Path
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("runtime_stage", ROOT / "packaging/runtime/stage.py")
stage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stage)


class RuntimePackagingTests(unittest.TestCase):
    def test_lock_has_complete_pinned_binary_wheels_for_both_targets(self):
        for target in ("linux", "windows"):
            records = stage.wheel_lock(target)
            stage.validate_wheel_lock(target, records)
            self.assertEqual(len(records), 11)
            self.assertNotIn("av", {record["name"] for record in records})
            self.assertTrue(all(record["filename"].endswith(".whl") for record in records))

    def test_lock_rejects_missing_or_unverified_artifact(self):
        records = stage.wheel_lock("linux")
        with self.assertRaises(ValueError):
            stage.validate_wheel_lock("linux", records[:-1])
        records[0] = dict(records[0], url="http://example.invalid/a.whl")
        with self.assertRaises(ValueError):
            stage.validate_wheel_lock("linux", records)

    def test_wheel_extraction_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            wheel = tmp / "bad.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("../outside.py", "pass")
            with self.assertRaises(ValueError):
                stage.extract_wheel(wheel, tmp / "site")

    def test_reject_incomplete_snapshot_even_before_packaging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, staged = root / "source", root / "app"
            source.mkdir()
            staged.mkdir()
            for directory in (source, staged):
                (directory / "terminal.py").write_text("if True:\n    ")
            with self.assertRaisesRegex(ValueError, "Invalid Python source"):
                stage.verify_sources(source, staged)
            (source / "terminal.py").write_text("if True:\n    pass\n")
            with self.assertRaisesRegex(ValueError, "differs"):
                stage.verify_sources(source, staged)
            (staged / "terminal.py").unlink()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                stage.verify_sources(source, staged)
            (staged / "terminal.py").write_text("if True:\n    pass\n")
            stage.verify_sources(source, staged)

    def test_linux_launcher_uses_relative_runtime_and_passes_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = Path(tmp)
            stage.write_linux_launcher(payload)
            launcher = (payload / "bin/android-workspace").read_text()
            self.assertIn("$HERE/python/bin/python3.12", launcher)
            self.assertIn("-B -m desktop", launcher)
            self.assertIn('"$@"', launcher)
            self.assertTrue((payload / "bin/android-workspace").stat().st_mode & 0o111)

    def test_windows_launcher_waits_and_returns_child_status(self):
        source = stage.win_launcher_source()
        self.assertIn("WaitForSingleObject", source)
        self.assertIn("GetExitCodeProcess", source)
        self.assertIn("GetCommandLineW", source)
        self.assertIn("-B -m desktop", source)

    def test_decoder_staging_keeps_shared_library_and_license(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            decoder = root / "build"
            decoder.mkdir()
            (decoder / "libawdecode.so.1").write_bytes(b"ELF")
            (decoder / "LICENSE").write_text("LGPL-2.1")
            payload = root / "payload"
            payload.mkdir()
            stage.copy_decoder(payload, decoder, "linux")
            self.assertEqual((payload / "decoder/libawdecode.so.1").read_bytes(), b"ELF")
            self.assertEqual((payload / "decoder/LICENSE").read_text(), "LGPL-2.1")

    def test_decoder_staging_rejects_newer_host_glibc(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            decoder = root / "decoder-build"
            decoder.mkdir()
            (decoder / "awdecode.so").write_bytes(b"\x7fELF\x00GLIBC_2.39\x00GLIBC_2.43\x00")
            (decoder / "LICENSE").write_text("LGPL")
            (root / "payload").mkdir()
            with self.assertRaisesRegex(ValueError, "glibc 2.39"):
                stage.copy_decoder(root / "payload", decoder, "linux")

    def test_decoder_staging_rejects_build_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            decoder = root / "build"
            decoder.mkdir()
            (decoder / "libawdecode.so").write_bytes(b"ELF")
            (decoder / "LICENSE").write_text("LGPL-2.1")
            (decoder / "decoder.c").write_text("source")
            payload = root / "payload"
            payload.mkdir()
            with self.assertRaises(ValueError):
                stage.copy_decoder(payload, decoder, "linux")

    def test_helper_stage_requires_and_copies_scrcpy_go_and_qt_licenses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helpers = root / "helpers"
            helpers.mkdir()
            for arch in ("arm", "arm64", "386", "amd64", "riscv64"):
                (helpers / f"usbssh-{arch}").write_bytes(b"helper")
            server = root / "scrcpy-server"
            server.write_bytes(b"server")
            licenses = helpers / "licenses"
            (licenses / "scrcpy").mkdir(parents=True)
            (licenses / "scrcpy/COPYING").write_text("Apache License\nVersion 2.0")
            (licenses / "qt").mkdir()
            (licenses / "qt/GPL-3.0.txt").write_text("GNU GENERAL PUBLIC LICENSE\nVersion 3")
            (licenses / "usbssh").mkdir()
            for module in ("creack-pty", "gliderlabs-ssh", "golang-x-crypto", "go-shlex", "golang-x-sys"):
                (licenses / "usbssh" / f"{module}.LICENSE").write_text("BSD License")
            payload = root / "payload"
            payload.mkdir()
            stage.copy_helpers(payload, helpers, server)
            self.assertEqual(
                (payload / "licenses/helpers/scrcpy/COPYING").read_text(),
                "Apache License\nVersion 2.0",
            )
            self.assertTrue((payload / "licenses/helpers/qt/GPL-3.0.txt").is_file())
            self.assertTrue((payload / "licenses/helpers/usbssh/creack-pty.LICENSE").is_file())

    def test_trim_qt_requires_qtdbus_and_keeps_linux_and_windows_runtime(self):
        for target in ("linux", "windows"):
            with tempfile.TemporaryDirectory() as tmp:
                site = Path(tmp)
                if target == "windows":
                    site = site / "python/Lib/site-packages"
                    site.mkdir(parents=True)
                    for name in ("python.exe", "python312.dll", "python312.zip", "vcruntime140.dll"):
                        (site.parents[1] / name).touch()
                qt = site / "PySide6/Qt"
                platforms = qt / "plugins/platforms"
                platforms.mkdir(parents=True)
                expected = ("qwindows", "qoffscreen") if target == "windows" else ("qxcb", "qwayland", "qoffscreen")
                for name in expected:
                    suffix = ".dll" if target == "windows" else ".so"
                    (platforms / f"{name}{suffix}").touch()
                ext = ".pyd" if target == "windows" else ".abi3.so"
                for module in ("QtCore", "QtGui", "QtWidgets", "QtDBus"):
                    (site / "PySide6" / f"{module}{ext}").touch()
                library_root = qt / ("bin" if target == "windows" else "lib")
                library_root.mkdir(parents=True)
                suffix = ".dll" if target == "windows" else ".so.6"
                for library in ("Qt6Core", "Qt6Gui", "Qt6Widgets", "Qt6DBus"):
                    prefix = "" if target == "windows" else "lib"
                    (library_root / f"{prefix}{library}{suffix}").touch()
                if target == "windows":
                    (library_root / "Qt6Network.dll").write_bytes(b"dependency")
                stage.trim_qt(site, target)
                self.assertTrue((site / "PySide6" / f"QtDBus{ext}").exists())

    def test_notice_directory_entries_are_not_written_as_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "python").mkdir()
            (root / "python/LICENSE.txt").write_text("Python Software Foundation License")
            wheel = root / "sample.whl"
            with zipfile.ZipFile(wheel, "w") as zf:
                zf.writestr("sample.dist-info/licenses/", b"")
                zf.writestr("sample.dist-info/licenses/LICENSE.txt", b"sample terms")
                zf.writestr("pyte-0.8.2.dist-info/LICENSE", b"GNU LESSER GENERAL PUBLIC LICENSE\nVersion 3")
                zf.writestr("pyside6_essentials-6.9.3.dist-info/METADATA", b"License: LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only")
            stage.write_notices(root, [wheel], "linux")
            self.assertEqual((root / "licenses/sample/sample.dist-info/licenses/LICENSE.txt").read_bytes(),
                             b"sample terms")
            self.assertIn("Version 3", (root / "licenses/Qt-LGPL-3.0.txt").read_text())

    def test_qt_dbus_missing_library_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            qt = site / "PySide6/Qt"
            platforms = qt / "plugins/platforms"
            platforms.mkdir(parents=True)
            for name in ("qxcb", "qwayland", "qoffscreen"):
                (platforms / f"{name}.so").touch()
            for module in ("QtCore", "QtGui", "QtWidgets", "QtDBus"):
                (site / "PySide6" / f"{module}.abi3.so").touch()
            libs = qt / "lib"
            libs.mkdir()
            for library in ("Qt6Core", "Qt6Gui", "Qt6Widgets"):
                (libs / f"{library}.so.6").touch()
            with self.assertRaisesRegex(ValueError, "Qt6DBus"):
                stage.trim_qt(site, "linux")

    def test_source_stage_keeps_capture_support_without_test_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = Path(tmp)
            stage.stage_source(payload)
            self.assertTrue((payload / "app/desktop/synthetic.py").is_file())
            self.assertTrue((payload / "app/android_workspace/diagnostics.py").is_file())
            self.assertFalse(any(p.name == "__pycache__" or p.suffix == ".pyc" for p in payload.rglob("*")))
            self.assertFalse(any(p.name.startswith("test_") for p in payload.rglob("*")))


if __name__ == "__main__":
    unittest.main()
