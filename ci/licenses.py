#!/usr/bin/env python3
"""Collect licenses from the exact Go toolchain and modules used for the build."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess

SOURCE = Path(__file__).resolve().parents[1] / "src/usbssh"


def go(*args):
    return subprocess.check_output(["go", *args], cwd=SOURCE, text=True).strip()


def collect(cache: Path, helpers: Path):
    out = helpers / "licenses"
    for folder in ("usbssh", "qt", "scrcpy"):
        (out / folder).mkdir(parents=True, exist_ok=True)
    source = cache / "scrcpy-license.txt"
    if hashlib.sha256(source.read_bytes()).hexdigest() != "5e6597827749877cca06765747bf29ed9205ed5021c6aec1ad42373711bcda05":
        raise ValueError("Expected the license from scrcpy v3.3.4")
    shutil.copyfile(source, out / "scrcpy/COPYING")
    shutil.copyfile("/usr/share/common-licenses/GPL-3", out / "qt/GPL-3.0.txt")
    shutil.copyfile(Path(go("env", "GOROOT")) / "LICENSE", out / "usbssh/go-LICENSE.txt")
    go("mod", "verify")
    modules = set(go("list", "-mod=readonly", "-deps", "-f",
                     "{{with .Module}}{{if not .Main}}{{.Path}} {{.Version}} {{.Dir}}{{end}}{{end}}",
                     "./...").splitlines()) - {""}
    declared = set(re.findall(r"^\s*([\w./-]+) (v[\w.+-]+)", (SOURCE / "go.mod").read_text(), re.M))
    selected = set()
    for line in sorted(modules):
        name, version, folder = line.split(" ", 2)
        pair = (name, version)
        if pair not in declared:
            raise ValueError("Undeclared Go component")
        selected.add(pair)
        license_file = Path(folder) / "LICENSE"
        if not license_file.is_file() or license_file.is_symlink():
            raise ValueError("Missing module license")
        shutil.copyfile(license_file, out / "usbssh" / (name.replace("/", "-") + "-LICENSE.txt"))
    # Double-check indirect parts of the graph that the build host alone may omit.
    # For example x/sys is selected on some Android architectures but not linux/amd64.
    cache_root = Path(go("env", "GOMODCACHE")).resolve()
    for name, version in sorted(declared - selected):
        if not re.fullmatch("[a-z0-9./-]+", name) or ".." in name:
            raise ValueError("Unsupported Go module path")
        folder = (cache_root / (name + "@" + version)).resolve(strict=True)
        if cache_root not in folder.parents or (folder / "LICENSE").is_symlink():
            raise ValueError("Unexpected Go cache layout")
        shutil.copyfile(folder / "LICENSE", out / "usbssh" / (name.replace("/", "-") + "-LICENSE.txt"))
        selected.add((name, version))
    (out / "usbssh/versions.txt").write_text("\n".join(
        [go("version"), *(a + " " + b for a, b in sorted(selected))]) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("helpers", type=Path)
    args = parser.parse_args()
    collect(args.cache, args.helpers)
