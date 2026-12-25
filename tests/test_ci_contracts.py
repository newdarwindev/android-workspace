"""No private data or network calls are needed to exercise release guards."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ci import candidate, contracts as c
from ci.runner import relay, seed


def fixture(folder, event="workflow_dispatch"):
    packages = c.names("1.0.0")
    for filename in set(packages.values()) | {"components.json", "decoder-source.tar.gz"}:
        (folder / filename).write_bytes(filename.encode("utf-8"))
    build = {"schema": 1, "repository": c.REPOSITORY, "version": "1.0.0", "revision": "a" * 40,
             "created": c.utc(), "artifacts": packages, "event": event, "run_id": 12, "actor_id": c.OWNER,
             "files": [c.file_info(folder / p) for p in packages.values()],
             "additional": {k: c.digest(folder / k) for k in c.SUPPLEMENTAL if k != "build.json"}}
    c.save(folder / "build.json", build)
    (folder / "SHA256SUMS").write_text(c.checksum_text(folder, [*packages.values(), *c.SUPPLEMENTAL]), "ascii")
    return build


class Contracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_debian_unpack_needs_a_new_root(self):
        with self.assertRaisesRegex(ValueError, "private Debian install root"):
            candidate.unpack_debian(self.folder / "package.deb", self.folder, "1.0.0")

    @unittest.skipUnless(all(shutil.which(p) for p in ("dpkg", "dpkg-deb", "dpkg-query")),
                         "Requires Debian packaging tools")
    def test_debian_installation_uses_an_empty_local_database_and_rejects_scripts(self):
        source = self.folder / "payload"
        meta = source / "DEBIAN"
        meta.mkdir(parents=True)
        meta.chmod(0o755)
        (meta / "control").write_text(
            "Package: android-workspace\nVersion: 1.0.0~preview.2\nArchitecture: all\n"
            "Maintainer: Workspace Fixture <test@example.invalid>\nDescription: Installation fixture\n",
            encoding="utf-8",
        )
        entry = source / "usr/bin/android-workspace"
        entry.parent.mkdir(parents=True)
        entry.write_text("#!/bin/sh\nexit 0\n")
        entry.chmod(0o755)
        package = self.folder / "package.deb"
        for scripted in (False, True):
            if scripted:
                script = meta / "preinst"
                script.write_text("#!/bin/sh\nexit 1\n")
                script.chmod(0o755)
            subprocess.run(["dpkg-deb", "--build", "--root-owner-group", source, package],
                           check=True, stdout=subprocess.DEVNULL)
            if scripted:
                with self.assertRaisesRegex(ValueError, "control files"):
                    candidate.unpack_debian(package, self.folder / "unsafe", "1.0.0-preview.2")
            else:
                root = self.folder / "clean"
                candidate.unpack_debian(package, root, "1.0.0-preview.2")
                self.assertEqual((root / "usr/bin/android-workspace").read_bytes(), entry.read_bytes())
                self.assertIn("install ok unpacked", (root / "var/lib/dpkg/status").read_text())

    def test_preview_versions_sort_before_stable(self):
        versions = ["1.0.0-preview.1", "1.0.0-preview.10", "1.0.0", "1.0.1-preview.1"]
        self.assertEqual(sorted(reversed(versions), key=c.order), versions)
        for version in versions:
            c.check_ref(version, "a" * 40)
        for bad in ("1.0.0-preview", "1.0.0-preview.0", "1.0.0-preview.01",
                    "1.0.0-preview.65536", "1.0.0-rc.1", "1.0.0-preview.1/x"):
            with self.subTest(version=bad), self.assertRaises(ValueError):
                c.check_ref(bad, "a" * 40)

    def test_import_requires_matching_flatpak_commit_and_branch(self):
        commit = self.folder / "exported"
        commit.write_text("a" * 64 + "\n")
        ref = self.folder / "refs/heads/app/io.github.newdarwindev.AndroidWorkspace/x86_64/beta"
        ref.parent.mkdir(parents=True)
        ref.write_bytes(commit.read_bytes())
        candidate.verify_flatpak_commit(self.folder, commit, "1.0.0-preview.1")
        with self.assertRaises(ValueError):
            candidate.verify_flatpak_commit(self.folder, commit, "1.0.0")
        ref.write_text("b" * 64)
        with self.assertRaises(ValueError):
            candidate.verify_flatpak_commit(self.folder, commit, "1.0.0-preview.1")

    def test_verified_candidate(self):
        build = fixture(self.folder)
        self.assertEqual(c.verify_candidate(self.folder, "1.0.0", "a" * 40), build)
        for version, revision in (("1.0.1", "a" * 40), ("1.0.0", "b" * 40)):
            with self.assertRaises(ValueError):
                c.verify_candidate(self.folder, version, revision)

    def test_local_build_is_never_promoted(self):
        fixture(self.folder, "local")
        with self.assertRaisesRegex(ValueError, "owner-dispatched"):
            c.verify_candidate(self.folder, "1.0.0", "a" * 40)
        c.verify_candidate(self.folder, "1.0.0", "a" * 40, allow_local=True)

    def test_hold_on_extra_missing_or_changed_asset(self):
        build = fixture(self.folder)
        stray = self.folder / "diagnostics.log"
        stray.write_bytes(b"Hello")
        with self.assertRaises(ValueError):
            c.verify_candidate(self.folder, "1.0.0", "a" * 40)
        stray.unlink()
        path = self.folder / build["artifacts"]["linux-flatpak"]
        path.unlink()
        with self.assertRaises(ValueError):
            c.verify_candidate(self.folder, "1.0.0", "a" * 40)
        path.write_bytes(b"replacement")
        with self.assertRaises(ValueError):
            c.verify_candidate(self.folder, "1.0.0", "a" * 40)
        (self.folder / "SHA256SUMS").write_text(c.checksum_text(
            self.folder, [*build["artifacts"].values(), *c.SUPPLEMENTAL]), "ascii")
        with self.assertRaisesRegex(ValueError, "hashes"):
            c.verify_candidate(self.folder, "1.0.0", "a" * 40)

    def test_duplicate_json_keys_and_symlinks(self):
        path = self.folder / "file"
        path.write_bytes(b'{"id":1, "id":2}')
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            c.load(path)
        (self.folder / "link").symlink_to(path)
        with self.assertRaises(ValueError):
            c.digest(self.folder / "link")

    def test_owner_dispatch_only(self):
        from src.desktop import __version__
        env = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY": c.REPOSITORY,
               "GITHUB_SHA": "a" * 40, "GITHUB_REF": "refs/heads/main", "GITHUB_ACTOR_ID": str(c.OWNER),
               "GITHUB_TRIGGERING_ACTOR": "newdarwindev", "GITHUB_RUN_ID": "12"}
        def response(command, *args):
            return "a" * 40 if command == "rev-parse" else ""
        with patch.object(candidate, "git", side_effect=response):
            candidate.trusted_checkout(__version__, "workflow_dispatch", env)
            for key, val in env.items():
                with self.subTest(field=key), self.assertRaises(ValueError):
                    candidate.trusted_checkout(__version__, "workflow_dispatch", dict(env, **{key: val + "x"}))

    def test_disallowed_destinations(self):
        for host in ("github.com", "api.github.com", "pipelines.actions.githubusercontent.com",
                     "results-receiver.actions.githubusercontent.com", "uploads.github.com"):
            self.assertTrue(relay.allowed(host))
        for host in ("github.com.example.org", "evilgithub.com", "example.org", "localhost",
                     ".actions.githubusercontent.com", "127.0.0.1", "192.168.0.1", "github.com:22",
                     "github.com\n", "github.com@fake.example.org", "api.github.com/path"):
            self.assertFalse(relay.allowed(host))

    def test_incomplete_or_invalid_go_inputs(self):
        sums = self.folder / "go.sum"
        for name in ("../outside", "github.com/owner/package"):
            sums.write_text(name + " v1.0.1 h1:" + "a" * 43 + "=\n")
            with self.assertRaises(ValueError):
                seed.proxy_files(sums, self.folder, self.folder / "download")


if __name__ == "__main__":
    unittest.main()
