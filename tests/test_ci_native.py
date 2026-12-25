"""Focused tests for native Windows verification evidence."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from ci import contracts as c, native


class NativeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.assets = self.root / "assets"
        self.evidence = self.root / "evidence"
        self.assets.mkdir()
        self.evidence.mkdir()
        self.version = "1.0.0"
        self.revision = "a" * 40
        for name in c.names(self.version).values():
            (self.assets / name).write_bytes((name + "\n").encode())
        self.build = {
            "schema": 1,
            "version": self.version,
            "revision": self.revision,
            "repository": c.REPOSITORY,
            "created": (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)).isoformat(),
            "windows_signature": "unsigned",
            "artifacts": c.names(self.version),
            "files": [c.file_info(self.assets / name) for name in c.names(self.version).values()],
        }
        c.save(self.assets / "build.json", self.build)
        self.screens = self.evidence / f"{native.SCREENSHOT_EXPORT_PREFIX}{self.version}-{self.revision}"
        for profile in c.WINDOWS:
            subdir = self.screens / profile
            subdir.mkdir(parents=True)
            width, height = (int(n) for n in profile.split("-")[0].split("x"))
            image = Image.linear_gradient("L").resize((width, height)).convert("RGB")
            for scenario in c.DASHBOARD:
                image.save(subdir / f"{scenario}.png", format="PNG")
        screenshot_report = {}
        for profile in c.WINDOWS:
            files = []
            for scenario in c.DASHBOARD:
                path = self.screens / profile / f"{scenario}.png"
                files.append({
                    "filename": f"{profile}/{scenario}.png",
                    "sha256": c.digest(path),
                    "size_bytes": path.stat().st_size,
                })
            screenshot_report[profile] = {"attempts": 1, "files": files}
        names = c.names(self.version)
        report = {
            "schema_version": 1,
            "status": "passed",
            "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "version": self.version,
            "revision": self.revision,
            "platform": "windows",
            "architecture": "x86_64",
            "build_metadata_sha256": c.digest(self.assets / "build.json"),
            "packages": {
                "windows_installer_filename": names["windows-installer"],
                "windows_portable_filename": names["windows-portable"],
                "windows_installer_sha256": c.digest(self.assets / names["windows-installer"]),
                "windows_portable_sha256": c.digest(self.assets / names["windows-portable"]),
            },
            "checks": {**native.CHECKS, "per_user_install": "passed"},
            "screenshots": screenshot_report,
            "live_device_test": "not_run",
            "network_test": "not_run",
            "failure_code": None,
        }
        c.save(self.evidence / native.REPORT_NAME, report)

    def tearDown(self):
        self.temp.cleanup()

    def test_clean_unsigned_report_returns_verified_screenshot_root(self):
        self.assertEqual(native.validate(self.evidence, self.assets, self.build), self.screens)
        self.assertEqual(self.build["windows_signature"], "unsigned")

    def test_missing_report_is_rejected(self):
        (self.evidence / native.REPORT_NAME).unlink()
        with self.assertRaises((ValueError, FileNotFoundError)):
            native.validate(self.evidence, self.assets, self.build)

    def test_package_tampering_is_rejected(self):
        package = self.assets / c.names(self.version)["windows-portable"]
        package.write_bytes(package.read_bytes() + b"tampered")
        with self.assertRaises(ValueError):
            native.validate(self.evidence, self.assets, self.build)

    def test_screenshot_tampering_is_rejected(self):
        image = self.screens / "1920x1080-125" / "grid.png"
        image.write_bytes(image.read_bytes() + b"tampered")
        with self.assertRaises(ValueError):
            native.validate(self.evidence, self.assets, self.build)

    def test_untrusted_screenshot_path_is_rejected(self):
        report_path = self.evidence / native.REPORT_NAME
        report = c.load(report_path)
        report["screenshots"]["1366x768"]["files"][0]["filename"] = "../../elsewhere.png"
        report_path.unlink()
        c.save(report_path, report)
        with self.assertRaises(ValueError):
            native.validate(self.evidence, self.assets, self.build)

    def test_report_before_candidate_is_rejected(self):
        report_path = self.evidence / native.REPORT_NAME
        report = c.load(report_path)
        report["generated_utc"] = (dt.datetime.fromisoformat(self.build["created"]) - dt.timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        report_path.unlink()
        c.save(report_path, report)
        with self.assertRaises(ValueError):
            native.validate(self.evidence, self.assets, self.build)

    def test_report_more_than_five_minutes_in_future_is_rejected(self):
        report_path = self.evidence / native.REPORT_NAME
        report = c.load(report_path)
        report["generated_utc"] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=6)).isoformat().replace("+00:00", "Z")
        report_path.unlink()
        c.save(report_path, report)
        with self.assertRaises(ValueError):
            native.validate(self.evidence, self.assets, self.build)

    def test_release_report_requires_fresh_per_user_install(self):
        report_path = self.evidence / native.REPORT_NAME
        report = c.load(report_path)
        report["checks"]["per_user_install"] = "not_requested"
        report_path.unlink()
        c.save(report_path, report)
        with self.assertRaises(ValueError):
            native.validate(self.evidence, self.assets, self.build)


if __name__ == "__main__":
    unittest.main()
