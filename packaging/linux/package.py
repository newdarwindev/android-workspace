#!/usr/bin/env python3
"""Build Debian, Flatpak and portable Linux distributions from a runtime payload."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile


PRODUCT = "Android Workspace"
APP_ID = "io.github.newdarwindev.AndroidWorkspace"
ARCH = "x86_64"
HELPERS = ("arm", "arm64", "386", "amd64", "riscv64")
COMMANDS = ("android-workspace", "android-ssh", "android-tmux", "android-wireless", "android-restore-sound")
LEGACY_ENTRYPOINTS = {
    "android-ssh": "transport.py",
    "android-tmux": "mux.py",
    "android-wireless": "wireless.py",
    "android-restore-sound": "restore_sound.py",
}
BLOCKED_DIRS = {".android", ".ssh", "pairing", "pairings", "credentials"}
BLOCKED_FILES = {"adbkey", "adbkey.pub", "known_hosts", "id_rsa", "id_ed25519"}
ICON = (Path(__file__).resolve().parents[2] / "assets/android-workspace.svg").read_text(encoding="utf-8")


def fail(message):
    raise ValueError(message)


def validate_version(value):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-preview\.[1-9][0-9]{0,4})?", value):
        fail("expected MAJOR.MINOR.PATCH or MAJOR.MINOR.PATCH-preview.N")
    return value


def payload_files(payload):
    payload = Path(payload).resolve(strict=True)
    if not payload.is_dir():
        fail("payload must be a directory")
    launch = payload / "bin/android-workspace"
    if not launch.is_file() or not os.access(launch, os.X_OK):
        fail("payload must contain executable bin/android-workspace")
    files = []
    for path in sorted(payload.rglob("*")):
        rel = path.relative_to(payload).as_posix()
        if "__pycache__" in PurePosixPath(rel).parts or path.suffix in (".pyc", ".pyo"):
            continue
        if path.is_symlink():
            fail("payload symlinks are not supported: " + rel)
        if path.is_dir():
            continue
        if not path.is_file():
            fail("payload contains a non-regular file: " + rel)
        parts = PurePosixPath(rel).parts
        if any(p in ("", ".", "..") or "\\" in p or "\x00" in p for p in parts):
            fail("payload contains an unsafe path: " + rel)
        if any(part.casefold() in BLOCKED_DIRS for part in parts[:-1]) or parts[-1].casefold() in BLOCKED_FILES:
            fail("payload contains a local credential or pairing file: " + rel)
        files.append((path, rel))
    return payload, files


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def metadata(version, files):
    return {"schema_version": 1, "product": PRODUCT, "version": version,
            "platform": "linux", "architecture": ARCH,
            "launch_executable": "bin/android-workspace",
            "files": [{"path": name, "size": path.stat().st_size, "sha256": digest(path)}
                      for path, name in files]}


def add_tar_file(tf, source, arcname, mode=None):
    source = Path(source)
    if source.is_symlink() or not source.is_file():
        fail("tar input is not a regular file: " + str(source))
    info = tf.gettarinfo(str(source), arcname)
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = 0
    if mode is not None:
        info.mode = mode
    with open(source, "rb") as stream:
        tf.addfile(info, stream)


def write_tar(output, entries, *, archive_format=tarfile.PAX_FORMAT):
    with output.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0, compresslevel=9) as zipped:
            with tarfile.open(fileobj=zipped, mode="w|", format=archive_format) as archive:
                for source, name, mode in entries:
                    if source is None:
                        info = tarfile.TarInfo(name)
                        info.type = tarfile.DIRTYPE
                        info.mode = mode
                        info.uid = info.gid = 0
                        info.uname = info.gname = "root"
                        info.mtime = 0
                        archive.addfile(info)
                    else:
                        add_tar_file(archive, source, name, mode)


def deb_data_entries(file_entries):
    """Prepend deterministic root-owned directory entries for every packaged path."""
    directories = set()
    for _source, name, _mode in file_entries:
        if (not isinstance(name, str) or name.startswith("/") or "\\" in name
                or "\x00" in name
                or any(part in ("", ".", "..") for part in name.split("/"))):
            fail("unsafe Debian archive path: " + str(name))
        path = PurePosixPath(name)
        if path.is_absolute() or not path.parts:
            fail("unsafe Debian archive path: " + name)
        for count in range(1, len(path.parts)):
            directories.add("/".join(path.parts[:count]))

    ordered_directories = sorted(directories, key=lambda name: (name.count("/"), name))
    return [(None, name, 0o755) for name in ordered_directories] + list(file_entries)


def render_template(name, replacements):
    template = Path(__file__).resolve().parent / "templates" / (name + ".in")
    if not template.is_file():
        fail("missing bundled Linux template: " + template.name)
    content = template.read_text(encoding="utf-8")
    for token, value in replacements.items():
        content = content.replace(token, value)
    if re.search(r"@[A-Z_]+@", content):
        fail("unresolved token in Linux template: " + name)
    return content


def workspace_launcher():
    """Route the Debian command to the legacy XFCE or the Qt runtime."""
    return '''#!/usr/bin/python3 -B
import os
import sys

args = sys.argv[1:]
qt_modes = {"--version", "--self-test", "--capture-synthetic", "--import-identities", "--dashboard", "--verify-live", "--desktop-check"}
use_qt = any(arg in qt_modes for arg in args)
qt_args = [arg for arg in args if arg != "--dashboard"]
legacy = "/usr/lib/android-workspace/legacy/src/android_workspace"
runtime = "/usr/lib/android-workspace/bin/android-workspace"
if use_qt:
    os.execv(runtime, [runtime, *qt_args])

desktops = " ".join(os.environ.get(name, "") for name in
                    ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"))
if "xfce" not in desktops.casefold():
    os.execv(runtime, [runtime, *args])
os.execv("/usr/bin/python3", ["/usr/bin/python3", "-Bu", legacy + "/launch.py", *args])
'''


def command_launcher(command):
    if command == "android-workspace":
        return workspace_launcher()
    module = LEGACY_ENTRYPOINTS.get(command)
    if module is None:
        fail("unknown Debian command launcher: " + command)
    return ("#!/bin/sh\nexec /usr/bin/python3 -Bu "
            "/usr/lib/android-workspace/legacy/src/android_workspace/" + module + " \"$@\"\n")


def legacy_files(root, payload):
    helpers = payload / "helpers"
    binaries = []
    for arch in HELPERS:
        path = helpers / ("usbssh-" + arch)
        if not path.is_file():
            fail("payload is missing helper " + str(path.relative_to(payload)))
        binaries.append(path)
    return binaries


def make_deb(root, payload, files, version, destination):
    helpers = legacy_files(root, payload)
    with tempfile.TemporaryDirectory(prefix="android-workspace-deb-") as td:
        stage = Path(td) / "root"
        entries = []
        for path, rel in files:
            target = stage / "usr/lib/android-workspace" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            target.chmod(0o755 if path.stat().st_mode & 0o111 else 0o644)
            entries.append((target, "usr/lib/android-workspace/" + rel, target.stat().st_mode & 0o777))
        # Include source for compatibility commands and future maintenance.
        for subdir in ("android_workspace", "usbssh"):
            source = root / "src" / subdir
            if not source.is_dir():
                fail("repository is missing src/" + subdir)
            for path in sorted(source.rglob("*")):
                if (path.is_file() and "__pycache__" not in path.parts
                        and path.suffix not in (".pyc", ".pyo")):
                    rel = path.relative_to(root / "src").as_posix()
                    target = stage / "usr/lib/android-workspace/legacy/src" / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, target)
                    target.chmod(0o755 if path.stat().st_mode & 0o111 else 0o644)
                    entries.append((target, "usr/lib/android-workspace/legacy/src/" + rel, target.stat().st_mode & 0o777))
        for binary in helpers:
            target = stage / "usr/lib/android-workspace" / binary.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(binary, target)
            target.chmod(0o755)
            entries.append((target, "usr/lib/android-workspace/" + binary.name, 0o755))
        for command in COMMANDS:
            target = stage / "usr/bin" / command
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(command_launcher(command), encoding="utf-8")
            target.chmod(0o755)
            entries.append((target, "usr/bin/" + command, 0o755))
        (stage / "usr/share/icons/hicolor/scalable/apps").mkdir(parents=True, exist_ok=True)
        icon = stage / "usr/share/icons/hicolor/scalable/apps/android-workspace.svg"
        icon.write_text(ICON, encoding="utf-8")
        entries.append((icon, "usr/share/icons/hicolor/scalable/apps/android-workspace.svg", 0o644))
        (stage / "usr/share/applications").mkdir(parents=True, exist_ok=True)
        desktop = stage / "usr/share/applications/android-workspace.desktop"
        desktop.write_text(render_template("android-workspace.desktop", {}), encoding="utf-8")
        entries.append((desktop, "usr/share/applications/android-workspace.desktop", 0o644))
        migration_source = Path(__file__).resolve().with_name("migrate.py")
        if not migration_source.is_file():
            fail("missing bundled Linux migration helper")
        migration_target = stage / "usr/lib/android-workspace/backup-user-state.py"
        migration_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(migration_source, migration_target)
        migration_target.chmod(0o644)
        entries.append((migration_target, "usr/lib/android-workspace/backup-user-state.py", 0o644))
        templates = (
            ("android-workspace-hub.service", "usr/lib/systemd/user/android-workspace-hub.service"),
            ("android-workspace-tmux.service", "usr/lib/systemd/user/android-workspace-tmux.service"),
            ("android-workspace@.service", "usr/lib/systemd/user/android-workspace@.service"),
            ("autostart.desktop", "etc/xdg/autostart/android-workspace.desktop"),
        )
        for template_name, relative_target in templates:
            target = stage / relative_target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(render_template(template_name, {
                "@APP_SOURCE_DIR@": "/usr/lib/android-workspace/legacy/src/android_workspace",
            }), encoding="utf-8")
            entries.append((target, relative_target, 0o644))
        control = Path(td) / "control"
        control.mkdir()
        (control / "control").write_text(
            "Package: android-workspace\nVersion: " + version.replace("-preview.", "~preview.") + "\nArchitecture: amd64\n"
            "Maintainer: Android Workspace contributors\nSection: utils\nPriority: optional\n"
            "Depends: adb, avahi-utils, libnotify-bin, network-manager, openssh-client, python3, python3-gi, gir1.2-gtk-3.0, gir1.2-vte-2.91, python3-xlib, scrcpy, systemd, tmux, xdotool, xfce4-session, xfconf, xfwm4\n"
            "Description: Android device workspace dashboard\n Dashboard, mirrors and terminal sessions for Android devices.\n", encoding="utf-8")
        control_tar = Path(td) / "control.tar.gz"
        # dpkg accepts GNU long names but rejects PAX extended headers for long paths.
        write_tar(control_tar, [(control / "control", "./control", 0o644)], archive_format=tarfile.GNU_FORMAT)
        data_tar = Path(td) / "data.tar.gz"
        write_tar(data_tar, deb_data_entries(entries), archive_format=tarfile.GNU_FORMAT)
        debian_binary = Path(td) / "debian-binary"
        debian_binary.write_text("2.0\n", encoding="ascii")
        # Debian ar members use fixed-width headers and newline padding for odd sizes.
        with destination.open("wb") as out:
            out.write(b"!<arch>\n")
            for name, path in (("debian-binary", debian_binary), ("control.tar.gz", control_tar), ("data.tar.gz", data_tar)):
                raw = path.read_bytes()
                out.write((name + "/").ljust(16).encode("ascii"))
                out.write(b"0".ljust(12) + b"0".ljust(6) + b"0".ljust(6))
                out.write(b"100644".ljust(8) + str(len(raw)).encode("ascii").ljust(10) + b"`\n")
                out.write(raw)
                if len(raw) % 2:
                    out.write(b"\n")


def write_flatpak_tree(root, payload, files, version, appdir):
    (appdir / "files").mkdir(parents=True)
    app_lib = appdir / "files/lib/android-workspace"
    app_bin = appdir / "files/bin"
    app_lib.mkdir(parents=True)
    app_bin.mkdir(parents=True)
    for source, rel in files:
        target = app_lib / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o755 if source.stat().st_mode & 0o111 else 0o644)
    launcher = app_bin / "android-workspace"
    launcher.write_text("#!/bin/sh\nexec /app/lib/android-workspace/bin/android-workspace \"$@\"\n", encoding="utf-8")
    launcher.chmod(0o755)
    metadata_file = appdir / "metadata"
    metadata_file.write_text("""[Application]\nname=io.github.newdarwindev.AndroidWorkspace\nruntime=org.freedesktop.Platform/x86_64/25.08\nsdk=org.freedesktop.Sdk/x86_64/25.08\ncommand=android-workspace\n\n[Context]\nshared=network\nsockets=wayland;fallback-x11;\ndevices=dri;\n\n[Session Bus Policy]\norg.gnome.ScreenSaver=talk\n""", encoding="utf-8")
    (appdir / "files/share/applications").mkdir(parents=True, exist_ok=True)
    desktop = appdir / "files/share/applications" / (APP_ID + ".desktop")
    desktop.write_text("""[Desktop Entry]\nType=Application\nName=Android Workspace\nComment=Show Android screens and terminal sessions\nExec=android-workspace\nIcon=io.github.newdarwindev.AndroidWorkspace\nTerminal=false\nCategories=Utility;\nStartupNotify=true\n""", encoding="utf-8")
    icon = appdir / "files/share/icons/hicolor/256x256/apps" / (APP_ID + ".png")
    icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / "assets/android-workspace.png", icon)


def make_flatpak(root, payload, files, version, output):
    flatpak = shutil.which("flatpak")
    if not flatpak:
        fail("flatpak was not found on PATH; Flatpak export and bundle require flatpak")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="android-workspace-flatpak-") as td:
        temp = Path(td)
        appdir = temp / "appdir"
        write_flatpak_tree(root, payload, files, version, appdir)
        repo = temp / "repo"
        subprocess.run([flatpak, "build-finish", "--command=android-workspace", str(appdir)], check=True)
        # Only the checked-in PNG enters this validator. No new namespaces or elevated
        # privileges are available inside the already isolated release container.
        validator = []
        if os.environ.get("AW_CONTAINER_BUILD") == "1" and Path("/.dockerenv").is_file():
            validator = ["--disable-sandbox"]
        branch = "beta" if "-preview." in version else "stable"
        subprocess.run([flatpak, "build-export", *validator, "--arch=x86_64",
                        str(repo), str(appdir), branch], check=True)
        # Compare exported and re-imported OSTree commits. Bundle compression
        # and container metadata may differ for the same underlying content.
        if record := os.environ.get("AW_FLATPAK_COMMIT"):
            ref = repo / "refs/heads/app" / APP_ID / ARCH / branch
            commit = ref.read_text("ascii").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", commit):
                fail("invalid exported Flatpak commit")
            with Path(record).open("x", encoding="ascii") as output_ref:
                output_ref.write(commit + "\n")
        tmp_bundle = temp / output.name
        subprocess.run([flatpak, "build-bundle", str(repo), str(tmp_bundle), APP_ID, branch], check=True)
        if not tmp_bundle.is_file() or not tmp_bundle.stat().st_size:
            fail("flatpak did not produce a bundle")
        os.replace(tmp_bundle, output)


def build(args):
    version = validate_version(args.version)
    root = Path(__file__).resolve().parents[2]
    payload, files = payload_files(args.payload)
    args.output.mkdir(parents=True, exist_ok=True)
    names = {"deb": args.output / f"android-workspace-{version}-linux-{ARCH}.deb",
             "portable": args.output / f"android-workspace-{version}-linux-{ARCH}.tar.gz",
             "flatpak": args.output / f"android-workspace-{version}-linux-{ARCH}.flatpak"}
    selected = (args.only,) if args.only else ("deb", "portable", "flatpak")
    for kind in selected:
        dest = names[kind]
        if kind == "deb":
            make_deb(root, payload, files, version, dest)
        elif kind == "portable":
            entries = [(p, f"android-workspace-{version}-linux-{ARCH}/{rel}", p.stat().st_mode & 0o777) for p, rel in files]
            manifest_path = args.output / (".linux-package-metadata.json")
            manifest_path.write_text(json.dumps(metadata(version, files), indent=2, sort_keys=True) + "\n", encoding="utf-8")
            entries.append((manifest_path, f"android-workspace-{version}-linux-{ARCH}/android-workspace-package.json", 0o644))
            write_tar(dest, entries)
            manifest_path.unlink()
        else:
            make_flatpak(root, payload, files, version, dest)
        print(dest)
    return names


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--only", choices=("deb", "flatpak", "portable"))
    args = parser.parse_args(argv)
    try:
        build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("Linux packaging failed: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
