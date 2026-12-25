import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ci import acceptance as a, contracts as c


class Acceptance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.start = a.clock().replace(microsecond=0) - dt.timedelta(hours=4)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.folder = self.root / "live"
        self.build = {"created": self.start.isoformat(), "revision": "e" * 40, "version": "1.0.0",
                      "run_id": 54, "artifacts": c.names("1.0.0"),
                      "payload_manifests": {"linux": "1" * 64, "windows": "2" * 64}}
        c.save(self.assets / "build.json", self.build)
        for filename in self.build["artifacts"].values():
            (self.assets / filename).write_bytes(filename.encode())
        for i, (platform, (label, fmt, os_ver)) in enumerate(c.PLATFORMS.items()):
            folder = self.folder / platform
            folder.mkdir(parents=True)
            when = self.start + dt.timedelta(hours=i)
            target = a.platform_id(platform)
            base = {"schema": 1, "status": "passed", "version": "1.0.0",
                    "started_utc": when.isoformat(),
                    "payload": {"revision": self.build["revision"], "files_checked": 1016,
                                "manifest_sha256": self.build["payload_manifests"][target], "target": target}}
            c.save(folder / "desktop.json", dict(base, kind="desktop", lock_monitor=True,
                                                 backend=next(iter(a.BACKENDS[platform]))))
            c.save(folder / "stability.json", dict(base, kind="live-probe", phones=2, seconds=1800,
                   unexpected_drops=0, checks={k: True for k in c.PROBE}, connections=["USB", "USB"],
                   finished_utc=(when + dt.timedelta(minutes=32)).isoformat()))
            with patch.object(c, "utc", return_value=(when + dt.timedelta(minutes=40)).isoformat()):
                a.record(folder, self.assets, self.build, platform, sorted(a.required(platform)),
                         c.digest(self.assets / self.build["artifacts"][fmt]), os_ver)

    def test_only_approved_aggregate_goes_to_site(self):
        summary, digest = a.validate(self.folder, self.assets, self.build)
        self.assertEqual([x["platform"] for x in summary], ["Bazzite Desktop", "Windows", "Linux XFCE"])
        self.assertTrue(all(set(x) == {"platform", "scenario", "passed", "phones"} for x in summary))
        self.assertRegex(digest, c.SHA256)

    def test_device_and_stability_guards(self):
        directory = self.folder / "windows"
        path = directory / "stability.json"
        original = c.load(path)
        for field, value in (("seconds", 1799), ("phones", 1), ("unexpected_drops", 1),
                             ("status", "pending"), ("checks", {"video": True}), ("extra", "private"),
                             ("connections", ["USB", "Wi-Fi"]), ("payload", None),
                             ("started_utc", "2020-01-01T00:00:00+00:00")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                path.unlink()
                c.save(path, dict(original, **{field: value}))
                a.verify_measurements(directory, self.build, "windows")

    def test_wrong_backend_or_inactive_lock_monitor(self):
        directory = self.folder / "bazzite"
        path = directory / "desktop.json"
        ui = c.load(path)
        for field, value in (("backend", "offscreen"), ("lock_monitor", False)):
            path.unlink()
            c.save(path, dict(ui, **{field: value}))
            with self.assertRaisesRegex(ValueError, "backend"):
                a.verify_measurements(directory, self.build, "bazzite")

    def test_no_missing_transition_attestation(self):
        path = self.folder / "xfce/attended.json"
        proof = c.load(path)
        path.unlink()
        proof["passed"].remove("paired_wifi")
        c.save(path, proof)
        with self.assertRaisesRegex(ValueError, "attended"):
            a.validate(self.folder, self.assets, self.build)

    def test_wrong_package_and_incomplete_attestation(self):
        directory = self.folder / "bazzite"
        _, fmt, os_version = c.PLATFORMS["bazzite"]
        for checks, sha in ((a.required("bazzite"), "f" * 64),
                            (["upgrade"], c.digest(self.assets / self.build["artifacts"][fmt]))):
            with self.assertRaises(ValueError):
                a.record(directory, self.assets, self.build, "bazzite", checks, sha, os_version)

    def test_cannot_skip_pilot(self):
        path = self.folder / "bazzite/attended.json"
        proof = c.load(path)
        path.unlink()
        c.save(path, dict(proof, verified_utc=(self.start + dt.timedelta(hours=3)).isoformat()))
        with self.assertRaisesRegex(ValueError, "order"):
            a.validate(self.folder, self.assets, self.build)
