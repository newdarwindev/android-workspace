#!/usr/bin/env python3
"""Build safe, permanent GitHub Pages release pages from a public release summary.

The release directory contains metadata and synthetic PNGs only. Release binaries
remain on GitHub Releases; this script only creates links from a fixed allowlist.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import struct
import zlib
import xml.etree.ElementTree as ET


REPO = "newdarwindev/android-workspace"
REPO_URL = f"https://github.com/{REPO}"
ASSET_SUFFIXES = (
    "linux-x86_64.deb",
    "linux-x86_64.flatpak",
    "linux-x86_64.tar.gz",
    "windows-x86_64-setup.exe",
    "windows-x86_64.zip",
)
PLATFORMS = {"Linux XFCE", "Bazzite Desktop", "Windows"}
SCREENSHOT_PLATFORMS = PLATFORMS | {"Linux", "Cross-platform"}
SECTIONS = ("Highlights", "Features", "Fixes", "Known issues", "Other changes", "Migration")
CATEGORIES = {
    "feat": "Features",
    "feature": "Features",
    "fix": "Fixes",
    "docs": "Other changes",
    "perf": "Features",
    "refactor": "Other changes",
    "test": "Other changes",
    "build": "Other changes",
    "ci": "Other changes",
    "chore": "Other changes",
    "revert": "Fixes",
}
MAX_RELEASE_JSON = 256 * 1024
MAX_SCREENSHOT_BYTES = 12 * 1024 * 1024
MAX_SCREENSHOT_DIMENSION = 8000
MAX_SCREENSHOT_PIXELS = 12_000_000
MAX_NOTE_CHARS = 800


class ReleaseError(ValueError):
    """Raised for invalid or unsafe public release input."""


def _fail(message: str) -> None:
    raise ReleaseError(message)


def _text(value: object, field: str, limit: int = 180) -> str:
    if not isinstance(value, str):
        _fail(f"{field} must be text")
    value = " ".join(value.split())
    if not value or len(value) > limit:
        _fail(f"{field} must contain 1 to {limit} characters")
    if re.search(r"https?://|www\.|[\x00-\x1f\x7f]", value, re.I):
        _fail(f"{field} contains a URL or control character")
    if re.search(r"(?:serial|device\s*id|host\s*name|pairing\s*code|private\s*key|password|ssid|\b\d{1,3}(?:\.\d{1,3}){3}\b)", value, re.I):
        _fail(f"{field} contains private connection or device detail")
    return value


def _safe_relative_file(root: Path, relative: object, field: str) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        _fail(f"{field} must be a relative POSIX file path")
    posix = PurePosixPath(relative)
    if posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
        _fail(f"{field} contains an unsafe path")
    candidate = root.joinpath(*posix.parts)
    cursor = root
    for part in posix.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            _fail(f"{field} may not traverse symlinks")
    try:
        candidate.resolve(strict=True).relative_to(root.resolve(strict=True))
    except (FileNotFoundError, ValueError, OSError):
        _fail(f"{field} is missing or outside the release directory")
    if not candidate.is_file():
        _fail(f"{field} must name a regular file")
    return candidate


def _ensure_output_dir(path: Path, root: Path) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError:
        _fail("generated output path escaped its destination")
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            _fail("generated output may not traverse symlinks")
        if cursor.exists() and not cursor.is_dir():
            _fail("generated output directory collides with a file")
        cursor.mkdir(exist_ok=True)


def _check_output_file(path: Path) -> None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        _fail("generated output file collides with a link or directory")


def _png_dimensions(path: Path) -> tuple[int, int]:
    size = path.stat().st_size
    if size < 33 or size > MAX_SCREENSHOT_BYTES:
        _fail("screenshot size is outside the allowed range")
    raw = path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        _fail("screenshots must be valid PNG files")
    offset, width, height = 8, 0, 0
    saw_ihdr = saw_idat = saw_iend = False
    while offset + 12 <= len(raw):
        length = struct.unpack(">I", raw[offset:offset + 4])[0]
        kind = raw[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(raw):
            _fail("screenshot PNG has a truncated chunk")
        payload = raw[offset + 8:offset + 8 + length]
        expected_crc = struct.unpack(">I", raw[offset + 8 + length:end])[0]
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != expected_crc:
            _fail("screenshot PNG has an invalid chunk checksum")
        if not saw_ihdr:
            if kind != b"IHDR" or length != 13:
                _fail("screenshot PNG has no valid header")
            width, height = struct.unpack(">II", payload[:8])
            saw_ihdr = True
        elif kind == b"IHDR":
            _fail("screenshot PNG has duplicate headers")
        elif kind == b"IDAT":
            saw_idat = True
        elif kind == b"IEND":
            if length != 0 or end != len(raw):
                _fail("screenshot PNG has an invalid end chunk")
            saw_iend = True
            break
        offset = end
    if not (saw_ihdr and saw_idat and saw_iend):
        _fail("screenshot PNG is incomplete")
    if not (1 <= width <= MAX_SCREENSHOT_DIMENSION and 1 <= height <= MAX_SCREENSHOT_DIMENSION) or width * height > MAX_SCREENSHOT_PIXELS:
        _fail("screenshot dimensions are outside the allowed range")
    return width, height


def validate_release(release_dir: Path) -> dict:
    root = release_dir.resolve(strict=True)
    manifest = _safe_relative_file(root, "release.json", "release.json")
    if manifest.stat().st_size > MAX_RELEASE_JSON:
        _fail("release.json is too large")
    try:
        release = json.loads(manifest.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        _fail(f"release.json is not valid UTF-8 JSON: {exc}")
    if not isinstance(release, dict) or isinstance(release.get("schema"), bool) or not isinstance(release.get("schema"), int) or release.get("schema") != 1:
        _fail("release.json must use schema 1")
    version = release.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", version):
        _fail("version must be a plain semantic version such as 1.0.0")
    revision = release.get("revision")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        _fail("revision must be a 40-character Git commit hash")
    revision = revision.lower()
    try:
        date = dt.date.fromisoformat(release.get("date", ""))
    except (TypeError, ValueError):
        _fail("date must be a valid YYYY-MM-DD date")
    if date.isoformat() != release.get("date"):
        _fail("date must be in YYYY-MM-DD form")

    raw_files = release.get("files")
    expected = {f"android-workspace-{version}-{suffix}" for suffix in ASSET_SUFFIXES}
    if not isinstance(raw_files, list) or len(raw_files) != len(expected):
        _fail("files must list exactly the five supported release assets")
    files: list[dict] = []
    names: set[str] = set()
    for item in raw_files:
        if not isinstance(item, dict):
            _fail("each release asset must be an object")
        name = item.get("name")
        if not isinstance(name, str) or name not in expected or name in names:
            _fail("release asset name is unsupported or duplicated")
        digest = item.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            _fail(f"{name} needs a valid SHA-256 digest")
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or not 0 < size < 2**63:
            _fail(f"{name} needs a positive integer size")
        files.append({"name": name, "sha256": digest.lower(), "size": size})
        names.add(name)
    files.sort(key=lambda item: next(i for i, suffix in enumerate(ASSET_SUFFIXES) if item["name"].endswith(suffix)))

    live_tests = release.get("live_tests")
    if not isinstance(live_tests, list) or len(live_tests) != len(PLATFORMS):
        _fail("live_tests must contain one summary for each supported platform")
    checked: dict[str, bool] = {platform: False for platform in PLATFORMS}
    for item in live_tests:
        if not isinstance(item, dict):
            _fail("each live test must be an object")
        platform = item.get("platform")
        if not isinstance(platform, str) or platform not in PLATFORMS or checked.get(platform):
            _fail("live test platform must use a generic supported label")
        scenario = _text(item.get("scenario"), "live test scenario", 100)
        phones = item.get("phones")
        passed = item.get("passed")
        if isinstance(phones, bool) or not isinstance(phones, int) or phones < 2 or passed is not True:
            _fail("each live platform check must pass with at least two authorized phones")
        checked[platform] = True
    if not all(checked.values()):
        _fail("live_tests must include a passing test for each supported platform")

    raw_shots = release.get("screenshots")
    if not isinstance(raw_shots, list) or not raw_shots:
        _fail("screenshots must contain at least one approved synthetic PNG")
    screenshots: list[dict] = []
    shot_paths: set[str] = set()
    shot_names: set[str] = set()
    for item in raw_shots:
        if not isinstance(item, dict):
            _fail("each screenshot must be an object")
        rel = item.get("path")
        if not isinstance(rel, str) or not rel.startswith("screenshots/"):
            _fail("screenshot paths must be under screenshots/")
        file_path = _safe_relative_file(root, rel, "screenshot path")
        if rel in shot_paths:
            _fail("screenshot path is duplicated")
        basename = PurePosixPath(rel).name
        if basename in shot_names:
            _fail("screenshot filenames must be unique")
        width, height = _png_dimensions(file_path)
        platform = item.get("platform")
        if not isinstance(platform, str) or platform not in SCREENSHOT_PLATFORMS:
            _fail("screenshot platform must use a generic label")
        scenario = _text(item.get("scenario"), "screenshot scenario", 100)
        caption = _text(item.get("caption"), "screenshot caption", 180)
        alt = _text(item.get("alt"), "screenshot alt text", 220)
        screenshots.append({"path": rel, "platform": platform, "scenario": scenario, "caption": caption, "alt": alt, "width": width, "height": height})
        shot_paths.add(rel)
        shot_names.add(basename)

    return {"schema": 1, "version": version, "revision": revision, "date": date.isoformat(), "files": files,
            "screenshots": screenshots, "live_tests": [{"platform": p, "passed": True} for p in sorted(PLATFORMS)]}


def _git_history(repo: Path, revision: str, version: str) -> dict[str, int]:
    check = subprocess.run(["git", "rev-parse", "--verify", f"{revision}^{{commit}}"], cwd=repo, capture_output=True, text=True)
    if check.returncode or check.stdout.strip().lower() != revision:
        _fail("release revision is not present in the local Git checkout")
    ancestry = subprocess.run(["git", "merge-base", "--is-ancestor", revision, "HEAD"], cwd=repo, capture_output=True, text=True)
    if ancestry.returncode:
        _fail("release revision is not in the current local Git history")
    tags = subprocess.run(["git", "tag", "--list", "v*"], cwd=repo, capture_output=True, text=True)
    if tags.returncode:
        _fail("could not read local Git tags")
    target = tuple(map(int, version.split(".")))
    previous: tuple[int, int, int] | None = None
    previous_tag = ""
    for tag in tags.stdout.splitlines():
        match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag.strip())
        if match:
            candidate = tuple(map(int, match.groups()))
            if candidate < target and (previous is None or candidate > previous):
                previous, previous_tag = candidate, tag.strip()
    if previous_tag:
        ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", previous_tag, revision], cwd=repo, capture_output=True, text=True)
        if ancestor.returncode:
            _fail("previous release tag is not an ancestor of the release revision")
    rev_range = f"{previous_tag}..{revision}" if previous_tag else revision
    log = subprocess.run(["git", "log", "--first-parent", "--format=%H%x1f%s%x1e", rev_range], cwd=repo, capture_output=True, text=True)
    if log.returncode:
        _fail("could not read local Git history")
    entries: list[tuple[str, str]] = []
    for record in log.stdout.split("\x1e"):
        if "\x1f" not in record:
            continue
        commit, subject = record.strip().split("\x1f", 1)
        if re.fullmatch(r"[0-9a-f]{40}", commit):
            entries.append((commit, subject.strip()))
    if not entries:
        _fail("no Git history was found for the release revision")
    seen: set[str] = set()
    counts = {name: 0 for name in ("Features", "Fixes", "Other changes")}
    for _, subject in entries:
        pr_numbers = re.findall(r"(?:pull request|\bPR)\s*#?(\d+)|\(#(\d+)\)$", subject, re.I)
        key = "pr:" + next((a or b for a, b in pr_numbers), "") if pr_numbers else "text:" + re.sub(r"[^a-z0-9]+", " ", subject.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        prefix = re.match(r"([a-z]+)(?:\([^)]*\))?!?:", subject.lower())
        lowered = subject.lower()
        if prefix:
            category = CATEGORIES.get(prefix.group(1), "Other changes")
        elif re.search(r"\b(fix|bug|repair|restore|prevent)\b", lowered):
            category = "Fixes"
        elif re.search(r"\b(feature|support|add|introduce|tile|workspace)\b", lowered):
            category = "Features"
        else:
            category = "Other changes"
        counts[category] += 1
    return {name: count for name, count in counts.items() if count}


def _parse_notes(path: Path | None) -> dict[str, list[str]]:
    if path is None:
        return {}
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 32 * 1024:
        _fail("notes file is missing, a symlink, or too large")
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        _fail("notes file must use UTF-8 text")
    notes: dict[str, list[str]] = {}
    section: str | None = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"## (.+)", line.strip())
        if match:
            heading = match.group(1)
            if heading not in SECTIONS:
                _fail("notes file contains an unsupported section")
            section = heading
            notes.setdefault(section, [])
            continue
        if section is None or not line.startswith("- "):
            _fail("notes file may contain only approved section headings and bullet points")
        note = _text(line[2:], "release note", MAX_NOTE_CHARS)
        if re.search(r"[<>`\[\]{}]|\*\*|__", note):
            _fail("release note contains markup that is not allowed")
        notes[section].append(note)
    if not notes:
        _fail("notes file has no release sections")
    return notes


def _h(value: object) -> str:
    return html.escape(str(value), quote=True)


def _assets_url(version: str, name: str) -> str:
    return f"{REPO_URL}/releases/download/v{version}/{name}"


def _asset_label(name: str) -> tuple[str, str]:
    if name.endswith(".deb"):
        return "Linux XFCE", "Debian package"
    if name.endswith(".flatpak"):
        return "Bazzite", "Flatpak bundle"
    if name.endswith(".tar.gz"):
        return "Linux", "Portable archive"
    if name.endswith("-setup.exe"):
        return "Windows", "Installer"
    return "Windows", "Portable ZIP"


def _recommended(name: str) -> bool:
    return name.endswith((".deb", ".flatpak", "-setup.exe"))


def _short_date(value: str) -> str:
    return dt.date.fromisoformat(value).strftime("%B %d, %Y").replace(" 0", " ")


def _render_notes(notes: dict[str, list[str]], counts: dict[str, int]) -> str:
    parts: list[str] = []
    for heading in SECTIONS:
        items = notes.get(heading, [])
        if not items:
            continue
        parts.append(f'<section class="notes-card"><h2>{_h(heading)}</h2><ul>')
        parts.extend(f"<li>{_h(item)}</li>" for item in items)
        parts.append("</ul></section>")
    if counts:
        parts.append('<section class="notes-card"><h2>History at a glance</h2><ul>')
        parts.extend(f"<li>{_h(name)}: {count} deduplicated change{'s' if count != 1 else ''}.</li>" for name, count in counts.items())
        parts.append("</ul></section>")
    return "".join(parts)


def _release_page(release: dict, notes: dict[str, list[str]], counts: dict[str, int]) -> str:
    version, date = release["version"], release["date"]
    live_platforms = ", ".join(sorted(item["platform"] for item in release["live_tests"]))
    assets = []
    for file in release["files"]:
        platform, label = _asset_label(file["name"])
        recommended = '<span class="recommend-tag">Recommended</span>' if _recommended(file["name"]) else ""
        assets.append(f'<tr><td>{_h(platform)}</td><td><strong>{_h(label)}</strong> {recommended}<br><code>{_h(file["name"])}</code></td><td>{file["size"]:,} bytes<br><code>{_h(file["sha256"])}</code></td><td><a class="asset-download" href="{_h(_assets_url(version, file["name"]))}">Download</a></td></tr>')
    shots = []
    for shot in release["screenshots"]:
        local = "/".join(_h(piece) for piece in PurePosixPath(shot["path"]).parts)
        shots.append(f'<figure class="gallery-figure"><img src="{local}" alt="{_h(shot["alt"])}" width="{shot["width"]}" height="{shot["height"]}"><figcaption><strong>{_h(shot["caption"])}</strong><p>{_h(shot["scenario"])}</p><span>{_h(shot["platform"])}</span></figcaption></figure>')
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="Android Workspace {version} release notes and downloads."><title>Android Workspace {version} — Release notes</title><link rel="stylesheet" href="../../assets/site.css"></head>
<body><a class="skip-link" href="#main">Skip to content</a><header class="site-header wrap"><a class="brand" href="../../"><span class="brand-mark" aria-hidden="true">A</span><span>Android <b>Workspace</b></span></a><nav aria-label="Main navigation"><a href="../../#download">Download</a><a href="../../archive/">Archive</a><a href="../../atom.xml">Atom feed</a><a class="repo-link" href="{REPO_URL}">GitHub ↗</a></nav></header>
<main id="main" class="subpage wrap"><p class="subpage-kicker">Release journal · {version}</p><h1>Make room<br><em>for the work.</em></h1><p class="sublede">Android Workspace {version} brings a more considered way to view Android screens, organize terminal panes, and keep useful controls close at hand.</p>
<div class="release-summary"><div class="summary-cell"><span>Version</span><strong>{version}</strong></div><div class="summary-cell"><span>Published</span><strong>{_h(_short_date(date))}</strong></div><div class="summary-cell"><span>Live validation</span><strong>Summary recorded for {_h(live_platforms)}</strong></div></div>
<div class="notes-grid">{_render_notes(notes, counts)}</div>
<section class="gallery-section"><h2>A closer look</h2><p class="sublede">Synthetic test images show the interface with fictional example content.</p><div class="gallery-page-grid">{''.join(shots)}</div></section>
<section class="release-assets"><h2>Downloads</h2><p class="sublede">Choose one of the five release formats. Verify the listed SHA-256 digest after download.</p><table class="asset-table"><thead><tr><th>Platform</th><th>Format</th><th>Size · SHA-256</th><th></th></tr></thead><tbody>{''.join(assets)}</tbody></table></section>
<a class="back-link" href="../../">← Back to the release journal</a></main>
<footer class="site-footer wrap"><a class="brand" href="../../"><span class="brand-mark" aria-hidden="true">A</span><span>Android <b>Workspace</b></span></a><p>Thoughtful tools for working across Android screens.</p><div class="footer-links"><a href="../../atom.xml">Atom updates</a><a href="{REPO_URL}">Project on GitHub ↗</a></div><small>{_h(_short_date(date))}</small></footer></body></html>'''


def _archive_page(releases: list[dict]) -> str:
    rows = "".join(f'<li><time datetime="{_h(item["date"])}">{_h(item["date"])}</time><strong>Android Workspace {_h(item["version"])}</strong><a href="../releases/{_h(item["version"])}/">Release notes ↗</a></li>' for item in releases)
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Previous versions — Android Workspace</title><link rel="stylesheet" href="../assets/site.css"></head><body><a class="skip-link" href="#main">Skip to content</a><header class="site-header wrap"><a class="brand" href="../"><span class="brand-mark" aria-hidden="true">A</span><span>Android <b>Workspace</b></span></a><nav aria-label="Main navigation"><a href="../#download">Download</a><a href="../atom.xml">Atom feed</a><a class="repo-link" href="{REPO_URL}">GitHub ↗</a></nav></header><main id="main" class="subpage archive-page wrap"><p class="subpage-kicker">Release archive</p><h1>Previous<br><em>versions.</em></h1><p class="sublede">Permanent notes and downloads for every published version.</p><h2>All releases</h2><ol class="archive-list">{rows or '<li><strong>The first release page will appear here after publication.</strong></li>'}</ol><a class="back-link" href="../">← Back to the release journal</a></main><footer class="site-footer wrap"><a class="brand" href="../"><span class="brand-mark" aria-hidden="true">A</span><span>Android <b>Workspace</b></span></a><p>Thoughtful tools for working across Android screens.</p><div class="footer-links"><a href="../atom.xml">Atom updates</a><a href="{REPO_URL}">Project on GitHub ↗</a></div><small>Android Workspace</small></footer></body></html>'''


def _home_page(template: str, release: dict) -> str:
    meta = f"VERSION {release['version']}  ·  {release['date']}  ·  5 verified formats"
    rows = []
    for file in release["files"]:
        platform, label = _asset_label(file["name"])
        size = f"{file['size'] / 1024 ** 3:.2f} GB" if file["size"] >= 1024 ** 3 else f"{file['size'] / 1024 ** 2:.1f} MB"
        recommended = '<span class="recommend-tag">Recommended</span>' if _recommended(file["name"]) else ""
        rows.append(f'<article class="download-row"><span class="download-platform">{_h(platform)}</span><span class="download-format">{_h(label)} {recommended}</span><span class="download-integrity"><span>{size}</span><code title="SHA-256 {_h(file["sha256"])}">SHA-256 {_h(file["sha256"])}</code></span><a class="download-button" aria-label="Download {_h(label)} for {_h(platform)}" href="{_h(_assets_url(release["version"], file["name"]))}">↓</a></article>')
    teaser = []
    for shot in release["screenshots"][:3]:
        name = PurePosixPath(shot["path"]).name
        src = f"releases/{release['version']}/gallery/{_h(name)}"
        teaser.append(f'<figure class="gallery-teaser"><img src="{src}" alt="{_h(shot["alt"])}" width="{shot["width"]}" height="{shot["height"]}"><figcaption><strong>{_h(shot["caption"])}</strong><span>{_h(shot["platform"])}</span></figcaption></figure>')
    story = f'<div id="latest-story" class="story-card"><div class="gallery-teasers">{"".join(teaser)}</div><div class="story-cta"><span>Android Workspace {release["version"]} · synthetic test gallery</span><a class="text-link" href="releases/{release["version"]}/">View the full gallery and release notes ↗</a></div></div>'
    return (template.replace("LATEST_RELEASE_META", _h(meta))
            .replace("LATEST_DOWNLOADS", "".join(rows))
            .replace("LATEST_STORY", story)
            .replace("LATEST_RELEASE_PAGE", release["version"]))


def _feed(releases: list[dict]) -> str:
    ET.register_namespace("", "http://www.w3.org/2005/Atom")
    atom = "http://www.w3.org/2005/Atom"
    feed = ET.Element(f"{{{atom}}}feed")
    ET.SubElement(feed, f"{{{atom}}}id").text = REPO_URL + "/releases/"
    ET.SubElement(feed, f"{{{atom}}}title").text = "Android Workspace release journal"
    ET.SubElement(feed, f"{{{atom}}}updated").text = (releases[0]["date"] + "T00:00:00Z") if releases else "2026-01-01T00:00:00Z"
    ET.SubElement(feed, f"{{{atom}}}link", {"href": "https://newdarwindev.github.io/android-workspace/", "rel": "alternate", "type": "text/html"})
    ET.SubElement(feed, f"{{{atom}}}link", {"href": "https://newdarwindev.github.io/android-workspace/atom.xml", "rel": "self", "type": "application/atom+xml"})
    for release in releases:
        entry = ET.SubElement(feed, f"{{{atom}}}entry")
        page_url = f"https://newdarwindev.github.io/android-workspace/releases/{release['version']}/"
        ET.SubElement(entry, f"{{{atom}}}id").text = page_url
        ET.SubElement(entry, f"{{{atom}}}title").text = f"Android Workspace {release['version']}"
        ET.SubElement(entry, f"{{{atom}}}updated").text = release["date"] + "T00:00:00Z"
        ET.SubElement(entry, f"{{{atom}}}link", {"href": page_url, "rel": "alternate", "type": "text/html"})
        ET.SubElement(entry, f"{{{atom}}}summary").text = "Release notes, synthetic gallery, and verified downloads."
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(feed, encoding="unicode")


def _load_previous(previous: Path | None) -> list[dict]:
    if previous is None:
        return []
    if not previous.is_dir() or previous.is_symlink():
        _fail("previous site must be an existing directory")
    previous_releases = previous / "releases"
    if not previous_releases.is_dir() or previous_releases.is_symlink():
        _fail("previous site releases directory is missing or a symlink")
    index = previous / "releases.json"
    if not index.is_file() or index.is_symlink() or index.stat().st_size > MAX_RELEASE_JSON * 8:
        _fail("previous site has no safe releases.json index")
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        _fail("previous site releases.json is invalid")
    if not isinstance(data, dict) or not isinstance(data.get("releases"), list):
        _fail("previous site releases.json has the wrong structure")
    out = []
    for item in data["releases"]:
        if not isinstance(item, dict) or not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", str(item.get("version", ""))):
            _fail("previous site contains an invalid version")
        version = item["version"]
        try:
            parsed_date = dt.date.fromisoformat(item["date"])
        except (KeyError, TypeError, ValueError):
            _fail("previous site contains an invalid date")
        if parsed_date.isoformat() != item["date"]:
            _fail("previous site date must use YYYY-MM-DD form")
        expected = {f"android-workspace-{version}-{suffix}" for suffix in ASSET_SUFFIXES}
        old_files = item.get("files")
        if not isinstance(old_files, list) or len(old_files) != len(expected):
            _fail("previous site contains an invalid asset list")
        old_names = []
        for file in old_files:
            if not isinstance(file, dict) or not isinstance(file.get("name"), str):
                _fail("previous site contains invalid asset metadata")
            old_names.append(file["name"])
            if not re.fullmatch(r"[0-9a-f]{64}", str(file.get("sha256", ""))) or isinstance(file.get("size"), bool) or not isinstance(file.get("size"), int) or file["size"] <= 0:
                _fail("previous site contains invalid asset metadata")
        if set(old_names) != expected:
            _fail("previous site contains an invalid asset list")
        shots = item.get("screenshots")
        if not isinstance(shots, list) or not shots:
            _fail("previous site contains no gallery metadata")
        for shot in shots:
            if not isinstance(shot, dict) or not isinstance(shot.get("path"), str) or not re.fullmatch(r"gallery/[A-Za-z0-9._-]+\.png", shot["path"]):
                _fail("previous site contains an invalid gallery path")
            if not isinstance(shot.get("platform"), str) or shot["platform"] not in SCREENSHOT_PLATFORMS:
                _fail("previous site contains a non-generic platform label")
            for key in ("scenario", "caption", "alt"):
                _text(shot.get(key), f"previous screenshot {key}", 220)
            if not all(isinstance(shot.get(key), int) and 1 <= shot[key] <= MAX_SCREENSHOT_DIMENSION for key in ("width", "height")):
                _fail("previous site contains invalid screenshot dimensions")
        page_dir = previous_releases / version
        if not page_dir.is_dir() or page_dir.is_symlink() or not (page_dir / "index.html").is_file() or (page_dir / "index.html").is_symlink():
            _fail("previous site is missing a permanent version page")
        for shot in shots:
            old_image = _safe_relative_file(page_dir, shot["path"], "previous gallery path")
            if _png_dimensions(old_image) != (shot["width"], shot["height"]):
                _fail("previous gallery dimensions do not match the index")
        for directory, subdirs, files_in_dir in os.walk(page_dir, followlinks=False):
            base = Path(directory)
            for name in subdirs + files_in_dir:
                candidate = base / name
                if candidate.is_symlink() or not (candidate.is_dir() or candidate.is_file()):
                    _fail("previous site version page contains a link or special file")
                if candidate.is_file() and candidate.stat().st_size > MAX_SCREENSHOT_BYTES:
                    _fail("previous site version page contains an oversized file")
        out.append(item)
    return out


def build_site(release_dir: Path, output: Path, previous_site: Path | None = None, notes_file: Path | None = None, repo: Path | None = None) -> dict:
    release = validate_release(release_dir)
    repo = (repo or Path(__file__).resolve().parents[1]).resolve()
    if notes_file is None:
        candidate_notes = repo / "docs" / "releases" / f"{release['version']}.md"
        notes_file = candidate_notes if candidate_notes.is_file() else None
    notes = _parse_notes(notes_file)
    if release["version"] == "1.0.0" and not notes.get("Migration"):
        _fail("the 1.0.0 release notes must include migration guidance")
    counts = _git_history(repo, release["revision"], release["version"])
    old_releases = _load_previous(previous_site)
    releases = [release] + [item for item in old_releases if item.get("version") != release["version"]]
    releases.sort(key=lambda item: tuple(map(int, item["version"].split("."))), reverse=True)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if not output.is_dir():
        _fail("output must be a directory")
    template_dir = repo / "site"
    template = template_dir / "index.html"
    assets_dir = template_dir / "assets"
    if not template.is_file() or not assets_dir.is_dir():
        _fail("site template and assets are missing from the repository")
    if output == template_dir.resolve():
        _fail("output must be separate from the source site directory")
    _ensure_output_dir(output / "assets", output)
    _check_output_file(output / "index.html")
    shutil.copyfile(template, output / "index.html")
    shutil.copytree(assets_dir, output / "assets", dirs_exist_ok=True)

    # Preserve old version pages, but do not copy a site's arbitrary top-level files.
    _ensure_output_dir(output / "releases", output)
    if previous_site:
        for item in old_releases:
            version = item["version"]
            source = previous_site.resolve() / "releases" / version
            target = output / "releases" / version
            if target.is_symlink():
                _fail("previous release destination may not be a symlink")
            if source.is_dir() and not source.is_symlink() and version != release["version"] and not target.exists():
                shutil.copytree(source, target, symlinks=False)

    version_dir = output / "releases" / release["version"]
    _ensure_output_dir(version_dir, output)
    gallery_dir = version_dir / "gallery"
    _ensure_output_dir(gallery_dir, output)
    for shot in release["screenshots"]:
        source = _safe_relative_file(release_dir.resolve(), shot["path"], "screenshot path")
        dest = gallery_dir / PurePosixPath(shot["path"]).name
        if dest.exists() and dest.is_symlink():
            _fail("output screenshot destination is a symlink")
        shutil.copyfile(source, dest)
        shot["site_path"] = f"releases/{release['version']}/gallery/{dest.name}"
    # Release pages refer to the screenshot paths in the generated gallery.
    for shot in release["screenshots"]:
        shot["path"] = "gallery/" + PurePosixPath(shot["path"]).name
    page = _release_page(release, notes, counts)
    _check_output_file(version_dir / "index.html")
    (version_dir / "index.html").write_text(page, encoding="utf-8")
    _ensure_output_dir(output / "archive", output)
    _check_output_file(output / "archive" / "index.html")
    (output / "archive" / "index.html").write_text(_archive_page(releases), encoding="utf-8")
    _check_output_file(output / "index.html")
    (output / "index.html").write_text(_home_page(template.read_text(encoding="utf-8"), release), encoding="utf-8")
    public_releases = [{"version": item["version"], "date": item["date"], "files": item.get("files", []), "screenshots": item.get("screenshots", [])} for item in releases]
    _check_output_file(output / "releases.json")
    _check_output_file(output / "atom.xml")
    (output / "releases.json").write_text(json.dumps({"schema": 1, "releases": public_releases}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "atom.xml").write_text(_feed(releases), encoding="utf-8")
    return {"version": release["version"], "changes": counts, "files": len(release["files"]), "screenshots": len(release["screenshots"]), "live_platforms": len(release["live_tests"])}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", required=True, type=Path, help="validated public release summary and synthetic screenshots")
    parser.add_argument("--output", required=True, type=Path, help="GitHub Pages output directory")
    parser.add_argument("--previous-site", type=Path, help="previous generated site whose version pages should remain available")
    parser.add_argument("--notes-file", type=Path, help="curated public release notes in the restricted Markdown format")
    args = parser.parse_args(argv)
    try:
        summary = build_site(args.release_dir, args.output, args.previous_site, args.notes_file)
    except (OSError, ReleaseError, subprocess.SubprocessError) as exc:
        print(f"site_release: {exc}", file=sys.stderr)
        return 2
    print(f"Built Android Workspace {summary['version']}: {summary['files']} download links, {summary['screenshots']} synthetic screenshots, {summary['live_platforms']} platform summaries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
