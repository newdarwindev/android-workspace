from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from ci import contracts as c, publish
from ci.runner import operate


def dispatch():
    return {"id": 32, "run_attempt": 1, "head_sha": "a" * 40, "head_branch": "main",
            "actor": {"id": c.OWNER}, "triggering_actor": {"id": c.OWNER},
            "display_title": "Candidate 1.0.0", "path": ".github/workflows/release.yml",
            "repository": {"full_name": c.REPOSITORY}, "head_repository": {"full_name": c.REPOSITORY},
            "event": "workflow_dispatch", "status": "queued"}


class JobAuthorization(unittest.TestCase):
    def test_candidate_requires_both_owner_identities_and_exact_repository(self):
        self.assertEqual(operate.validate_run(dispatch(), "candidate", "1.0.0", "a" * 40), "32-1")
        for key, value in (("actor", {"id": 2}), ("triggering_actor", {"id": 2}), ("repository", {}),
                           ("head_repository", {}), ("path", "elsewhere"), ("head_branch", "untrusted"),
                           ("head_sha", "b" * 40), ("event", "pull_request"), ("run_attempt", 0),
                           ("display_title", "Candidate 1.0.1")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                operate.validate_run(dict(dispatch(), **{key: value}), "candidate", "1.0.0", "a" * 40)

    def test_website_tag_is_separate_from_package_promotion(self):
        revision = "a" * 40
        name = "v-pages-1.0.0-preview.1-" + revision[:12]
        run = dict(dispatch(), head_branch=name, event="push", display_title="Publish " + name)
        self.assertEqual(operate.validate_run(run, "pages", "1.0.0-preview.1", revision), "32-1")
        with self.assertRaises(ValueError):
            operate.validate_run(run, "publish", "1.0.0-preview.1", revision)
        for field, value in (("actor", {}), ("triggering_actor", {}), ("event", "workflow_dispatch"),
                             ("head_branch", "v1.0.0-preview.1"), ("head_branch", name[:-1] + "b")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                operate.validate_run(dict(run, **{field: value}), "pages", "1.0.0-preview.1", revision)

    def test_attempt_bound_labels_and_single_job(self):
        job = {"labels": operate.labels("32-1"), "status": "queued", "name": "candidate",
               "head_sha": "a" * 40, "run_id": 32}
        with patch.object(operate, "api", side_effect=[dispatch(), {"jobs": [job]}]):
            self.assertEqual(operate.queued_run(32, "candidate", "1.0.0", "a" * 40), "32-1")
        for queued in ([job, job], [dict(job, labels=operate.labels("32-2"))],
                       [dict(job, name="publish")], [dict(job, labels=["self-hosted"])]):
            with patch.object(operate, "api", side_effect=[dispatch(), {"jobs": queued}]), self.assertRaises(ValueError):
                operate.queued_run(32, "candidate", "1.0.0", "a" * 40)

    def test_partial_dispatch_response_is_never_registered(self):
        job = {"labels": operate.labels("32-1"), "status": "queued", "name": "candidate",
               "head_sha": "a" * 40, "run_id": 32}
        replies = [dict(dispatch(), display_title=""), dispatch(), {"jobs": [job]}]
        with patch.object(operate, "api", side_effect=replies), patch.object(operate.time, "sleep") as pause:
            self.assertEqual(operate.queued_run(32, "candidate", "1.0.0", "a" * 40), "32-1")
        pause.assert_called_once()

    def test_only_expected_triggers_and_pinned_actions(self):
        workflow = (c.ROOT / operate.WORKFLOW).read_text()
        for disallowed in ("pull_request", "issue_comment", "workflow_call", "schedule:", "branches:"):
            self.assertNotIn(disallowed, workflow)
        self.assertEqual(workflow.count("github.actor_id == '329000935'"), 3)
        self.assertIn("github.ref_protected", workflow)
        self.assertIn("github.event.created", workflow)
        self.assertEqual(workflow.count("aw-" + "$" + "{{ github.run_id }}-" + "$" + "{{ github.run_attempt }}"), 3)
        actions = re.findall(r"uses: (\S+)", workflow)
        self.assertEqual(len(actions), 7)
        release, refresh = workflow.split("\n  pages:\n")
        self.assertIn("!startsWith(github.ref_name, 'v-pages-')", release)
        self.assertIn("startsWith(github.ref_name, 'v-pages-')", refresh)
        self.assertIn("contents: read", refresh)
        self.assertNotIn("contents: write", refresh)
        self.assertNotIn("ci.publish release", refresh)
        self.assertIn("ci.pages deploy", refresh)
        for ref in actions:
            self.assertRegex(ref, r"^actions/[a-z-]+@[a-f0-9]{40}$")
        self.assertNotIn("ci.candidate", workflow.split("\n  publish:\n")[1])
        self.assertIn(operate.WORKFLOW.removeprefix(".github/"), (c.ROOT / "AGENTS.md").read_text())

    def test_offline_runner_is_removed_only_after_it_is_idle(self):
        busy = {"id": 10, "name": "aw-1234", "labels": [{"name": "aw-32-1"}], "busy": True}
        responses = [{"runners": [busy]}, {"runners": [dict(busy, busy=False)]}, {}]
        with patch.object(operate, "api", side_effect=responses) as api, patch.object(operate.time, "sleep") as wait:
            operate.retire_runner(10, "aw-1234", "32-1")
        wait.assert_called_once_with(5)
        self.assertEqual(api.call_args.args[0], operate.BASE + "/actions/runners/10")
        self.assertEqual(api.call_args.kwargs["method"], "DELETE")

    def test_busy_unknown_and_disappeared_runner_are_left_alone(self):
        busy = {"id": 10, "name": "aw-1234", "labels": [{"name": "aw-32-1"}], "busy": True}
        with patch.object(operate, "api", return_value={"runners": [busy]}) as api, \
                patch.object(operate.time, "sleep") as wait, patch("builtins.print") as warning:
            operate.retire_runner(10, "aw-1234", "32-1")
        self.assertEqual(wait.call_count, 6)
        self.assertEqual(api.call_count, 7)
        self.assertFalse(any(c.kwargs.get("method") for c in api.call_args_list))
        self.assertIn("32-1", warning.call_args.args[0])
        with patch.object(operate, "api", return_value={"runners": []}) as api:
            operate.retire_runner(10, "aw-1234", "32-1")
        self.assertEqual(api.call_count, 1)
        for change in ({"name": "unrelated"}, {"ephemeral": False}, {"labels": []}):
            updated = dict(busy, busy=False, **change)
            with patch.object(operate, "api", return_value={"runners": [updated]}) as api, \
                    self.assertRaisesRegex(ValueError, "identity changed"):
                operate.retire_runner(10, "aw-1234", "32-1")
            self.assertEqual(api.call_count, 1)

    def test_cleanup_checks_the_exact_registration_on_later_pages(self):
        entries = [{"runners": [{"id": n} for n in range(1, 101)], "total_count": 101},
                   {"runners": [{"id": 101}], "total_count": 101}]
        with patch.object(operate, "api", side_effect=entries) as api:
            self.assertEqual(operate.find_runner(101), {"id": 101})
        self.assertIn("page=2", api.call_args.args[0])

    def test_malformed_registration_never_starts_a_worker(self):
        for response in ({}, {"runner": {"id": 1, "name": "other"}}):
            with patch.object(operate, "api", return_value=response) as api, \
                    patch.object(operate.subprocess, "run") as start, \
                    self.assertRaisesRegex(ValueError, "Unconfirmed"):
                operate.supervise("candidate", "32-1", "a" * 40, "sha256:" + "0" * 64)
            start.assert_not_called()
            self.assertEqual(api.call_count, 1)

    def test_runner_configuration_is_piped_and_deregistered_after_failure(self):
        image = "sha256:" + "0" * 64
        runner = {"id": 10, "name": "aw-1234", "labels": [{"name": "aw-32-1"}], "busy": False}
        ready = {"runner": runner, "encoded_jit_config": "exampledata"}
        with patch.object(operate.secrets, "token_hex", return_value="1234"), \
                patch.object(operate, "api", side_effect=[ready, {"runners": [runner]}, {}]) as api, \
                patch.object(operate.subprocess, "run", side_effect=RuntimeError) as call, \
                self.assertRaises(RuntimeError):
            operate.supervise("candidate", "32-1", "a" * 40, image)
        self.assertEqual(call.call_args.kwargs["input"], b"exampledata\n")
        self.assertNotIn("exampledata", str(call.call_args.args))
        self.assertEqual(api.call_args.kwargs["method"], "DELETE")


class Promotion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.expected = "a" * 40

    def test_protected_annotated_tag_and_successful_candidate(self):
        event = self.root / "event.json"
        c.save(event, {"created": True, "deleted": False, "forced": False, "sender": {"id": c.OWNER},
                       "repository": {"visibility": "public"}})
        env = {"GITHUB_REPOSITORY": c.REPOSITORY, "GITHUB_ACTOR_ID": str(c.OWNER),
               "GITHUB_TRIGGERING_ACTOR": "newdarwindev", "GITHUB_EVENT_NAME": "push",
               "GITHUB_REF_PROTECTED": "true", "GITHUB_REF": "refs/tags/v1.0.0",
               "GITHUB_SHA": self.expected, "GITHUB_EVENT_PATH": str(event)}
        approved = {"revision": self.expected, "version": "1.0.0", "run_id": 32}
        c.save(self.root / "approval.json", approved)
        subject = "Android Workspace 1.0.0 " + c.digest(self.root / "approval.json")
        run = dict(dispatch(), status="completed", conclusion="success")
        with patch.object(publish, "git", side_effect=[self.expected, "tag", subject]), \
                patch.object(publish, "api", return_value=run):
            self.assertEqual(publish.protected_tag(self.root, "1.0.0", self.expected, env), approved)
        for key in ("GITHUB_ACTOR_ID", "GITHUB_REF", "GITHUB_REF_PROTECTED", "GITHUB_SHA"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                publish.protected_tag(self.root, "1.0.0", self.expected, dict(env, **{key: "false"}))
        for actual, state in ((subject[:-1], "success"), (subject, "failure")):
            with patch.object(publish, "git", side_effect=[self.expected, "tag", actual]), \
                    patch.object(publish, "api", return_value=dict(run, conclusion=state)), \
                    self.assertRaises(ValueError):
                publish.protected_tag(self.root, "1.0.0", self.expected, env)

    def test_public_site_inventory_excludes_private_records(self):
        for filename in publish.BASE_FILES:
            path = self.root / filename
            path.parent.mkdir(exist_ok=True)
            path.write_text("sample")
        self.assertRegex(publish.site_digest(self.root), c.SHA256)
        (self.root / "attended.json").write_text("{}")
        with self.assertRaises(ValueError):
            publish.site_digest(self.root)

    def test_preview_publishes_without_marking_latest(self):
        version = "1.0.0-preview.1"
        folder = self.root / "candidate/assets"
        folder.mkdir(parents=True)
        (folder / "SHA256SUMS").write_text("fixture")
        notes = self.root / "site/releases" / version / "notes.md"
        notes.parent.mkdir(parents=True)
        notes.write_text("preview")
        record = {"checksums_sha256": c.digest(folder / "SHA256SUMS"), "site_sha256": "verified"}
        c.save(self.root / "review.json", record)
        draft = {"id": 5, "tag_name": "v" + version, "name": "Android Workspace " + version,
                 "prerelease": True, "draft": True, "body": "preview", "assets": []}
        with patch.object(publish, "protected_tag", return_value=record), \
                patch.object(publish, "site_digest", return_value="verified"), \
                patch.object(c, "verify_candidate"), patch.object(publish, "remote_assets", return_value=[]), \
                patch.object(publish, "api", side_effect=[[], [draft], draft, draft, dict(draft, draft=False)]), \
                patch.object(publish, "gh_release") as gh:
            publish.release(self.root, self.root, version, self.expected)
        self.assertEqual([call.args[0] for call in gh.call_args_list], ["create", "edit"])
        for command in gh.call_args_list:
            self.assertIn("--prerelease", command.args)
            self.assertIn("--latest=false", command.args)
            self.assertNotIn("--latest", command.args)

    def test_stable_preserves_preview_archive(self):
        with patch.object(publish, "git", return_value="v1.0.0-preview.1"):
            self.assertEqual(publish.archive(self.root, "1.0.0-preview.1"), (None, None))
            with self.assertRaises(ValueError):
                publish.archive(self.root, "1.0.0")
            previous = self.root / "previous"
            previous.mkdir()
            c.save(previous / "releases.json", {"releases": [{"version": "1.0.0-preview.1"}]})
            with patch.object(publish, "site_digest"):
                self.assertEqual(publish.archive(self.root, "1.0.0"),
                                 (previous, previous / "releases/1.0.0-preview.1"))

    def test_every_remote_byte_must_match(self):
        path = self.root / "asset"
        path.write_bytes(b"one")
        record = {"name": path.name, "size": 3, "digest": "sha256:" + c.digest(path), "state": "uploaded"}
        self.assertEqual(publish.remote_assets({"assets": [record]}, [path]), [])
        self.assertEqual(publish.remote_assets({"assets": []}, [path], partial=True), ["asset"])
        for files in ([], [record, record], [dict(record, digest="other")], [dict(record, size=4)],
                      [dict(record, state="pending")], [dict(record, name="other")]):
            with self.assertRaises(ValueError):
                publish.remote_assets({"assets": files}, [path])
