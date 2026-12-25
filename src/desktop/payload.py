"""Compare installed package bytes with the runtime inventory, without host identifiers."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re

from . import __version__


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def installed(root=None):
    directory = (root or Path(__file__).resolve().parents[2]).resolve(strict=True)
    manifest = directory / "components.json"
    if not manifest.exists():
        return {}
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 12_000_000:
        raise ValueError("Unexpected installation inventory")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    revision = data.get("revision")
    if (data.get("schema_version") != 1 or data.get("version") != __version__
            or data.get("target") != ("windows" if os.name == "nt" else "linux")
            or data.get("architecture") != "x86_64"
            or (revision is not None and not re.fullmatch("[0-9a-f]{40}", revision))):
        raise ValueError("Incompatible installation metadata")
    entries = data.get("files")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 50000:
        raise ValueError("Expected an installation inventory")
    seen = set()
    for entry in entries:
        name = entry["path"]
        path = PurePosixPath(name)
        if (path.is_absolute() or not path.parts or name != path.as_posix()
                or ".." in path.parts or "\\" in name or ":" in name or name.casefold() in seen):
            raise ValueError("Invalid installation inventory entry")
        seen.add(name.casefold())
        target = directory / path
        if (target.is_symlink() or not target.is_file() or directory not in target.resolve().parents
                or entry["size"] != target.stat().st_size or entry["sha256"] != digest(target)):
            raise ValueError("A packaged component has changed")
    return {"revision": revision, "manifest_sha256": digest(manifest),
            "target": data["target"], "files_checked": len(entries)}
