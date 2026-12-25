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

    def test_notice_directory_entries_are_not_written_as_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheel = root / "sample.whl"
            with zipfile.ZipFile(wheel, "w") as zf:
                zf.writestr("sample.dist-info/licenses/", b"")
                zf.writestr("sample.dist-info/licenses/LICENSE.txt", b"sample terms")
            stage.write_notices(root, [wheel], "linux")
            self.assertEqual((root / "licenses/sample/sample.dist-info/licenses/LICENSE.txt").read_bytes(),
                             b"sample terms")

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
