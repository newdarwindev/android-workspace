#!/usr/bin/env python3
"""Back up known Android Workspace user state without changing its source."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile


FIXED_STATE = (
    ".config/android-workspace/devices.json",
    ".config/android-workspace/wireless.json",
    ".local/share/android-workspace/id_ed25519",
    ".local/share/android-workspace/id_ed25519.pub",
)
SOUND_FILE = re.compile(r"sound-before-[a-z0-9][a-z0-9-]{0,63}\.json\Z")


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


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def backup(home, destination, apply=False):
    home, files = selected_files(home)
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
            shutil.copyfile(source, target)
            target.chmod(0o600)
            records.append({"path": rel, "size": target.stat().st_size, "sha256": sha256(target)})
        manifest = {"schema_version": 1, "kind": "android-workspace-user-state-backup", "files": records}
        (stage / "backup-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                                     encoding="utf-8")
        (stage / "backup-manifest.json").chmod(0o600)
        os.rename(stage, destination)
    return destination, records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home(), help="user home to back up (default: current user)")
    parser.add_argument("--backup-dir", required=True, type=Path, help="new destination path; existing paths are refused")
    parser.add_argument("--apply", action="store_true", help="write an additive backup; without this option only show the plan")
    args = parser.parse_args(argv)
    try:
        destination, records = backup(args.home, args.backup_dir, apply=args.apply)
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
