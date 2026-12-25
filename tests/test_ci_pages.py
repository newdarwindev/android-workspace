import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ci import contracts as c, pages, publish


class WebsiteOnly(unittest.TestCase):
    version = "1.0.0-preview.1"
    revision = "c" * 40

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "original"
        self.output = self.root / "refreshed"
        self.detail = Path("releases") / self.version
        for name in publish.BASE_FILES | {"assets/site.js", self.detail / "index.html",
                                          self.detail / "notes.md", self.detail / "gallery/test.png"}:
            path = self.site / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("published content", encoding="utf-8")
        self.index = self.site / "releases.json"
        self.data = {"version": self.version, "is_preview": True, "date": "2026-12-25",
                     "screenshots": [], "files": [{"name": name, "sha256": "a" * 64, "size": 186}
                                                   for name in c.names(self.version).values()]}
        self.index.write_text(json.dumps({"releases": [self.data]}), encoding="utf-8")

    def test_maintenance_keeps_all_versioned_pages_and_release_records(self):
        before = publish.site_digest(self.site)
        subject = pages.rebuild(self.site, self.output, self.version)
        after = publish.site_digest(self.output)
        self.assertNotEqual(before, after)
        self.assertEqual(subject, f"Android Workspace Pages {self.version} {before} {after}")
        self.assertEqual(publish.site_digest(self.site), before)
        self.assertFalse((self.output / "assets/site.js").exists())
        for item in self.site.rglob("*"):
            if item.is_file() and item.relative_to(self.site).as_posix() not in (
                    "index.html", "assets/site.css", "assets/site.js"):
                self.assertEqual(item.read_bytes(), (self.output / item.relative_to(self.site)).read_bytes())
        html = (self.output / "index.html").read_text(encoding="utf-8")
        self.assertIn("The Windows installer is unsigned", html)
        self.assertEqual(html.count('class="download-platform">Windows</span>'), 2)
        with self.assertRaises(ValueError):
            pages.rebuild(self.output, self.root / "repeat", self.version)

    def test_refuse_malformed_downloads_nested_output_and_history_rollback(self):
        with self.assertRaises(ValueError):
            pages.rebuild(self.site, self.output, "1.0.0")
        with self.assertRaises(ValueError):
            pages.rebuild(self.site, self.site / "inside", self.version)
        self.data["files"].pop()
        self.index.write_text(json.dumps({"releases": [self.data]}), encoding="utf-8")
        with self.assertRaises(ValueError):
            pages.rebuild(self.site, self.output, self.version)
        with patch.object(pages, "git", side_effect=[self.revision, "", "v1.0.0\nv" + self.version]), \
                self.assertRaisesRegex(ValueError, "newer release"):
            pages.prepare(self.site, self.output, self.version, self.revision)

    def test_deploy_binds_the_approved_input_and_output_digests(self):
        expected = pages.rebuild(self.site, self.root / "proof", self.version)
        for attempt, subject in enumerate((expected, expected[:-1], "wrong assertion")):
            with patch.object(pages, "git", side_effect=[self.revision, "", "v" + self.version, ""]), \
                    patch.object(publish, "protected_subject", return_value=subject) as authorize:
                dest = self.root / str(attempt)
                if subject == expected:
                    self.assertEqual(pages.prepare(self.site, dest, self.version, self.revision, {}), expected)
                else:
                    with self.assertRaisesRegex(ValueError, "does not approve"):
                        pages.prepare(self.site, dest, self.version, self.revision, {})
                authorize.assert_called_once_with("v-pages-" + self.version + "-" + self.revision[:12],
                                                  self.revision, {})


if __name__ == "__main__":
    unittest.main()
