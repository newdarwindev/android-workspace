#!/usr/bin/env python3
"""Back up known Android Workspace user state without changing its source."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone


FIXED_STATE = (
    ".config/android-workspace/devices.json",
    ".config/android-workspace/wireless.json",
    ".local/share/android-workspace/id_ed25519",
    ".local/share/android-workspace/id_ed25519.pub",
)
SOUND_FILE = re.compile(r"sound-before-[a-z0-9][a-z0-9-]{0,63}\.json\Z")
COMMANDS = (
    "android-workspace", "android-ssh", "android-tmux", "android-wireless", "android-restore-sound"
)
DESKTOP_FILE = "android-workspace.desktop"
BASE_UNITS = (
    "android-workspace-hub.service",
    "android-workspace-tmux.service",
    "android-workspace@.service",
)
UNIT_NAME = re.compile(r"android-workspace(?:-hub|-tmux|@(?:[0-9]+)?)?\.service\Z")
APP_ROOTS = (Path("/usr/local/lib/android-workspace"), Path("/usr/lib/android-workspace"))


def selected_files(home):
    home = Path(home).expanduser().resolve(strict=True)
    if not home.is_dir():
        raise ValueError("home must be a directory")

    def check_parent_chain(rel):
        current = home
        for part in PurePosixPath(rel).parts[:-1]:
            current = current / part
            if not current.exists() and not current.is_symlink():
                return
            if current.is_symlink() or not current.is_dir():
                raise ValueError("refusing non-regular user state directory: " + str(current.relative_to(home)))

    found = []
    for rel in FIXED_STATE:
        check_parent_chain(rel)
        source = home / PurePosixPath(rel)
        if not source.exists() and not source.is_symlink():
            continue
        if source.is_symlink() or not source.is_file():
            raise ValueError("refusing non-regular user state: " + rel)
        found.append((source, rel))
    sounds = home / ".local/share/android-workspace"
    if sounds.exists() or sounds.is_symlink():
        if sounds.is_symlink() or not sounds.is_dir():
            raise ValueError("refusing non-regular user state directory: .local/share/android-workspace")
        for source in sorted(sounds.iterdir()):
            if not SOUND_FILE.fullmatch(source.name):
                continue
            if source.is_symlink() or not source.is_file():
                raise ValueError("refusing non-regular user state: " + source.name)
            found.append((source, ".local/share/android-workspace/" + source.name))
    return home, found


def path_record(path):
    """Describe one allowlisted path without following symlinks or reading data."""
    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"path": str(path), "present": False}
    mode = stat.S_IMODE(info.st_mode)
    record = {
        "path": str(path),
        "present": True,
        "kind": "symlink" if stat.S_ISLNK(info.st_mode) else
                "directory" if stat.S_ISDIR(info.st_mode) else
                "file" if stat.S_ISREG(info.st_mode) else "special",
        "uid": info.st_uid,
        "mode": mode,
    }
    if stat.S_ISLNK(info.st_mode):
        record["target"] = os.readlink(path)
    elif stat.S_ISREG(info.st_mode):
        record["size"] = info.st_size
    return record


def app_links(home, *, local_bin=Path("/usr/local/bin"), user_bin=None, package_bin=Path("/usr/bin")):
    """List only named command and systemd links owned by this application."""
    home = Path(home)
    user_bin = Path(user_bin) if user_bin is not None else home / ".local/bin"
    candidates = []
    for folder in (Path(local_bin), user_bin, Path(package_bin)):
        if folder.is_dir() and not folder.is_symlink():
            candidates.extend(folder / name for name in COMMANDS)
    for folder in (home / ".config/autostart", home / ".local/share/applications"):
        if folder.is_dir() and not folder.is_symlink():
            candidates.append(folder / DESKTOP_FILE)
    unit_dir = home / ".config/systemd/user"
    if unit_dir.is_dir() and not unit_dir.is_symlink():
        candidates.extend(unit_dir / name for name in BASE_UNITS)
        for want_dir in ("default.target.wants", "graphical-session.target.wants", "xfce4-session.target.wants"):
            folder = unit_dir / want_dir
            if folder.is_dir() and not folder.is_symlink():
                candidates.extend(folder / name for name in BASE_UNITS)
                candidates.extend(path for path in folder.iterdir() if UNIT_NAME.fullmatch(path.name))
    records = []
    for path in candidates:
        if not path.is_symlink():
            continue
        record = path_record(path)
        target = Path(record["target"])
        resolved = Path(os.path.abspath(target if target.is_absolute() else path.parent / target))
        app_named = path.name in COMMANDS or path.name == DESKTOP_FILE or UNIT_NAME.fullmatch(path.name)
        if any(resolved == root or root in resolved.parents for root in APP_ROOTS) or app_named:
            records.append(record)
    return records


def unit_files(home):
    """Return regular user-owned app unit files, without reading their contents."""
    unit_dir = Path(home) / ".config/systemd/user"
    found = []
    for unit in (*BASE_UNITS,):
        path = unit_dir / unit
        if path.is_symlink():
            continue
        if path.exists():
            if not path.is_file():
                raise ValueError("refusing non-regular Android Workspace unit: " + unit)
            found.append((path, ".config/systemd/user/" + unit))
    if unit_dir.is_dir() and not unit_dir.is_symlink():
        for dropin_dir in sorted(unit_dir.glob("android-workspace*.service.d")):
            if dropin_dir.is_symlink() or not dropin_dir.is_dir():
                raise ValueError("refusing non-regular Android Workspace unit drop-in directory")
            if not UNIT_NAME.fullmatch(dropin_dir.name[:-2]):
                continue
            for path in sorted(dropin_dir.iterdir()):
                if path.suffix != ".conf":
                    continue
                if path.is_symlink() or not path.is_file():
                    raise ValueError("refusing non-regular Android Workspace unit drop-in")
                rel = path.relative_to(Path(home)).as_posix()
                found.append((path, rel))
    return found


def _run_readonly(runner, args):
    try:
        return runner(args, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None


def preflight(home, *, manual_root=Path("/usr/local/lib/android-workspace"),
              local_bin=Path("/usr/local/bin"), package_root=Path("/usr/lib/android-workspace"),
              package_bin=Path("/usr/bin"), package_unit_dir=Path("/usr/lib/systemd/user"),
              runner=subprocess.run,
              tmux_socket="android"):
    """Read-only inventory and idle gate; never stops or changes a service."""
    home = Path(home).expanduser().resolve(strict=True)
    if not home.is_dir():
        raise ValueError("home must be a directory")
    manual = path_record(manual_root)
    service_dir = home / ".config/systemd/user"
    units = [path_record(service_dir)]
    if service_dir.is_dir() and not service_dir.is_symlink():
        units.extend(path_record(service_dir / unit) for unit in BASE_UNITS)
    units.extend(
        path_record(source)
        for source, rel in unit_files(home)
        if rel not in {".config/systemd/user/" + unit for unit in BASE_UNITS}
    )
    links = app_links(home, local_bin=local_bin, package_bin=package_bin)
    active_units = []
    list_result = _run_readonly(runner, [
        "/usr/bin/systemctl", "--user", "list-units", "--all", "--type=service", "--no-legend", "--plain"
    ])
    service_probe_ok = list_result is not None and list_result.returncode == 0
    if service_probe_ok:
        for line in list_result.stdout.splitlines():
            fields = line.split()
            if not fields:
                continue
            name = fields[0]
            if name not in BASE_UNITS and not re.fullmatch(r"android-workspace@[0-9]+\.service", name):
                continue
            if len(fields) > 2 and fields[2] == "active":
                active_units.append(name)
    tmux_result = _run_readonly(runner, [
        "/usr/bin/tmux", "-L", tmux_socket, "list-sessions", "-F", "#{session_attached}"
    ])
    tmux_probe_ok = tmux_result is not None
    sessions = attached = 0
    if tmux_probe_ok and tmux_result.returncode == 0:
        values = tmux_result.stdout.splitlines()
        # tmux reports the number of attached clients, including both displays.
        if all(re.fullmatch(r"[0-9]{1,6}", value) for value in values):
            sessions = len(values)
            attached = sum(map(int, values))
        else:
            tmux_probe_ok = False
    elif tmux_probe_ok and tmux_result.returncode != 0:
        if "no server running" not in (tmux_result.stderr or "").lower():
            tmux_probe_ok = False
    reasons = []
    if not service_probe_ok:
        reasons.append("user service state could not be verified")
    if active_units:
        reasons.append("Android Workspace services are active")
    if not tmux_probe_ok:
        reasons.append("the Android tmux server state could not be verified")
    elif sessions:
        reasons.append("persistent Android tmux sessions exist; inspect them before switching")
    if attached:
        reasons.append("an Android tmux client is attached")
    return {
        "schema_version": 1,
        "manual_install": manual,
        "packaged_install": path_record(package_root),
        "packaged_commands": [path_record(Path(package_bin) / name) for name in COMMANDS],
        "packaged_units": [path_record(Path(package_unit_dir) / unit) for unit in BASE_UNITS],
        "user_unit_files": units,
        "owned_links": links,
        "active_service_count": len(active_units),
        "tmux_session_count": sessions if tmux_probe_ok else None,
        "attached_client_count": attached if tmux_probe_ok else None,
        "defer": bool(reasons),
        "defer_reasons": reasons,
    }


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def backup(home, destination, apply=False, *, local_bin=Path("/usr/local/bin"),
           package_bin=Path("/usr/bin"), revision="unknown"):
    home, files = selected_files(home)
    files.extend(unit_files(home))
    destination = Path(os.path.abspath(os.path.expanduser(str(destination))))
    if destination.exists() or destination.is_symlink():
        raise ValueError("backup destination already exists; choose a new path")
    if destination == home:
        raise ValueError("backup destination cannot replace the selected home directory")
    if not apply:
        return destination, [{"path": rel, "size": source.stat().st_size, "sha256": sha256(source)}
                             for source, rel in files]
    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="android-workspace-backup-", dir=parent) as temp_name:
        stage = Path(temp_name) / "backup"
        stage.mkdir(mode=0o700)
        records = []
        for source, rel in files:
            target = stage / PurePosixPath(rel)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            before = sha256(source)
            shutil.copyfile(source, target)
            target.chmod(0o600)
            after = sha256(target)
            if before != after:
                raise ValueError("source changed while backing up: " + rel)
            info = source.stat()
            records.append({
                "path": rel,
                "size": target.stat().st_size,
                "sha256": after,
                "source_uid": info.st_uid,
                "source_mode": stat.S_IMODE(info.st_mode),
                "backup_mode": stat.S_IMODE(target.stat().st_mode),
            })
        manifest = {
            "schema_version": 1,
            "kind": "android-workspace-user-state-backup",
            "revision": revision,
            "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "owner_uid": os.getuid() if hasattr(os, "getuid") else None,
            "review_date": None,
            "files": records,
            "owned_links": app_links(home, local_bin=local_bin, package_bin=package_bin),
        }
        (stage / "backup-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                                     encoding="utf-8")
        (stage / "backup-manifest.json").chmod(0o600)
        verify_backup(stage)
        os.rename(stage, destination)
    return destination, records


def verify_backup(destination):
    """Verify every regular backup file against its private manifest."""
    destination = Path(destination)
    if destination.is_symlink() or not destination.is_dir():
        raise ValueError("backup destination is not a regular directory")
    if hasattr(os, "getuid") and destination.stat().st_uid != os.getuid():
        raise ValueError("backup destination is not owned by the current user")
    if stat.S_IMODE(destination.stat().st_mode) & 0o077:
        raise ValueError("backup destination must have private directory permissions")
    manifest_path = destination / "backup-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("backup manifest is missing or not a regular file")
    if stat.S_IMODE(manifest_path.stat().st_mode) & 0o077:
        raise ValueError("backup manifest must have private file permissions")
    try:
        manifest = json.loads(manifest_path.read_text("utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError("backup manifest is not valid JSON") from exc
    if manifest.get("schema_version") != 1 or manifest.get("kind") != "android-workspace-user-state-backup":
        raise ValueError("unsupported Android Workspace backup manifest")
    if not isinstance(manifest.get("files"), list) or not isinstance(manifest.get("owned_links", []), list):
        raise ValueError("backup manifest has invalid record lists")
    seen = set()
    verified = []
    for record in manifest.get("files", []):
        if not isinstance(record, dict):
            raise ValueError("backup manifest contains an invalid file record")
        rel = PurePosixPath(record.get("path", ""))
        if rel.is_absolute() or not rel.parts or ".." in rel.parts or str(rel) in seen:
            raise ValueError("backup manifest contains an unsafe or duplicate path")
        rel_text = str(rel)
        fixed = rel_text in FIXED_STATE or (
            rel.parts[:3] == (".local", "share", "android-workspace")
            and len(rel.parts) == 4 and SOUND_FILE.fullmatch(rel.name)
        )
        unit_file = rel.parts[:3] == (".config", "systemd", "user") and (
            rel.name in BASE_UNITS or (
                len(rel.parts) == 5 and UNIT_NAME.fullmatch(rel.parts[3][:-2])
                and rel.parts[3].endswith(".service.d") and rel.suffix == ".conf"
            )
        )
        if not fixed and not unit_file:
            raise ValueError("backup manifest contains a non-allowlisted file path")
        seen.add(str(rel))
        path = destination.joinpath(*rel.parts)
        parent = path.parent
        while parent != destination:
            if parent.is_symlink() or not parent.is_dir():
                raise ValueError("backup path traverses a non-regular directory: " + str(rel))
            parent = parent.parent
        if path.is_symlink() or not path.is_file():
            raise ValueError("backup file is missing or not regular: " + str(rel))
        if path.stat().st_size != record.get("size") or sha256(path) != record.get("sha256"):
            raise ValueError("backup file failed SHA-256 verification: " + str(rel))
        verified.append(str(rel))
    link_seen = set()
    for record in manifest.get("owned_links", []):
        if (not isinstance(record, dict) or record.get("kind") != "symlink"
                or not isinstance(record.get("target"), str) or not record["target"]
                or not isinstance(record.get("path"), str)):
            raise ValueError("backup manifest contains an invalid link record")
        path = Path(record["path"])
        if not path.is_absolute() or record["path"] in link_seen:
            raise ValueError("backup manifest contains an unsafe or duplicate link path")
        link_seen.add(record["path"])
        if path.name not in COMMANDS and path.name != DESKTOP_FILE and not UNIT_NAME.fullmatch(path.name):
            raise ValueError("backup manifest contains a non-allowlisted link path")
    return manifest


def recovery_plan(destination, home):
    """Describe a no-write restore and flag existing destinations as conflicts."""
    manifest = verify_backup(destination)
    home = Path(home).expanduser().resolve(strict=True)
    items = []
    for record in manifest["files"]:
        rel = PurePosixPath(record["path"])
        target = home.joinpath(*rel.parts)
        items.append({"path": str(rel), "kind": "file", "conflict": target.exists() or target.is_symlink()})
    for record in manifest.get("owned_links", []):
        path = Path(record["path"])
        try:
            rel = path.relative_to(home).as_posix()
        except ValueError:
            rel = "external-link:" + path.name
        target = path
        items.append({"path": rel, "kind": "symlink", "conflict": target.exists() or target.is_symlink()})
    return items


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true", help="inventory app-owned integration paths and check for active work")
    mode.add_argument("--verify-backup", type=Path, metavar="DIR", help="verify a previously created private backup")
    mode.add_argument("--recovery-dry-run", type=Path, metavar="DIR", help="show a no-write recovery plan from a verified backup")
    parser.add_argument("--home", type=Path, default=Path.home(), help="user home to back up (default: current user)")
    parser.add_argument("--backup-dir", type=Path, help="new destination path; existing paths are refused")
    parser.add_argument("--revision", default="unknown", help="revision label for the private backup manifest")
    parser.add_argument("--apply", action="store_true", help="write an additive backup; without this option only show the plan")
    args = parser.parse_args(argv)
    if args.apply and args.backup_dir is None:
        parser.error("--apply requires --backup-dir")
    try:
        if args.preflight:
            print(json.dumps(preflight(args.home), indent=2, sort_keys=True))
            return 0
        if args.verify_backup:
            manifest = verify_backup(args.verify_backup)
            print("Verified backup files: " + str(len(manifest.get("files", []))))
            return 0
        if args.recovery_dry_run:
            plan = recovery_plan(args.recovery_dry_run, args.home)
            for item in plan:
                status = "conflict; will not overwrite" if item["conflict"] else "ready"
                print("Would restore " + item["kind"] + " " + item["path"] + " (" + status + ")")
            print("Dry run only; no files, services, launchers, or links were changed.")
            return 0
        if args.backup_dir is None:
            parser.error("choose --preflight, --verify-backup, --recovery-dry-run, or --backup-dir")
        destination, records = backup(args.home, args.backup_dir, apply=args.apply, revision=args.revision)
    except (OSError, ValueError) as exc:
        print("Android Workspace backup: " + str(exc), file=sys.stderr)
        return 1
    action = "Backed up" if args.apply else "Would back up"
    for record in records:
        print(action + " " + record["path"])
    print(("Backup created at " if args.apply else "Plan only; use --apply to create ") + str(destination))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
