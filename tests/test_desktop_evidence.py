"""Private UI and live verification reports bind to the runtime the OS loaded."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from desktop import __version__, live, payload


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        test = tempfile.TemporaryDirectory()
        self.addCleanup(test.cleanup)
        self.folder = Path(test.name)
        self.file = self.folder / "example"
        self.file.write_bytes(b"example")
        self.manifest = self.folder / "components.json"
        self.data = {"schema_version": 1, "version": __version__, "architecture": "x86_64",
                     "target": "windows" if os.name == "nt" else "linux", "revision": "a" * 40,
                     "files": [{"path": "example", "size": 7, "sha256": payload.digest(self.file)}]}
        self.save()

    def save(self):
        self.manifest.write_text(json.dumps(self.data))

    def test_complete_installed_inventory(self):
        result = payload.installed(self.folder)
        self.assertEqual(result["manifest_sha256"], payload.digest(self.manifest))
        self.assertEqual(result["files_checked"], 1)
        self.assertEqual(result["revision"], "a" * 40)
        self.assertNotIn("example", json.dumps(result))

    def test_tampering_rejected(self):
        self.file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "component"):
            payload.installed(self.folder)

    def test_invalid_inventory(self):
        for name in ("../example", "/example", "C:/example", "a//example", "./example"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.data["files"][0]["path"] = name
                self.save()
                payload.installed(self.folder)

    def test_symbolic_link(self):
        self.file.unlink()
        self.file.symlink_to(self.manifest)
        with self.assertRaises(ValueError):
            payload.installed(self.folder)

    def test_pending_does_not_record_identity(self):
        path = self.folder / "report.json"
        dev = Mock(id="example-private", wifi=False)
        with patch.object(live, "ensure_server"), patch.object(live, "LocalDevices") as source, \
                patch.object(live, "installed", return_value=payload.installed(self.folder)), \
                patch.object(live.time, "sleep"), patch("builtins.print"):
            source.return_value.discover.return_value = ([dev], 0)
            self.assertEqual(live.verify(path, 1), 2)
            with self.assertRaises(ValueError):
                live.verify(path, 1)
        data = json.loads(path.read_text())
        self.assertEqual(data["phones"], 1)
        self.assertEqual(data["status"], "pending")
        self.assertNotIn("example-private", path.read_text())
