"""Refresh the homepage of a published release without changing its packages or history."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil

from ci import contracts as c, publish
from ci.contracts import require
from ci.runner.operate import expected_ref, git
from scripts import site_release


def rebuild(source: Path, output: Path, version: str) -> str:
    """Bind both site trees to the tag and preserve every versioned record."""
    before = publish.site_digest(source)
    require(not output.exists() and not output.is_symlink() and
            not output.resolve().is_relative_to(source.resolve()), "Use a new, separate output folder")
    data = c.load(source / "releases.json", 24_000_000)
    latest = data["releases"][0]
    require(latest["version"] == version and latest["is_preview"] == c.is_preview(version),
            "Only the latest published homepage can be refreshed")
    files = latest["files"]
    expected = set(c.names(version).values())
    require(len(files) == len(expected) and {item["name"] for item in files} == expected,
            "Expected the exact five published downloads")
    require(all(c.SHA256.fullmatch(item["sha256"]) and type(item["size"]) is int and
                item["size"] > 0 for item in files), "Invalid published download metadata")
    version_dir = source / "releases" / version
    c.safe_file(version_dir / "index.html")
    c.safe_file(version_dir / "notes.md")
    template = c.ROOT / "site"
    html = site_release._home_page((template / "index.html").read_text(encoding="utf-8"), latest)
    shutil.copytree(source, output, symlinks=True)
    (output / "index.html").write_text(html, encoding="utf-8")
    (output / "assets/site.js").unlink(missing_ok=True)
    shutil.copyfile(template / "assets/site.css", output / "assets/site.css")
    after = publish.site_digest(output)
    require(before != after, "No site change to deploy")
    return f"Android Workspace Pages {version} {before} {after}"


def prepare(source: Path, output: Path, version: str, revision: str, env=None) -> str:
    c.check_ref(version, revision)
    require(git("rev-parse", "HEAD") == revision and not git("status", "--porcelain"),
            "Use a clean, reviewed checkout")
    tags = {tag[1:] for tag in git("tag", "--list", "v*").splitlines()
            if c.VERSION.fullmatch(tag[1:])}
    require(tags and max(tags, key=c.order) == version, "A newer release exists or a tag is missing")
    git("merge-base", "--is-ancestor", "refs/tags/v" + version, revision)
    name = expected_ref("pages", version, revision)
    authorization = publish.protected_subject(name, revision, env) if env is not None else None
    subject = rebuild(source, output, version)
    if env is not None:
        require(authorization == subject, "The tag does not approve both website digests")
    return subject


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("review", "deploy"))
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    print(prepare(args.source, args.output, args.version, args.revision,
                  os.environ if args.command == "deploy" else None))


if __name__ == "__main__":
    main()
