#!/usr/bin/env python3
"""Fill an offline dependency cache, or check it before running an isolated job."""
from __future__ import annotations

import argparse
import concurrent.futures
from pathlib import Path
import re
import shutil
import sys
import tarfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging/runtime"))
import stage

GO = "go1.27.5.linux-amd64.tar.gz"
FFMPEG = "ffmpeg-9.1.tar.xz"
SCRCPY = "scrcpy-server-v3.3.4"
FIXED = {
    "PSF-3.12.12.txt": ("https://raw.githubusercontent.com/python/cpython/v3.12.12/LICENSE",
                         "3b2f81fe21d181c499c59a256c8e1968455d6689d269aa85373bfb6af41da3bf"),
    "scrcpy-license.txt": ("https://raw.githubusercontent.com/Genymobile/scrcpy/v3.3.4/LICENSE",
                            "5e6597827749877cca06765747bf29ed9205ed5021c6aec1ad42373711bcda05"),
    GO: ("https://go.dev/dl/" + GO, "174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91"),
    FFMPEG: ("https://ffmpeg.org/releases/" + FFMPEG,
             "1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433"),
    SCRCPY: ("https://github.com/Genymobile/scrcpy/releases/download/v3.3.4/" + SCRCPY,
             "8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e"),
}


def inputs():
    files = dict(FIXED)
    for target in ("linux", "windows"):
        entries = stage.wheel_lock(target)
        stage.validate_wheel_lock(target, entries)
        for pkg in entries:
            name = pkg["filename"]
            if (not re.fullmatch("[a-zA-Z0-9_.+-]+", name) or not pkg["url"].endswith("/" + name)
                    or not re.fullmatch("[a-f0-9]{64}", pkg["sha256"])):
                raise ValueError("Invalid wheel record")
            files["runtime/" + name] = (pkg["url"], pkg["sha256"])
    unix = stage.LINUX_PYTHON
    files["runtime/" + unix["filename"]] = (unix["url"], unix["sha256"])
    files["runtime/" + stage.WINDOWS_PYTHON_URL.split("/")[-1]] = (
        stage.WINDOWS_PYTHON_URL, stage.WINDOWS_PYTHON_SHA256)
    return files


def obtain(folder: Path, online: bool):
    def fetch(record):
        name, (url, wanted) = record
        target = folder / name
        if target.is_symlink():
            raise ValueError("Refusing cached symbolic link")
        if target.is_file() and stage.sha256(target) == wanted:
            return
        if not online:
            raise ValueError("Missing or mismatched build input " + name)
        for attempt in range(4):
            try:
                stage.fetch(url, target, wanted)
                return
            except OSError:
                if attempt >= 3:
                    raise
                time.sleep(2 ** attempt)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, inputs().items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--extract-go", type=Path)
    parser.add_argument("--export", type=Path, help="create a clean allowlisted cache in a new directory")
    args = parser.parse_args()
    folder = args.cache.resolve()
    obtain(folder, args.fetch)
    if args.extract_go:
        out = args.extract_go.resolve()
        out.mkdir(parents=True, exist_ok=False)
        with tarfile.open(folder / GO, "r:gz") as tar:
            tar.extractall(out, filter="data")
    if args.export:
        out = args.export.resolve()
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name in inputs():
            dest = out / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / name, dest)
        obtain(out, False)
    print(f"Verified {len(inputs())} pinned component archives")


if __name__ == "__main__":
    main()
