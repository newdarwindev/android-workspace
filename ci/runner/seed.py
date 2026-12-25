#!/usr/bin/env python3
"""Prepare a minimal, credential-free Docker context from pinned local archives."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ci import materials
from ci.contracts import require, safe_file


def proxy_files(sums, download, output):
    commits = set()
    mods = set()
    for line in sums.read_text(encoding="ascii").splitlines():
        name, version, recorded = line.split()
        require(re.fullmatch(r"[a-z0-9.-]+(?:/[a-z0-9_-]+)+", name) and ".." not in name,
                "Unsupported module path")
        require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9-]+)?(?:/go.mod)?", version)
                and re.fullmatch(r"h1:[a-zA-Z0-9+/]{43}=", recorded), "Unsupported module checksum")
        if version.endswith("/go.mod"):
            mods.add((name, version.removesuffix("/go.mod")))
        else:
            commits.add((name, version))
    require(commits and mods == commits, "Every Go archive needs a matching module checksum")
    for name, version in sorted(commits):
        relative = Path(name) / "@v"
        target = output / relative
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        for suffix in (".mod", ".zip"):
            source = download / relative / (version + suffix)
            require(download.resolve() in source.resolve(strict=True).parents, "Outside module cache")
            shutil.copyfile(safe_file(source), target / source.name)
        (target / (version + ".info")).write_text(json.dumps({"Version": version}), encoding="ascii")
    return len(commits)


def prepare(cache, modcache, out):
    materials.obtain(cache, False)
    out.mkdir(parents=False, exist_ok=False, mode=0o700)
    for name in materials.inputs():
        target = out / "cache" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        source = cache / name
        require(cache.resolve() in source.resolve(strict=True).parents, "Outside archive cache")
        shutil.copyfile(safe_file(source), target)
    materials.obtain(out / "cache", False)
    for name in ("Seedfile", "start.sh", "relay.py"):
        shutil.copyfile(ROOT / "ci/runner" / name, out / name)
    src = ROOT / "src/usbssh"
    for name in ("go.mod", "go.sum"):
        shutil.copyfile(src / name, out / name)
    count = proxy_files(out / "go.sum", modcache / "cache/download", out / "go-proxy")
    print(f"Staged {len(materials.inputs())} pinned archives and {count} locked modules")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("modcache", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.cache, args.modcache, args.output)
