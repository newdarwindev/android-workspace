"""Review private evidence and promote the exact files authorized by a protected tag."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

from ci import acceptance, contracts as c, gallery, native
from ci.contracts import require
from ci.runner.operate import BASE, api, git, validate_run
from scripts import site_release

SITE_FILE = re.compile(
    r"(?:index\.html|releases\.json|atom\.xml|(?:archive|latest)/index\.html|assets/site\.(?:css|js)"
    r"|releases/[0-9]+\.[0-9]+\.[0-9]+(?:-preview\.[1-9][0-9]{0,4})?/(?:index\.html|notes\.md|gallery/[A-Za-z0-9_.-]+\.png))")
BASE_FILES = {"index.html", "releases.json", "atom.xml", "latest/index.html", "archive/index.html",
              "assets/site.css"}


def site_digest(folder):
    require(not folder.is_symlink() and folder.is_dir(), "Missing versioned website")
    index = {}
    total = 0
    for item in sorted(folder.rglob("*")):
        require(not item.is_symlink(), "Symbolic links are not accepted in a public site")
        if item.is_dir():
            continue
        rel = item.relative_to(folder).as_posix()
        require(SITE_FILE.fullmatch(rel) and item.stat().st_nlink == 1, "Unexpected site asset")
        total += c.safe_file(item, 25_000_000).stat().st_size
        require(total <= 950_000_000, "The website archive is approaching the Pages size limit")
        index[rel] = c.digest(item)
    require(BASE_FILES.issubset(index), "Missing site pages")
    return hashlib.sha256(c.json_bytes(index)).hexdigest()


def archive(root, version):
    previous = root / "previous"
    tags = git("tag", "--list", "v*").splitlines()
    prior = {tag[1:] for tag in tags if c.VERSION.fullmatch(tag[1:]) and
             c.order(tag[1:]) < c.order(version)}
    if not prior:
        require(version in ("1.0.0-preview.1", "1.0.0") and not previous.exists()
                and not previous.is_symlink(), "Unexpected or incomplete release archive")
        return None, None
    site_digest(previous)
    data = c.load(previous / "releases.json", 24_000_000)
    versions = [item["version"] for item in data["releases"]]
    require(versions and all(c.VERSION.fullmatch(v) for v in versions), "Missing previous gallery")
    require(set(versions) == prior and len(versions) == len(prior), "Previous releases are incomplete")
    latest = max(versions, key=c.order)
    return previous, previous / "releases" / latest


def review(root, out, version, revision, date, approved=None):
    c.check_ref(version, revision)
    require(not out.exists() and not out.is_symlink(), "Choose a new review output folder")
    require(git("rev-parse", "HEAD") == revision and not git("status", "--porcelain"),
            "Use the clean, tested revision")
    require(not root.is_symlink() and not (root / "candidate").is_symlink(), "Unexpected handoff link")
    assets = root / "candidate/assets"
    synthetic = root / "candidate/synthetic"
    build = c.verify_candidate(assets, version, revision)
    published = dt.date.fromisoformat(date)
    require(c.timestamp(build["created"]).date() <= published <= dt.datetime.now(dt.timezone.utc).date(),
            "Incorrect review date")
    if c.is_preview(version):
        require(not (root / "live").exists() and not (root / "live").is_symlink(),
                "Public previews accept synthetic evidence only")
        live, live_digest = [], None
    else:
        live, live_digest = acceptance.validate(root / "live", assets, build)
    native_shots = native.validate(root / "native", assets, build)
    require(c.screenshot_index(synthetic, c.LINUX) == build["synthetic"], "Linux evidence has changed")
    previous, previous_release = archive(root, version)
    out.mkdir(mode=0o700, parents=True)
    site = out / "site"
    with tempfile.TemporaryDirectory(prefix="release-journal-") as staging:
        public = Path(staging)
        shots = gallery.prepare(synthetic, native_shots, public, previous_release)
        if approved:
            require(approved.get("gallery_sha256") == shots["sha256"], "Unreviewed screenshot changes")
        c.save(public / "release.json", {
            "schema": 1, "version": version, "date": published.isoformat(), "revision": revision,
            "files": build["files"], "screenshots": shots["screenshots"], "live_tests": live,
        })
        details = site_release.build_site(public, site, previous_site=previous, repo=c.ROOT,
                    preview=approved is None, approved_changes_sha256=approved["changes_sha256"] if approved else None)
    record = {
        "schema": 1, "version": version, "revision": revision, "date": published.isoformat(),
        "run_id": build["run_id"], "repository": c.REPOSITORY, "actor_id": c.OWNER,
        "checksums_sha256": c.digest(assets / "SHA256SUMS"), "site_sha256": site_digest(site),
        "native_sha256": c.digest(root / "native/verification-status.json"), "live_sha256": live_digest,
        "gallery_sha256": shots["sha256"], "changes_sha256": details["changes_sha256"],
    }
    if approved is not None:
        require(record == approved, "Private evidence or public review has changed")
    c.save(out / "review.json", record)
    print(f"Verified {details['screenshots']} synthetic captures, {len(live)} live results and five formats")
    print("Review SHA-256", c.digest(out / "review.json"))
    return record


def approve(root, out, expected):
    report = out / "review.json"
    require(c.SHA256.fullmatch(expected) and expected == c.digest(report), "Incorrect review digest")
    record = c.load(report)
    require(site_digest(out / "site") == record["site_sha256"], "Site changed after review")
    require(git("rev-parse", "HEAD") == record["revision"], "Checkout changed after review")
    dest = root / "approval.json"
    c.save(dest, record)
    require(c.digest(dest) == expected, "Review is not in canonical form")


def protected_subject(tag, revision, env):
    require(env.get("GITHUB_REPOSITORY") == c.REPOSITORY and env.get("GITHUB_EVENT_NAME") == "push"
            and env.get("GITHUB_ACTOR_ID") == str(c.OWNER) and env.get("GITHUB_TRIGGERING_ACTOR") ==
            c.REPOSITORY.split("/")[0] and env.get("GITHUB_REF_PROTECTED") == "true"
            and env.get("GITHUB_REF") == "refs/tags/" + tag and env.get("GITHUB_SHA") == revision,
            "Promotion requires an owner-created protected version tag")
    event = c.load(Path(env["GITHUB_EVENT_PATH"]), 30_000_000)
    require(event.get("created") is True and event.get("deleted") is False
            and event.get("forced") is False and event.get("sender", {}).get("id") == c.OWNER
            and event.get("repository", {}).get("visibility") == "public", "Expected public tag creation")
    ref = "refs/tags/" + tag
    require(git("rev-parse", ref + "^{commit}") == revision and git("cat-file", "-t", ref) == "tag",
            "Expected an annotated tag for the reviewed commit")
    return git("for-each-ref", "--format=%(contents:subject)", ref)


def protected_tag(root, version, revision, env):
    c.check_ref(version, revision)
    subject = protected_subject("v" + version, revision, env)
    require(subject == "Android Workspace " + version + " " + c.digest(root / "approval.json"),
            "Tag does not authorize this evidence")
    approved = c.load(root / "approval.json")
    require(approved["version"] == version and approved["revision"] == revision,
            "Incorrect approved revision")
    run = api(BASE + "/actions/runs/" + str(approved["run_id"]))
    validate_run(run, "candidate", version, revision)
    require(run["id"] == approved["run_id"] and run["status"] == "completed"
            and run["conclusion"] == "success", "Candidate job did not pass")
    return approved


def gh_release(*args):
    subprocess.run(["gh", "release", *map(str, args), "--repo", c.REPOSITORY], check=True, timeout=11400)


def remote_assets(release, paths, *, partial=False):
    expected = {p.name: p for p in paths}
    found = set()
    for item in release["assets"]:
        name = item["name"]
        require(name in expected and name not in found and item["state"] == "uploaded",
                "Unexpected, duplicate or incomplete remote file")
        path = expected[name]
        require(item["size"] == path.stat().st_size and item.get("digest") == "sha256:" + c.digest(path),
                "Remote asset differs from the tested file")
        found.add(name)
    if not partial:
        require(found == set(expected), "A remote file is missing")
    return sorted(set(expected) - found)


def release(root, out, version, revision):
    approved = protected_tag(root, version, revision, os.environ)
    require(c.load(out / "review.json") == approved and site_digest(out / "site") == approved["site_sha256"],
            "The staged site is not the reviewed site")
    assets = root / "candidate/assets"
    c.verify_candidate(assets, version, revision)
    require(c.digest(assets / "SHA256SUMS") == approved["checksums_sha256"], "Package evidence changed")
    paths = sorted(assets.iterdir())
    tag = "v" + version
    title = "Android Workspace " + version
    preview = c.is_preview(version)
    flags = ["--prerelease", "--latest=false"] if preview else []
    notes = out / "site/releases" / version / "notes.md"
    matches = [r for r in api(BASE + "/releases?per_page=100") if r["tag_name"] == tag]
    require(len(matches) <= 1, "Unexpected duplicate releases")
    if not matches:
        gh_release("create", tag, "--verify-tag", "--draft", "--title", title, "--notes-file", notes, *flags)
        matches = [r for r in api(BASE + "/releases?per_page=100") if r["tag_name"] == tag]
    require(len(matches) == 1, "Release draft is unavailable")
    path = BASE + "/releases/" + str(matches[0]["id"])
    draft = api(path)
    require(draft["tag_name"] == tag and draft["name"] == title and draft["prerelease"] is preview
            and (draft["body"] or "").replace("\r\n", "\n").strip() == notes.read_text().strip(),
            "Unexpected existing release contents")
    if draft["draft"]:
        for name in remote_assets(draft, paths, partial=True):
            gh_release("upload", tag, assets / name)
        remote_assets(api(path), paths)
        gh_release("edit", tag, "--draft=false", "--verify-tag", *(flags or ["--latest"]))
    final = api(path)
    require(final["draft"] is False and final["tag_name"] == tag and final["prerelease"] is preview,
            "Release state differs from approval")
    remote_assets(final, paths)
    print("GitHub Release asset digests verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("review", "approve", "verify", "release"))
    parser.add_argument("--root", type=Path, required=True, help="private handoff")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version")
    parser.add_argument("--revision")
    parser.add_argument("--review-sha256")
    args = parser.parse_args()
    if args.mode == "approve":
        require(args.review_sha256, "Read the private review before approving its exact digest")
        approve(args.root, args.output, args.review_sha256)
        return
    c.check_ref(args.version, args.revision)
    params = (args.root, args.output, args.version, args.revision)
    if args.mode == "review":
        review(*params, date=dt.datetime.now(dt.timezone.utc).date().isoformat())
    elif args.mode == "verify":
        approved = protected_tag(args.root, args.version, args.revision, os.environ)
        review(*params, date=approved["date"], approved=approved)
    else:
        release(*params)


if __name__ == "__main__":
    main()
