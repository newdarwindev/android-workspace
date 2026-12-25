from __future__ import annotations

import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from unittest.mock import patch

from scripts import site_release


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png() -> bytes:
    header = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(b"\x00\x21\x57\x36\xff")) + _chunk(b"IEND", b"")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgSign=false",
         "-c", "tag.gpgSign=false", *args],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


def _site_history(repo: Path) -> str:
    """Use a real, disposable Git history independent of the checkout's tags."""
    source = Path(__file__).resolve().parents[1]
    shutil.copytree(source / "site", repo / "site")
    shutil.copytree(source / "docs" / "releases", repo / "docs" / "releases")
    _git(repo, "init", "-q", "--object-format=sha1")
    _git(repo, "commit", "--allow-empty", "-m", "feat: Add terminal controls")
    _git(repo, "tag", "v1.0.0-preview.1")
    _git(repo, "commit", "--allow-empty", "-m", "Support Shift-click to show multiple phone terminal panes")
    _git(repo, "commit", "--allow-empty", "-m", "feat(pages): assemble versioned download pages")
    return _git(repo, "rev-parse", "HEAD")


def make_release(root: Path, version: str = "1.0.0", revision: str = "a" * 40) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "screenshots").mkdir(exist_ok=True)
    (root / "screenshots" / "workspace.png").write_bytes(_png())
    screenshots = [{
        "path": "screenshots/workspace.png",
        "platform": "Bazzite Desktop",
        "scenario": "Four synthetic screens",
        "caption": "A balanced multi-screen layout",
        "alt": "Four fictional screen tiles with colored abstract previews and terminal panes.",
    }]
    for index in range(1, site_release.EXPECTED_SCREENSHOTS):
        filename = f"capture-{index:02d}.png"
        (root / "screenshots" / filename).write_bytes(_png())
        screenshots.append({
            "path": f"screenshots/{filename}", "platform": "Cross-platform",
            "scenario": "Synthetic layout", "caption": f"Synthetic layout {index}",
            "alt": "Fictional interface panels arranged beside terminal controls.",
        })
    suffixes = site_release.ASSET_SUFFIXES
    manifest = {
        "schema": 1,
        "version": version,
        "revision": revision,
        "date": "2026-12-25",
        "files": [
            {"name": f"android-workspace-{version}-{suffix}", "sha256": f"{i + 1:064x}", "size": 123456 + i}
            for i, suffix in enumerate(suffixes)
        ],
        "screenshots": screenshots,
        "live_tests": [] if "-preview." in version else [
            {"platform": "Linux XFCE", "scenario": "Launch and reconnect", "phones": 2, "passed": True},
            {"platform": "Bazzite Desktop", "scenario": "Touch and terminal panes", "phones": 2, "passed": True},
            {"platform": "Windows", "scenario": "Scale and reconnect", "phones": 2, "passed": True},
        ],
    }
    (root / "release.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


class SiteReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.repo = Path(temporary.name) / "repository"
        cls.revision = _site_history(cls.repo)

    def test_validate_exact_release_contract_keeps_safe_live_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            release_dir = make_release(Path(temp) / "public")
            release = site_release.validate_release(release_dir)
            self.assertEqual(release["version"], "1.0.0")
            self.assertEqual(len(release["files"]), 5)
            self.assertEqual(len(release["screenshots"]), site_release.EXPECTED_SCREENSHOTS)
            self.assertEqual(len(release["live_tests"]), 3)
            self.assertEqual({item["phones"] for item in release["live_tests"]}, {2})
            self.assertEqual({item["scenario"] for item in release["live_tests"]}, {site_release.LIVE_SCENARIO_LABEL})
            self.assertNotIn("Launch and reconnect", json.dumps(release))

    def test_rejects_missing_assets_and_unsupported_filename(self):
        with tempfile.TemporaryDirectory() as temp:
            release_dir = make_release(Path(temp) / "public")
            manifest_path = release_dir / "release.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["files"].pop()
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(site_release.ReleaseError, "exactly the five"):
                site_release.validate_release(release_dir)
            manifest["files"].append({"name": "android-workspace-1.0.0-anything.zip", "sha256": "0" * 64, "size": 1})
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(site_release.ReleaseError, "unsupported"):
                site_release.validate_release(release_dir)

    def test_rejects_unsafe_paths_urls_and_non_png_screenshots(self):
        with tempfile.TemporaryDirectory() as temp:
            release_dir = make_release(Path(temp) / "public")
            manifest_path = release_dir / "release.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["screenshots"][0]["path"] = "screenshots/../workspace.png"
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(site_release.ReleaseError, "unsafe path"):
                site_release.validate_release(release_dir)
            manifest["screenshots"][0]["path"] = "screenshots/workspace.png"
            manifest["screenshots"][0]["caption"] = "Look at https://example.invalid"
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(site_release.ReleaseError, "URL"):
                site_release.validate_release(release_dir)
            manifest["screenshots"][0]["caption"] = "A balanced multi-screen layout"
            (release_dir / "screenshots" / "workspace.png").write_bytes(b"not a png")
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(site_release.ReleaseError, "screenshot size"):
                site_release.validate_release(release_dir)

    def test_rejects_symlinked_screenshot_and_output_directories(self):
        repo = self.repo
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release_dir = make_release(root / "public", revision=self.revision)
            (release_dir / "screenshots" / "linked.png").symlink_to(release_dir / "screenshots" / "workspace.png")
            manifest_path = release_dir / "release.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["screenshots"][0]["path"] = "screenshots/linked.png"
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(site_release.ReleaseError, "symlinks"):
                site_release.validate_release(release_dir)

            manifest["screenshots"][0]["path"] = "screenshots/workspace.png"
            manifest_path.write_text(json.dumps(manifest))
            output = root / "site"
            output.mkdir()
            (output / "assets").symlink_to(root, target_is_directory=True)
            with self.assertRaisesRegex(site_release.ReleaseError, "symlinks"):
                site_release.build_site(release_dir, output, repo=repo, preview=True)

    def test_rejects_failed_or_incomplete_live_platform_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            release_dir = make_release(Path(temp) / "public")
            manifest_path = release_dir / "release.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["live_tests"][0]["passed"] = False
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(site_release.ReleaseError, "must pass"):
                site_release.validate_release(release_dir)

    def test_preview_requires_exact_preview_version_and_no_live_test_records(self):
        with tempfile.TemporaryDirectory() as temp:
            release_dir = make_release(Path(temp) / "public", "1.0.0-preview.1")
            release = site_release.validate_release(release_dir)
            self.assertTrue(release["is_preview"])
            self.assertEqual(release["live_tests"], [])
            self.assertTrue(all("1.0.0-preview.1" in item["name"] for item in release["files"]))
            manifest_path = release_dir / "release.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["live_tests"] = [{"platform": "Windows", "passed": True}]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(site_release.ReleaseError, "preview releases must have an empty"):
                site_release.validate_release(release_dir)
            manifest["version"] = "1.0.0-beta.1"
            manifest["files"] = [dict(item, name=item["name"].replace("1.0.0-preview.1", "1.0.0-beta.1")) for item in manifest["files"]]
            manifest["live_tests"] = []
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(site_release.ReleaseError, "N.N.N or N.N.N-preview.N"):
                site_release.validate_release(release_dir)

    def test_public_preview_pages_are_explicit_and_prior_preview_survives_stable_release(self):
        repo = self.repo
        changes = [{"category": "Features", "description": "Add terminal controls", "source": "Direct commit"}]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            preview_dir = make_release(root / "preview-public", "1.0.0-preview.1")
            notes = root / "preview-notes.md"
            notes.write_text("## Highlights\n- Public preview installation guidance.\n", encoding="utf-8")
            preview_site = root / "preview-site"
            with patch.object(site_release, "_git_changes", return_value=changes):
                site_release.build_site(preview_dir, preview_site, notes_file=notes, repo=repo, preview=True)

            page = (preview_site / "releases" / "1.0.0-preview.1" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Public preview", page)
            self.assertIn("Stable 1.0.0 is on hold", page)
            self.assertIn("Live device checks remain outstanding", page)
            self.assertIn("Outstanding live checks", page)
            self.assertIn("Linux XFCE", page)
            self.assertIn("Bazzite Desktop", page)
            self.assertIn("Windows", page)
            self.assertIn("Unsigned Windows installer", page)
            self.assertIn("releases/download/v1.0.0-preview.1/android-workspace-1.0.0-preview.1-linux-x86_64.deb", page)
            self.assertIn("Read install and migration notes", page)
            self.assertNotIn("Passing workspace checks were recorded", page)
            self.assertNotIn("Live device and workspace checks", page)
            home = (preview_site / "index.html").read_text(encoding="utf-8")
            self.assertIn("PUBLIC PREVIEW", home)
            self.assertIn("Stable 1.0.0 is on hold", home)
            self.assertIn("The Windows installer is unsigned", home)
            self.assertIn('href="releases/1.0.0-preview.1/notes.md"', home)
            archive = (preview_site / "archive" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Public preview", archive)
            feed = (preview_site / "atom.xml").read_text(encoding="utf-8")
            self.assertIn("live device checks are outstanding", feed)
            preview_notes = (preview_site / "releases" / "1.0.0-preview.1" / "notes.md").read_text(encoding="utf-8")
            self.assertIn("Live checks outstanding", preview_notes)
            self.assertIn("The Windows installer is unsigned", preview_notes)
            index = json.loads((preview_site / "releases.json").read_text(encoding="utf-8"))
            self.assertTrue(index["releases"][0]["is_preview"])

            stable_dir = make_release(root / "stable-public", "1.0.0")
            stable_site = root / "stable-site"
            stable_notes = root / "stable-notes.md"
            stable_notes.write_text("## Migration\n- Keep a backup of per-user workspace settings.\n", encoding="utf-8")
            with patch.object(site_release, "_git_changes", return_value=changes):
                site_release.build_site(stable_dir, stable_site, previous_site=preview_site,
                                        notes_file=stable_notes,
                                        repo=repo, preview=True)
            stable_index = json.loads((stable_site / "releases.json").read_text(encoding="utf-8"))
            self.assertEqual([item["version"] for item in stable_index["releases"]],
                             ["1.0.0", "1.0.0-preview.1"])
            prior = stable_site / "releases" / "1.0.0-preview.1"
            site_release._add_debian_notice(prior)
            prior_html = (prior / "index.html").read_text(encoding="utf-8")
            self.assertEqual(prior_html.count('id="debian-install-notice"'), 1)
            self.assertIn("Skip the Debian package", prior_html)
            self.assertEqual((prior / "notes.md").read_text().count("> [!WARNING]"), 1)
            self.assertNotIn("Skip the Debian package", page)
            self.assertNotIn("Skip the Debian package", (stable_site / "index.html").read_text())
            self.assertIn("Debian installation notice", (stable_site / "archive/index.html").read_text())
            self.assertIn("1.0.0-preview.1", (stable_site / "archive" / "index.html").read_text(encoding="utf-8"))

    def test_restricted_curated_notes_reject_html_and_links(self):
        with tempfile.TemporaryDirectory() as temp:
            notes = Path(temp) / "notes.md"
            notes.write_text("## Features\n- <script>alert(1)</script>\n", encoding="utf-8")
            with self.assertRaisesRegex(site_release.ReleaseError, "markup"):
                site_release._parse_notes(notes)
            notes.write_text("## Features\n- Read more at https://example.invalid\n", encoding="utf-8")
            with self.assertRaisesRegex(site_release.ReleaseError, "URL"):
                site_release._parse_notes(notes)

    def test_builds_release_page_gallery_archive_and_atom(self):
        repo = self.repo
        with tempfile.TemporaryDirectory() as temp:
            release_dir = make_release(Path(temp) / "public", revision=self.revision)
            manifest_path = release_dir / "release.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["screenshots"][1]["changed"] = True
            manifest["screenshots"][2]["changed"] = False
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            output = Path(temp) / "site"
            notes = repo / "docs" / "releases" / "1.0.0.md"
            summary = site_release.build_site(release_dir, output, notes_file=notes, repo=repo, preview=True)
            page = (output / "releases" / "1.0.0" / "index.html").read_text(encoding="utf-8")
            self.assertEqual(summary["files"], 5)
            self.assertEqual(summary["screenshots"], site_release.EXPECTED_SCREENSHOTS)
            self.assertIn("keep a backup of your per-user Android Workspace settings", page)
            self.assertIn("Source revision", page)
            self.assertIn(json.loads((release_dir / "release.json").read_text())["revision"], page)
            self.assertIn("Live device and workspace checks", page)
            self.assertIn("2 phones", page)
            self.assertIn("Changes from the reviewed Git history", page)
            self.assertIn("Support Shift-click to show multiple phone terminal panes", page)
            self.assertIn("Assemble versioned download pages", page)
            self.assertNotIn("Add terminal controls", page)
            self.assertNotIn("Run all tests", page)
            self.assertNotIn("ExampleName", page)
            self.assertIn('src="gallery/workspace.png"', page)
            self.assertIn("Comparison unavailable", page)
            self.assertIn("Changed in this release", page)
            self.assertIn("Show 1 unchanged views", page)
            self.assertEqual(page.count("<figure class=\"gallery-figure"), site_release.EXPECTED_SCREENSHOTS)
            self.assertEqual(page.count('href="gallery/'), site_release.EXPECTED_SCREENSHOTS)
            self.assertIn('loading="lazy"', page)
            self.assertIn("Screen tiles share one workspace view", page)
            self.assertIn("Read install and migration notes", page)
            self.assertNotIn("Launch and reconnect", page)
            self.assertIn("android-workspace/releases/download/v1.0.0/android-workspace-1.0.0-linux-x86_64.deb", page)
            self.assertTrue((output / "latest" / "index.html").is_file())
            latest = (output / "latest" / "index.html").read_text(encoding="utf-8")
            self.assertIn("../releases/1.0.0/", latest)
            self.assertNotIn('"phones"', (output / "releases.json").read_text(encoding="utf-8"))
            self.assertTrue((output / "releases" / "1.0.0" / "gallery" / "workspace.png").is_file())
            homepage = (output / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("LATEST_RELEASE_META", homepage)
            self.assertIn('href="latest/"', homepage)
            self.assertIn("android-workspace/releases/download/v1.0.0/", homepage)
            self.assertIn("View the full gallery and release notes", homepage)
            self.assertNotIn("<script", homepage)
            self.assertEqual(homepage.count('class="download-platform">Windows</span>'), 2)
            self.assertEqual(homepage.count('class="gallery-teaser"'), 3)
            self.assertEqual(homepage.count('class="gallery-teasers"'), 1)
            for name in site_release.SUPPLEMENTAL_ASSETS:
                self.assertIn(f"releases/download/v1.0.0/{name}", page)
            self.assertIn("Copyright © 2026 Android Workspace contributors", page)
            markdown = (output / "releases" / "1.0.0" / "notes.md").read_text(encoding="utf-8")
            self.assertIn("Supported platform targets are Kali 2026.3 XFCE", markdown)
            self.assertIn("Support Shift-click to show multiple phone terminal panes", markdown)
            self.assertIn("Copyright © 2026 Android Workspace contributors", markdown)
            self.assertIn("2 phones; Live device and workspace checks", markdown)
            atom = (output / "atom.xml").read_text(encoding="utf-8")
            self.assertIn("<feed", atom)
            self.assertIn("Android Workspace 1.0.0", atom)
            self.assertIn("https://newdarwindev.github.io/android-workspace/releases/1.0.0/", atom)
            self.assertIn("Android Workspace 1.0.0", (output / "archive" / "index.html").read_text(encoding="utf-8"))

    def test_previous_site_keeps_version_pages_and_archive_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repository"
            first_dir = make_release(root / "public-100", "1.0.0", _site_history(repo))
            old_site = root / "old-site"
            site_release.build_site(first_dir, old_site, notes_file=repo / "docs" / "releases" / "1.0.0.md", repo=repo, preview=True)
            _git(repo, "tag", "v1.0.0")
            _git(repo, "commit", "--allow-empty", "-m", "fix: Fix terminal pane selection")
            second_dir = make_release(root / "public-101", "1.0.1", _git(repo, "rev-parse", "HEAD"))
            new_site = root / "new-site"
            site_release.build_site(second_dir, new_site, previous_site=old_site, repo=repo, preview=True)
            self.assertTrue((new_site / "releases" / "1.0.0" / "index.html").is_file())
            self.assertTrue((new_site / "releases" / "1.0.1" / "index.html").is_file())
            current = (new_site / "releases" / "1.0.1" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Fix terminal pane selection", current)
            self.assertNotIn("Assemble versioned download pages", current)
            archive = (new_site / "archive" / "index.html").read_text(encoding="utf-8")
            self.assertIn("1.0.1", archive)
            self.assertIn("1.0.0", archive)

    def test_first_parent_changelog_deduplicates_pr_and_direct_change_and_hides_unsafe_text(self):
        revision = "a" * 40
        commits = [
            ("b" * 40, "feat: Add terminal controls (#42)", ""),
            ("c" * 40, "Merge pull request #42 from private/branch", "Add terminal controls\n\nPrivate branch details"),
            ("d" * 40, "feat: Add terminal controls", ""),
            ("e" * 40, "fix: Repair pane resizing", ""),
            ("f" * 40, "feat: Add ExampleName view", ""),
        ]
        log_text = "".join(f"{commit}\x1f{subject}\x1f{body}\x1e\n" for commit, subject, body in commits)

        def fake_run(args, **kwargs):
            if args[1] == "rev-parse":
                return subprocess.CompletedProcess(args, 0, revision + "\n", "")
            if args[1] == "merge-base":
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[1] == "tag":
                return subprocess.CompletedProcess(args, 0, "v1.0.0\n", "")
            if args[1] == "log":
                return subprocess.CompletedProcess(args, 0, log_text, "")
            raise AssertionError(f"unexpected Git command: {args[1]}")

        with patch.object(site_release.subprocess, "run", side_effect=fake_run):
            changes = site_release._git_changes(Path("."), revision, "1.0.1")
        self.assertEqual(len(changes), 3)
        self.assertEqual(changes[0], {"category": "Features", "description": "Add terminal controls", "source": "Pull request"})
        self.assertEqual(site_release._change_counts(changes), {"Features": 2, "Fixes": 1})
        self.assertNotIn("ExampleName", json.dumps(changes))
        self.assertIn(site_release.FALLBACK_DESCRIPTIONS["Features"], json.dumps(changes))

    def test_reviewed_archive_and_memory_descriptions_still_filter_private_details(self):
        for text in ("Use Debian-compatible archive headers for long runtime paths",
                     "Limit worker memory and stop builds under host pressure"):
            with self.subTest(text=text):
                title = "fix(build): " + text
                self.assertEqual(site_release._safe_change_text(title, "", "Fixes"), text)
                for extra in (" on ExampleName", " for 192.0.2.18", " at /private/file", " (serial 1234)"):
                    self.assertEqual(site_release._safe_change_text(title + extra, "", "Fixes"),
                                     site_release.FALLBACK_DESCRIPTIONS["Fixes"])

    def test_preview_version_sorting_and_changelog_tag_selection(self):
        self.assertLess(site_release._version_key("1.0.0-preview.2"), site_release._version_key("1.0.0-preview.10"))
        self.assertLess(site_release._version_key("1.0.0-preview.10"), site_release._version_key("1.0.0"))
        revision = "a" * 40
        log_text = f'{"b" * 40}\x1ffeat: Add terminal controls\x1f\x1e\n'
        ranges = []

        def fake_run(args, **kwargs):
            if args[1] == "rev-parse":
                return subprocess.CompletedProcess(args, 0, revision + "\n", "")
            if args[1] == "merge-base":
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[1] == "tag":
                return subprocess.CompletedProcess(args, 0, "v1.0.0-preview.1\nv1.0.0\nv1.0.1-preview.1\n", "")
            if args[1] == "log":
                ranges.append(args[-1])
                return subprocess.CompletedProcess(args, 0, log_text, "")
            raise AssertionError(f"unexpected Git command: {args[1]}")

        with patch.object(site_release.subprocess, "run", side_effect=fake_run):
            changes = site_release._git_changes(Path("."), revision, "1.0.0-preview.2")
        self.assertEqual(ranges, [f"v1.0.0-preview.1..{revision}"])
        self.assertEqual(changes[0]["description"], "Add terminal controls")

    def test_publication_requires_matching_digest_but_preview_prints_review_digest(self):
        repo = self.repo
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release_dir = make_release(root / "public", revision=self.revision)
            changes = site_release._git_changes(repo, json.loads((release_dir / "release.json").read_text())["revision"], "1.0.0")
            digest = site_release._changes_digest("1.0.0", changes)
            preview = site_release.build_site(release_dir, root / "preview", repo=repo, preview=True)
            self.assertEqual(preview["changes_sha256"], digest)
            self.assertNotEqual(digest, site_release._changes_digest("1.0.1", changes))
            with self.assertRaisesRegex(site_release.ReleaseError, "requires --approved-changes-sha256"):
                site_release.build_site(release_dir, root / "blocked", repo=repo)
            with self.assertRaisesRegex(site_release.ReleaseError, "does not match"):
                site_release.build_site(release_dir, root / "wrong", repo=repo, approved_changes_sha256="0" * 64)
            approved = site_release.build_site(release_dir, root / "published", repo=repo, approved_changes_sha256=digest)
            self.assertFalse(approved["preview"])
            self.assertEqual(approved["changes_sha256"], digest)


if __name__ == "__main__":
    unittest.main()
