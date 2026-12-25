#!/usr/bin/env python3
"""Build the Android Workspace Windows installer and portable ZIP."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile


PRODUCT = "Android Workspace"
ARCH = "x86_64"
BLOCKED_NAMES = {
    "adbkey", "adbkey.pub", "known_hosts", "id_rsa", "id_ed25519",
    "devices.json", "wireless.json",
}
BLOCKED_DIRS = {".android", ".ssh", "pairing", "pairings", "credentials"}


def fail(message):
    raise ValueError(message)


def version_parts(version):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", version):
        fail("version must use numeric MAJOR.MINOR.PATCH form")
    parts = tuple(int(part) for part in version.split("."))
    if any(part > 65535 for part in parts):
        fail("version components must be at most 65535")
    return parts


def payload_files(payload):
    payload = payload.resolve(strict=True)
    if not payload.is_dir():
        fail("payload must be a directory")
    files = []
    folded = set()
    for path in sorted(payload.rglob("*")):
        rel = path.relative_to(payload).as_posix()
        if path.is_symlink():
            fail("payload must not contain symlinks: " + rel)
        if path.is_dir():
            continue
        if not path.is_file():
            fail("payload contains a non-regular file: " + rel)
        parts = PurePosixPath(rel).parts
        if any(part in ("", ".", "..") or part.endswith((".", " ")) or any(ord(char) < 32 for char in part) or
               any(char in part for char in '<>:"/\\|?*$') for part in parts):
            fail("payload contains a Windows-unsafe path: " + rel)
        if any(re.match(r"(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", part) for part in parts):
            fail("payload contains a reserved Windows device name: " + rel)
        if any(part.casefold() in BLOCKED_DIRS for part in parts[:-1]):
            fail("payload contains a local pairing or credential directory: " + rel)
        if parts[-1].casefold() in BLOCKED_NAMES:
            fail("payload contains a local key or credential file: " + rel)
        if parts[-1].casefold().startswith("sound-before-") or parts[-1].casefold().endswith((".pem", ".p12", ".pfx", ".key")):
            fail("payload contains a local settings or key file: " + rel)
        key = rel.casefold()
        if key in folded:
            fail("payload contains case-insensitive duplicate paths: " + rel)
        folded.add(key)
        files.append((path, rel))
    if not files or not any(rel.casefold() == "androidworkspace.exe" for _, rel in files):
        fail("payload must contain AndroidWorkspace.exe at its root")
    return payload, files


def hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def metadata(version, files):
    return {
        "schema_version": 1,
        "product": PRODUCT,
        "version": version,
        "platform": "windows",
        "architecture": ARCH,
        "launch_executable": "AndroidWorkspace.exe",
        "portable_settings": "%LOCALAPPDATA%\\AndroidWorkspace\\Portable",
        "files": [
            {"path": rel, "size": path.stat().st_size, "sha256": hash_file(path)}
            for path, rel in files
        ],
    }


def write_zip(path, files, package_metadata):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source, rel in files:
            info = zipfile.ZipInfo(rel, (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, source.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        info = zipfile.ZipInfo("android-workspace-package.json", (2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o100644 << 16
        data = (json.dumps(package_metadata, indent=2, sort_keys=True) + "\n").encode("utf-8")
        archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def nsis_quote(value):
    if '"' in value or "$" in value or "\n" in value or "\r" in value:
        fail("payload path cannot be represented safely by NSIS: " + value)
    return '"' + value + '"'


def write_payload_include(path, files):
    lines = []
    dirs = {"."}
    manifest = "|" + "|".join(rel.replace("/", "\\") for _, rel in files) + "|"
    lines.append("!macro PreflightPayload")
    parent_paths = sorted({PurePosixPath(rel).parent.as_posix() for _, rel in files if PurePosixPath(rel).parent.as_posix() != "."})
    for index, parent in enumerate(parent_paths):
        dest = parent.replace("/", "\\")
        label = "payload_dir_safe_{}".format(index)
        lines.extend([
            'IfFileExists "$INSTDIR\\' + dest + '\\." 0 ' + label,
            '  ${StrStr} $0 "$OldOwnedPayload" "|' + dest + '\\"',
            '  ${If} $KnownInstall != 1',
            '    MessageBox MB_ICONSTOP "An existing app directory is not registered as Android Workspace-owned. No files were changed."',
            '    Abort',
            '  ${EndIf}',
            '  ${If} $0 == ""',
            '    MessageBox MB_ICONSTOP "An existing app directory is not registered as Android Workspace-owned. No files were changed."',
            '    Abort',
            '  ${EndIf}',
            label + ':',
        ])
    for index, (_, rel) in enumerate(files):
        dest = rel.replace("/", "\\")
        label = "payload_safe_{}".format(index)
        lines.extend([
            'IfFileExists "$INSTDIR\\' + dest + '" 0 ' + label,
            '  ${StrStr} $0 "$OldOwnedPayload" "|' + dest + '|"',
            '  ${If} $KnownInstall != 1',
            '    MessageBox MB_ICONSTOP "An existing app file is not registered as Android Workspace-owned. No files were changed."',
            '    Abort',
            '  ${EndIf}',
            '  ${If} $0 == ""',
            '    MessageBox MB_ICONSTOP "An existing app file is not registered as Android Workspace-owned. No files were changed."',
            '    Abort',
            '  ${EndIf}',
            label + ':',
        ])
    lines.extend(["!macroend", '!define NEW_PAYLOAD_MANIFEST ' + nsis_quote(manifest), "!macro InstallPayload"])
    for source, rel in files:
        parent = PurePosixPath(rel).parent.as_posix()
        if parent != ".":
            dirs.add(parent)
        lines.extend([
            'SetOutPath "$INSTDIR' + ("\\" + parent.replace("/", "\\") if parent != "." else "") + '"',
            "File " + nsis_quote("/oname=" + PurePosixPath(rel).name) + " " + nsis_quote(str(source)),
        ])
    lines.append("!macroend")
    lines.append("!macro RemovePayload")
    for _, rel in reversed(files):
        lines.append('Delete "$INSTDIR\\' + rel.replace("/", "\\") + '"')
    for parent in sorted((d for d in dirs if d != "."), key=lambda d: (d.count("/"), d), reverse=True):
        lines.append('RMDir "$INSTDIR\\' + parent.replace("/", "\\") + '"')
    lines.append("!macroend")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(args):
    parts = version_parts(args.version)
    payload, files = payload_files(args.payload)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    setup_name = "android-workspace-{}-windows-{}-setup.exe".format(args.version, ARCH)
    zip_name = "android-workspace-{}-windows-{}.zip".format(args.version, ARCH)
    compiler = shutil.which("makensis")
    if compiler is None:
        fail("makensis was not found on PATH; install NSIS before packaging")
    package_metadata = metadata(args.version, files)
    script = Path(__file__).with_name("installer.nsi")
    if not script.is_file():
        fail("missing NSIS script: " + str(script))
    with tempfile.TemporaryDirectory(prefix="android-workspace-windows-", dir=str(out)) as temp_name:
        temp = Path(temp_name)
        include = temp / "payload-files.nsh"
        write_payload_include(include, files)
        setup_tmp = temp / setup_name
        zip_tmp = temp / zip_name
        if "$" in str(setup_tmp) or '"' in str(setup_tmp) or "$" in str(include):
            fail("output path cannot be represented safely by NSIS")
        write_zip(zip_tmp, files, package_metadata)
        command = [
            compiler,
            "-DPRODUCT_VERSION=" + args.version,
            "-DVERSION_FILE=" + ".".join(str(p) for p in parts) + ".0",
            "-DPAYLOAD_INCLUDE=" + str(include),
            "-DOUTPUT_FILE=" + str(setup_tmp),
            str(script),
        ]
        subprocess.run(command, check=True)
        if not setup_tmp.is_file() or setup_tmp.stat().st_size == 0:
            fail("makensis completed without producing the installer")
        os.replace(zip_tmp, out / zip_name)
        os.replace(setup_tmp, out / setup_name)
    return out / setup_name, out / zip_name


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", required=True, type=Path, help="directory containing AndroidWorkspace.exe and runtime files")
    parser.add_argument("--version", required=True, help="numeric MAJOR.MINOR.PATCH release version")
    parser.add_argument("--output", required=True, type=Path, help="directory for the installer and portable ZIP")
    args = parser.parse_args(argv)
    try:
        setup, portable = build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("Windows packaging failed: {}".format(exc), file=sys.stderr)
        return 1
    print(setup)
    print(portable)
    return 0


if __name__ == "__main__":
    sys.exit(main())
