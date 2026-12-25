"""Authorize exactly one pending release job, from a reviewed checkout on the build host.

The ordinary owner CLI session stays outside both containers. The runner only
receives its own just-in-time configuration, through an anonymous pipe.
"""
from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import time
from pathlib import Path

from ci import contracts as c
from ci.contracts import require
from ci.runner import capacity

BASE = "repos/" + c.REPOSITORY
WORKFLOW = ".github/workflows/release.yml"
ROLES = {"candidate": "workflow_dispatch", "publish": "push", "pages": "push"}
IMAGE = re.compile("sha256:[0-9a-f]{64}")


def api(path, body=None, method=None):
    args = ["gh", "api", "-H", "X-GitHub-Api-Version: 2026-03-10"]
    if method:
        args += ["--method", method]
    if body is not None:
        args += ["--input", "-"]
    result = subprocess.run([*args, path], input=c.json_bytes(body) if body is not None else b"",
                            capture_output=True, timeout=90)
    if result.returncode:
        # Never interpolate a response that could contain a credential.
        raise RuntimeError("GitHub API request failed for " + path.split("?")[0])
    return json.loads(result.stdout) if result.stdout else {}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=c.ROOT, text=True).strip()


def expected_ref(mode, version, revision):
    c.check_ref(version, revision)
    require(mode in ROLES, "Unsupported release job")
    if mode == "candidate":
        return "main"
    if mode == "pages":
        return f"v-pages-{version}-{revision[:12]}"
    return "v" + version


def expected_title(mode, version, revision):
    if mode == "candidate":
        return "Candidate " + version
    return "Publish " + expected_ref(mode, version, revision)


def validate_run(run, mode, version, revision):
    c.check_ref(version, revision)
    require(mode in ROLES and run.get("path") == WORKFLOW and run.get("event") == ROLES[mode],
            "Unexpected release workflow")
    require(run.get("head_branch") == expected_ref(mode, version, revision)
            and run.get("head_sha") == revision, "Expected the reviewed revision")
    for key in ("actor", "triggering_actor"):
        require(run.get(key, {}).get("id") == c.OWNER, "Expected the repository owner's run")
    for key in ("repository", "head_repository"):
        require(run.get(key, {}).get("full_name") == c.REPOSITORY, "Unexpected repository")
    require(type(run.get("id")) is int and run["id"] > 0 and type(run.get("run_attempt")) is int
            and run["run_attempt"] > 0, "Invalid run identifiers")
    require(run.get("display_title") == expected_title(mode, version, revision), "Wrong requested version")
    return f'{run["id"]}-{run["run_attempt"]}'


def labels(job):
    require(re.fullmatch(r"[1-9][0-9]{0,19}-[1-9][0-9]{0,5}", job), "Bad job ID")
    return ["self-hosted", "Linux", "X64", "android-workspace", "aw-" + job]


def queued_run(number, mode, version, revision):
    path = f"{BASE}/actions/runs/{number}"
    for attempt in range(36):
        run = api(path)
        # Immediately after dispatch GitHub can return a placeholder display title.
        # Never request a JIT configuration until the run and job agree.
        expected = expected_title(mode, version, revision)
        if attempt < 5 and run.get("display_title") != expected:
            time.sleep(3)
            continue
        job = validate_run(run, mode, version, revision)
        require(run.get("id") == number and run.get("status") in
                {"queued", "pending", "in_progress", "requested", "waiting"},
                "This release job is no longer waiting")
        jobs = api(path + "/jobs?filter=latest").get("jobs", [])
        queued = [j for j in jobs if j.get("status") == "queued"]
        if queued:
            require(len(queued) == 1 and queued[0]["name"] == mode
                    and queued[0]["head_sha"] == revision and queued[0]["run_id"] == number
                    and sorted(v.lower() for v in queued[0]["labels"]) ==
                    sorted(v.lower() for v in labels(job)), "Unexpected workflow job or runner selectors")
            return job
        time.sleep(4)
    raise RuntimeError("No eligible job was queued")


def owner_preflight(mode, version, revision):
    c.check_ref(version, revision)
    require(api("user")["id"] == c.OWNER, "Requires the repository owner's CLI session")
    repo = api(BASE)
    require(repo["full_name"] == c.REPOSITORY and repo["owner"]["id"] == c.OWNER
            and repo["default_branch"] == "main", "Unexpected project or default branch")
    require(git("rev-parse", "HEAD") == revision and not git("status", "--porcelain"),
            "Use a clean, reviewed local checkout of this revision")
    require(api(BASE + "/git/ref/heads/main")["object"]["sha"] == revision,
            "Candidate must match the reviewed default branch")
    if mode in ("publish", "pages"):
        require(repo["visibility"] == "public", "Public release settings have not been verified")
        require(api(BASE + "/commits/" + expected_ref(mode, version, revision))["sha"] == revision,
                "Version tag does not point to this revision")
    return repo


def dispatch(version):
    response = api(BASE + "/actions/workflows/release.yml/dispatches",
                   {"ref": "main", "inputs": {"version": version}})
    number = response.get("workflow_run_id")
    require(type(number) is int and number > 0, "Dispatch did not return an ID. Use the queued run ID.")
    print("Dispatched candidate run", number, flush=True)
    return number


def find_runner(identifier):
    """Find one disposable registration, including on paginated installations."""
    page = 1
    while True:
        batch = api(f"{BASE}/actions/runners?per_page=100&page={page}")
        for item in batch["runners"]:
            if item.get("id") == identifier:
                return item
        if page * 100 >= batch.get("total_count", len(batch["runners"])):
            return None
        require(page < 100, "Too many runners for a bounded cleanup check")
        page += 1


def retire_runner(identifier, name, job):
    """Allow reporting delays after local shutdown. Never remove an active worker."""
    for attempt in range(7):
        item = find_runner(identifier)
        if item is None:
            return
        require(item.get("name") == name and item.get("ephemeral", True) is True
                and "aw-" + job in {label["name"] for label in item.get("labels", [])},
                "Runner identity changed during cleanup")
        if item.get("busy") is False:
            api(f"{BASE}/actions/runners/{identifier}", method="DELETE")
            return
        if attempt < 6:
            time.sleep(5)
    print(f"Job {job} runner {identifier} is still busy. Check the run and worker before retrying.",
          flush=True)


def supervise(mode, job, revision, image):
    require(IMAGE.fullmatch(image), "Pass the exact reviewed image digest")
    runner_name = "aw-" + secrets.token_hex(8)
    here = Path(__file__).resolve().with_name("job.sh")
    roller = ["bash", str(here), mode, job, image]
    if mode in ("publish", "pages"):
        roller.append(revision)
    request = {"name": runner_name, "runner_group_id": 1, "labels": labels(job), "work_folder": "_work"}
    ready = api(BASE + "/actions/runners/generate-jitconfig", request)
    identifier = None
    try:
        runner = ready.get("runner")
        require(isinstance(runner, dict) and type(runner.get("id")) is int and runner["id"] > 0
                and runner.get("name") == runner_name, "Unconfirmed disposable runner registration")
        identifier = runner["id"]
        # The JIT endpoint has one-job semantics. Some versions omit the optional
        # ephemeral field, so check it when present and require the exact job label.
        require(runner.get("ephemeral", True) is True
                and "aw-" + job in {item["name"] for item in runner["labels"]},
                "A disposable one-job runner is required")
        config = ready.pop("encoded_jit_config")
        require(isinstance(config, str) and re.fullmatch("[a-zA-Z0-9+/=_-]+", config),
                "Invalid one-use configuration")
        subprocess.run(["timeout", "--signal=TERM", "--kill-after=45s", "240m" if mode == "publish" else "100m", *roller],
                       input=config.encode("ascii") + b"\n", stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
    finally:
        if identifier is not None:
            retire_runner(identifier, runner_name, job)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=ROLES)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--image", required=True, help="local Docker image ID including sha256 prefix")
    parser.add_argument("--run", type=int, help="an existing queued run, required for tag publication")
    args = parser.parse_args()
    require(IMAGE.fullmatch(args.image), "Supply the exact isolated image digest")
    require(args.mode == "candidate" or args.run, "Expected a protected tag workflow run")
    owner_preflight(args.mode, args.version, args.revision)
    capacity.check(starting=True)
    number = args.run or dispatch(args.version)
    job = queued_run(number, args.mode, args.version, args.revision)
    print("Starting disposable job", job, flush=True)
    supervise(args.mode, job, args.revision, args.image)
    for _ in range(25):
        run = api(f"{BASE}/actions/runs/{number}")
        require(validate_run(run, args.mode, args.version, args.revision) == job, "Run attempt changed")
        if run["status"] == "completed":
            require(run["conclusion"] == "success", "Release job failed. Do not use the handoff.")
            print("Verified workflow job, output volume aw-results-" + job)
            return
        time.sleep(5)
    raise RuntimeError("No final workflow status. Preserve evidence and inspect this run.")


if __name__ == "__main__":
    main()
