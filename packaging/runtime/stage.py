#!/usr/bin/env python3
"""Create a relocatable x86_64 Android Workspace runtime payload."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[2]
LINUX_PYTHON = {
    "url": "https://github.com/astral-sh/python-build-standalone/releases/download/20251028/cpython-3.12.12%2B20251028-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
    "sha256": "d136b7168603620bf82fd2ec0fcaed2a5853551aae66f8023b3ae32b435683f2",
    "filename": "cpython-3.12.12+20251028-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
}
# Windows embeddable CPython is pinned to the official python.org release. Its
# hash is checked against the release's JSON manifest before use.
WINDOWS_PYTHON_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
WINDOWS_PYTHON_VERSION = "3.12.10"
# SHA-256 published on the python.org release file listing.
WINDOWS_PYTHON_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fetch(url: str, destination: Path, expected: str) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and sha256(destination) == expected:
        return destination
    tmp = destination.with_name(destination.name + ".partial")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "android-workspace-runtime/1"})
        with urllib.request.urlopen(request, timeout=90) as response, tmp.open("wb") as out:
            shutil.copyfileobj(response, out)
        actual = sha256(tmp)
        if actual != expected:
            raise ValueError(f"SHA-256 mismatch for {url}: {actual}")
        os.replace(tmp, destination)
    finally:
        tmp.unlink(missing_ok=True)
    return destination


def wheel_lock(target: str) -> list[dict[str, str]]:
    """Return pinned, target-specific PyPI wheel URLs and SHA-256 hashes."""
    data = json.loads((Path(__file__).with_name("wheels.lock.json")).read_text())
    return data[target]


def validate_wheel_lock(target: str, records: list[dict[str, str]]) -> None:
    required = {"pyside6_essentials", "shiboken6", "pyte", "wcwidth", "paramiko", "bcrypt", "cryptography", "pynacl", "cffi", "pycparser", "invoke"}
    got = {record["name"].lower().replace("-", "_") for record in records}
    if got != required:
        raise ValueError(f"wheel lock for {target} must contain exactly {sorted(required)}")
    for record in records:
        if not record["url"].startswith("https://files.pythonhosted.org/") or len(record["sha256"]) != 64:
            raise ValueError("invalid wheel lock URL or SHA-256")


def download_wheels(target: str, cache: Path) -> list[Path]:
    records = wheel_lock(target)
    validate_wheel_lock(target, records)
    result = []
    for record in records:
        filename = record["url"].rsplit("/", 1)[-1]
        result.append(fetch(record["url"], cache / filename, record["sha256"]))
    return result


def extract_wheel(wheel: Path, site: Path) -> None:
    # Wheels in the lock are purelib/platlib-only. Reject path traversal and
    # unsupported .data schemes instead of silently installing elsewhere.
    with zipfile.ZipFile(wheel) as archive:
        for info in archive.infolist():
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"unsafe wheel member: {info.filename}")
            if ".data" in path.parts:
                raise ValueError(f"unexpected wheel .data member: {info.filename}")
            if not info.is_dir():
                dest = site.joinpath(*path.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(archive.read(info))


def install_python(target: str, cache: Path, python_dir: Path) -> None:
    if target == "linux":
        archive = fetch(LINUX_PYTHON["url"], cache / LINUX_PYTHON["filename"], LINUX_PYTHON["sha256"])
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                p = PurePosixPath(member.name)
                if p.is_absolute() or ".." in p.parts:
                    raise ValueError(f"unsafe Python archive member: {member.name}")
            if sys.version_info >= (3, 12):
                tar.extractall(python_dir, members=members, filter="data")
            else:
                tar.extractall(python_dir, members=members)
        candidates = [python_dir / "python" / "bin", python_dir / "bin"]
        bindir = next((p for p in candidates if (p / "python3.12").exists()), None)
        if bindir is None:
            raise ValueError("standalone Python archive has no python3.12 executable")
        inner = python_dir / "python"
        if inner.is_dir():
            for child in list(inner.iterdir()):
                dest = python_dir / child.name
                if dest.exists():
                    raise ValueError(f"unexpected Python archive layout collision: {child.name}")
                shutil.move(str(child), str(dest))
            inner.rmdir()
        # Keep one relocatable interpreter and the runtime. The standalone
        # distribution also ships many development symlinks and console aliases.
        for subtree in ("include", "share/man", "share/terminfo", "lib/pkgconfig",
                        "lib/python3.12/ensurepip", "lib/python3.12/idlelib",
                        "lib/python3.12/tkinter", "lib/python3.12/turtledemo",
                        "lib/python3.12/site-packages"):
            path = python_dir / subtree
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
        for item in (python_dir / "bin").iterdir():
            if item.name != "python3.12":
                item.unlink()
        for link in list(python_dir.rglob("*")):
            if not link.is_symlink():
                continue
            dst = link.resolve(strict=True)
            if not dst.is_file() or not dst.is_relative_to(python_dir):
                raise ValueError("Unexpected symlink in the standalone Python runtime")
            link.unlink()
            if link.name != "libpython3.12.so":
                shutil.copy2(dst, link)
        # The install-only archive omits the top-level PSF license.
        source = cache.parent / "PSF-3.12.12.txt"
        if sha256(source) != "3b2f81fe21d181c499c59a256c8e1968455d6689d269aa85373bfb6af41da3bf":
            raise ValueError("Mismatched Python license")
        shutil.copyfile(source, python_dir / "LICENSE.txt")
        return
    archive = fetch(WINDOWS_PYTHON_URL, cache / Path(WINDOWS_PYTHON_URL).name, WINDOWS_PYTHON_SHA256)
    python_dir.mkdir(parents=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            p = PurePosixPath(info.filename)
            if p.is_absolute() or ".." in p.parts:
                raise ValueError(f"unsafe Python archive member: {info.filename}")
            if not info.is_dir():
                dest = python_dir.joinpath(*p.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(info))
    pth = python_dir / "python312._pth"
    pth.write_text("python312.zip\n.\n../app\nLib/site-packages\nimport site\n", encoding="utf-8")


def verify_sources(source: Path, staged: Path) -> None:
    scripts = sorted(p.relative_to(source) for p in source.rglob("*.py")
                     if "tests" not in p.relative_to(source).parts and not p.name.startswith("test_"))
    copied = sorted(p.relative_to(staged) for p in staged.rglob("*.py"))
    if not scripts or scripts != copied:
        raise ValueError("Staged Python source inventory is incomplete")
    for relative in scripts:
        original = source / relative
        duplicate = staged / relative
        if original.is_symlink() or duplicate.is_symlink() or sha256(original) != sha256(duplicate):
            raise ValueError("Staged Python source differs from the checkout")
        try:
            compile(duplicate.read_bytes(), str(relative), "exec")
        except (ValueError, SyntaxError) as err:
            raise ValueError("Invalid Python source in " + str(relative)) from err


def stage_source(payload: Path) -> None:
    app = payload / "app"
    app.mkdir(parents=True)
    source_ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "tests", "test_*")
    shutil.copytree(ROOT / "src" / "desktop", app / "desktop", ignore=source_ignore)
    shutil.copytree(ROOT / "src" / "android_workspace", app / "android_workspace", ignore=source_ignore)
    for package in ("desktop", "android_workspace"):
        verify_sources(ROOT / "src" / package, app / package)


def copy_helpers(payload: Path, helper_dir: Path, server: Path) -> None:
    helpers = payload / "helpers"
    helpers.mkdir()
    for arch in ("arm", "arm64", "386", "amd64", "riscv64"):
        source = helper_dir / f"usbssh-{arch}"
        if not source.is_file():
            raise ValueError(f"missing Android helper: {source}")
        shutil.copy2(source, helpers / source.name)
    if not server.is_file():
        raise ValueError(f"missing scrcpy server: {server}")
    shutil.copy2(server, helpers / "scrcpy-server")
    license_root = helper_dir / "licenses"
    required = (
        license_root / "scrcpy" / "COPYING",
        license_root / "qt" / "GPL-3.0.txt",
    )
    for source in required:
        if not source.is_file() or source.is_symlink():
            raise ValueError(f"missing required helper license: {source}")
    apache_text = (license_root / "scrcpy" / "COPYING").read_text(encoding="utf-8", errors="replace")
    if "Apache License" not in apache_text or "Version 2.0" not in apache_text:
        raise ValueError("scrcpy COPYING must contain the complete Apache-2.0 text")
    gpl_text = (license_root / "qt" / "GPL-3.0.txt").read_text(encoding="utf-8", errors="replace")
    if "GNU GENERAL PUBLIC LICENSE" not in gpl_text or "Version 3" not in gpl_text:
        raise ValueError("Qt GPL-3.0.txt must contain the complete GPL-3.0 text")
    usbssh = license_root / "usbssh"
    usbssh_files = list(usbssh.rglob("*")) if usbssh.is_dir() and not usbssh.is_symlink() else []
    if len([p for p in usbssh_files if p.is_file() and not p.is_symlink()]) < 5:
        raise ValueError(f"missing Go module license bundle: {usbssh}")
    destination = payload / "licenses" / "helpers"
    for source in sorted(license_root.rglob("*")):
        if source.is_symlink():
            raise ValueError(f"helper license tree contains a symbolic link: {source}")
        if source.is_dir():
            continue
        if not source.is_file():
            raise ValueError(f"helper license tree contains an unsupported file: {source}")
        relative = source.relative_to(license_root)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def copy_decoder(payload: Path, decoder_dir: Path, target: str) -> None:
    decoder_dir = decoder_dir.resolve(strict=True)
    if not decoder_dir.is_dir():
        raise ValueError("decoder directory must be a directory")
    suffix = ".dll" if target == "windows" else ".so"
    dest = payload / "decoder"
    dest.mkdir()
    found_binary = False
    found_license = False
    for source in sorted(decoder_dir.rglob("*")):
        if source.is_symlink():
            raise ValueError(f"decoder directory contains a symbolic link: {source}")
        if source.is_dir():
            continue
        if not source.is_file():
            raise ValueError(f"decoder directory contains an unsupported file: {source}")
        name = source.name.lower()
        is_binary = name.endswith(suffix) or (suffix == ".so" and ".so." in name)
        if is_binary and target == "linux":
            # Reject a host-built decoder that would fail to load inside the Flatpak.
            versions = re.findall(rb"GLIBC_(\d+)\.(\d+)(?:\.\d+)?\x00", source.read_bytes())
            if any((int(major), int(minor)) > (2, 39) for major, minor in versions):
                raise ValueError("Rebuild the video decoder on the glibc 2.39 release image")
        is_license = name.startswith(("license", "copying", "notice", "patents"))
        if not is_binary and not is_license and name not in {"ffmpeg-credits", "ffmpeg-license.md", "build-metadata.txt"}:
            raise ValueError(f"decoder directory contains an unexpected file: {source}")
        relative = source.relative_to(decoder_dir)
        target_path = dest / relative
        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target_path)
        found_binary |= is_binary
        found_license |= is_license
    if not found_binary or not found_license:
        raise ValueError("decoder directory must contain a target shared library and license notice")


def write_linux_launcher(payload: Path) -> None:
    path = payload / "bin" / "android-workspace"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nHERE=$(CDPATH= cd -- \"$(dirname -- \"$0\")/..\" && pwd)\nunset PYTHONHOME PYTHONINSPECT PYTHONSTARTUP\nexport PYTHONPATH=\"$HERE/app\" PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1\nexec \"$HERE/python/bin/python3.12\" -B -m desktop \"$@\"\n", encoding="utf-8")
    path.chmod(0o755)


def win_launcher_source() -> str:
    return r'''#ifndef UNICODE
#define UNICODE
#endif
#define _UNICODE
#include <windows.h>
#include <wchar.h>
#include <stdlib.h>
int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR cmd, int show) {
    wchar_t exe[MAX_PATH], root[MAX_PATH], command[32768];
    DWORD n = GetModuleFileNameW(NULL, exe, MAX_PATH);
    if (!n || n >= MAX_PATH) return 2;
    wcscpy(root, exe);
    wchar_t *slash = wcsrchr(root, L'\\'); if (!slash) return 2; *slash = 0;
    wchar_t *args = GetCommandLineW();
    if (*args == L'"') { ++args; while (*args && *args != L'"') ++args; if (*args) ++args; }
    else { while (*args && *args != L' ' && *args != L'\t') ++args; }
    while (*args == L' ' || *args == L'\t') ++args;
    int ncmd = _snwprintf(command, 32768, L"\"%ls\\python\\python.exe\" -B -m desktop %ls", root, args);
    if (ncmd < 0 || ncmd >= 32768) return 2;
    STARTUPINFOW si = { sizeof(si) }; PROCESS_INFORMATION pi = {0};
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, root, &si, &pi)) {
        wchar_t msg[512]; _snwprintf(msg, 512, L"Could not start the Android Workspace runtime (error %lu).", GetLastError());
        MessageBoxW(NULL, msg, L"Android Workspace", MB_OK | MB_ICONERROR); return 2;
    }
    WaitForSingleObject(pi.hProcess, INFINITE); DWORD code = 1; GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess); return (int)code;
}
'''


def write_windows_launcher(payload: Path) -> None:
    compiler = shutil.which("x86_64-w64-mingw32-gcc")
    if not compiler:
        raise ValueError("x86_64-w64-mingw32-gcc is required to build AndroidWorkspace.exe")
    with tempfile.TemporaryDirectory(prefix="aw-launcher-") as td:
        source = Path(td) / "launcher.c"
        source.write_text(win_launcher_source(), encoding="utf-8")
        resource = Path(td) / "resources.rc"
        icon = ROOT / "assets/android-workspace.ico"
        resource.write_text('1 ICON "' + icon.as_posix() + '"\n', encoding="utf-8")
        obj = Path(td) / "icon.o"
        subprocess.run(["x86_64-w64-mingw32-windres", str(resource), "-O", "coff", "-o", str(obj)], check=True)
        subprocess.run([compiler, "-Os", "-s", "-municode", "-mwindows", "-Wl,--no-insert-timestamp",
                        str(source), str(obj), "-o", str(payload / "AndroidWorkspace.exe")], check=True)


def write_notices(payload: Path, wheels: list[Path], target: str) -> None:
    notices = payload / "THIRD_PARTY_NOTICES.txt"
    python_version = "3.12.12" if target == "linux" else WINDOWS_PYTHON_VERSION
    lines = ["Android Workspace runtime components", "Target: x86_64 " + target, "", "Python " + python_version + " (PSF License)", "  https://docs.python.org/3/license.html", "  https://github.com/astral-sh/python-build-standalone/releases/tag/20251028", "  https://www.python.org/downloads/release/python-31210/", "PySide6-Essentials 6.9.3 and shiboken6 6.9.3 (LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only, per wheel metadata)", "  https://www.qt.io/licensing/open-source-lgpl-obligations", "  LGPL-3.0 text is included as licenses/Qt-LGPL-3.0.txt; GPL-3.0 text is included under licenses/helpers/qt/.", "scrcpy-server 3.3.4 (Apache-2.0); notice included under licenses/helpers/scrcpy/.", "usbssh Go modules: github.com/creack/pty v1.1.21; github.com/gliderlabs/ssh v0.3.8; golang.org/x/crypto v0.58.0; github.com/anmitsu/go-shlex v0.0.0-20200514113438-38f4b401e2be; golang.org/x/sys v0.49.0. Their license texts are included under licenses/helpers/usbssh/.", "Android Workspace FFmpeg decoder (LGPL-2.1; built and replaceable independently)", "  The decoder license notice is included under decoder/.", "pyte 0.8.2 (LGPL-3.0), wcwidth 0.2.14 (MIT)", "paramiko 4.0.0 (LGPL-2.1), bcrypt 4.3.0 (Apache-2.0), cryptography 44.0.2 (Apache-2.0/BSD-3-Clause), PyNaCl 1.5.0 (Apache-2.0), cffi 1.17.1 (MIT), pycparser 2.22 (BSD-3-Clause), invoke 2.2.0 (BSD-2-Clause)", "", "Per-artifact URLs and SHA-256 hashes are recorded in packaging/runtime/wheels.lock.json.", "All license-like files and distribution metadata from each wheel are copied under licenses/.", ""]
    lines[1:1] = [
        "Copyright 2026 newdarwindev. All rights reserved in the project code.",
        "Third-party components remain subject to their respective terms.",
        "Qt, PySide and the decoder may be replaced independently. Nothing in these",
        "notices limits modification or reverse engineering allowed under their licenses.",
        "Qt source https://download.qt.io/archive/qt/6.9/6.9.3/single/",
        "PySide source https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.9.3-src/",
        "FFmpeg and adapter source are provided in the decoder-source.tar.gz release asset.",
        "scrcpy copyright Genymobile and contributors. https://github.com/Genymobile/scrcpy/tree/v3.3.4",
        "",
    ]
    (payload / "licenses").mkdir(exist_ok=True)
    python_license_candidates = [
        payload / "python" / "LICENSE.txt",
        payload / "python" / "LICENSE",
        payload / "python" / "LICENSES.txt",
    ]
    for candidate in python_license_candidates:
        if candidate.is_file():
            shutil.copy2(candidate, payload / "licenses" / "Python-LICENSE.txt")
            break
    else:
        raise ValueError("pinned CPython distribution is missing its PSF license text")
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            for member in archive.namelist():
                if member.endswith("/"):
                    continue
                lower_parts = [part.lower() for part in PurePosixPath(member).parts]
                if member.endswith("/METADATA") or any("license" in part for part in lower_parts):
                    data = archive.read(member)
                    rel = Path(wheel.stem) / Path(*PurePosixPath(member).parts)
                    out = payload / "licenses" / rel
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(data)
    pyte_license = next(
        (p for p in payload.rglob("pyte-*.dist-info/LICENSE") if p.is_file()),
        None,
    )
    if pyte_license is None:
        raise ValueError("pinned pyte wheel is missing its LGPL-3.0 text")
    pyte_text = pyte_license.read_text(encoding="utf-8", errors="replace")
    if "GNU LESSER GENERAL PUBLIC LICENSE" not in pyte_text or "Version 3" not in pyte_text:
        raise ValueError("pinned pyte license file is not the complete LGPL-3.0 text")
    target_license = payload / "licenses" / "Qt-LGPL-3.0.txt"
    target_license.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(pyte_license, target_license)
    lines.extend(["", "Component file hashes and staged file inventory: components.json", ""])
    notices.write_text("\n".join(lines), encoding="utf-8")


def trim_qt(site: Path, target: str) -> None:
    qt = site / "PySide6"
    if (qt / "Qt" / "plugins").is_dir():
        qt = qt / "Qt"
    plugins = qt / "plugins"
    platforms = plugins / "platforms"
    if not platforms.is_dir():
        raise ValueError("PySide6 wheel is missing Qt platform plugins")
    required_modules = ("QtCore", "QtGui", "QtWidgets", "QtDBus")
    extension = ".pyd" if target == "windows" else ".so"
    missing_modules = [
        name for name in required_modules
        if not any((site / "PySide6").glob(name + "*" + extension))
    ]
    if missing_modules:
        raise ValueError("PySide6 runtime is missing required modules: " + ", ".join(missing_modules))
    library_root = qt / ("bin" if target == "windows" else "lib")
    # Windows wheels normally place the runtime DLLs next to the extension modules.
    if target == "windows" and (qt / "Qt6Core.dll").is_file():
        library_root = qt
    required_libraries = ("Qt6Core", "Qt6Gui", "Qt6Widgets", "Qt6DBus")
    if target == "windows":
        required_libraries += ("Qt6Network",)
    missing_libraries = [
        name for name in required_libraries
        if not any(library_root.glob(name + "*.dll" if target == "windows" else "*" + name + "*.so*"))
    ]
    if missing_libraries:
        raise ValueError("PySide6 runtime is missing required Qt libraries: " + ", ".join(missing_libraries))
    if target == "windows":
        python_dir = site.parents[1]
        required_python_files = ("python.exe", "python312.dll", "python312.zip", "vcruntime140.dll")
        missing_python = [name for name in required_python_files if not (python_dir / name).is_file()]
        if missing_python:
            raise ValueError("Windows Python runtime is missing: " + ", ".join(missing_python))
    keep = ("qxcb", "qwayland", "qoffscreen", "qwindows", "qminimal")
    for item in platforms.iterdir():
        if item.is_file() and not any(token in item.name.lower() for token in keep):
            item.unlink()
    expected = ("qwindows", "qoffscreen") if target == "windows" else ("qxcb", "qwayland", "qoffscreen")
    names = " ".join(p.name.lower() for p in platforms.iterdir())
    if not all(token in names for token in expected):
        raise ValueError(f"Qt platform plugin set is incomplete for {target}: {names}")
    for name in ("qml", "QtQml", "QtQuick", "QtDesigner", "Qt3D", "QtMultimedia", "QtCharts"):
        for candidate in (site / "PySide6" / name, qt / name):
            if candidate.is_dir():
                shutil.rmtree(candidate)


def build(args: argparse.Namespace) -> Path:
    revision = getattr(args, "revision", None)
    if revision is not None and not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Expected the full commit for the runtime manifest")
    payload = args.output.resolve()
    if payload.exists() and any(payload.iterdir()):
        raise ValueError("output must be empty or not yet exist")
    payload.mkdir(parents=True, exist_ok=True)
    args.cache.mkdir(parents=True, exist_ok=True)
    wheels = download_wheels(args.target, args.cache.resolve())
    install_python(args.target, args.cache.resolve(), payload / "python")
    site = payload / "python" / ("Lib/site-packages" if args.target == "windows" else "lib/python3.12/site-packages")
    site.mkdir(parents=True, exist_ok=True)
    for wheel in wheels:
        extract_wheel(wheel, site)
    trim_qt(site, args.target)
    if args.target == "windows":
        write_windows_launcher(payload)
    else:
        write_linux_launcher(payload)
    stage_source(payload)
    copy_helpers(payload, args.helpers.resolve(), args.server.resolve())
    copy_decoder(payload, args.decoder_dir, args.target)
    write_notices(payload, wheels, args.target)
    files = []
    for path in sorted(payload.rglob("*")):
        if path.is_file():
            files.append({"path": path.relative_to(payload).as_posix(), "size": path.stat().st_size, "sha256": sha256(path)})
    (payload / "components.json").write_text(json.dumps({"schema_version": 1, "version": args.version, "revision": revision, "target": args.target, "architecture": "x86_64", "python": LINUX_PYTHON["filename"] if args.target == "linux" else WINDOWS_PYTHON_VERSION, "wheel_lock": "packaging/runtime/wheels.lock.json", "files": files}, indent=2, sort_keys=True) + "\n")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("linux", "windows"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--helpers", type=Path, required=True)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--decoder-dir", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision")
    args = parser.parse_args(argv)
    try:
        print(build(args))
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"runtime staging failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
