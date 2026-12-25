"""Store display names and icons privately, separate from ADB pairing data."""
from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path

from .bridge import clean_name, identity

ID = re.compile(r"[a-f0-9]{64}")
ICONS = "🦊 🐼 🐸 🐯 🐳 🐨 🐙 🦉 🐵 🦁 🦄 🦋 🐢 🐬 🦖 🐝 🐶 🐱 🐰 🦜 🦩 🦀 🐌 🦔 🐘 🐇 🦒 🐦 🐟 🐴 🐮 🐲 🦎 🐊 🦈 🐧 🐠 🦥 🦕 🐿️ 🥝 🍊 🍋 🍇 🍒 🍉 🍑 🍍 🍓 🥑 🍄 🌵 🌻 🌲 🌴 🪷 🌈 🌙 ☀️ ⭐ ⚡ 🍀 🪐 🚀 🛸 🎈 🎲 🎯 🎸 🎧 🚲 🚗 🚂 ⛵ 🛶".split()


def private_dir():
    if os.name == "nt":
        local = Path(os.environ["LOCALAPPDATA"])
        if (Path(__file__).resolve().parents[2] / "android-workspace-package.json").is_file():
            return local / "AndroidWorkspace" / "Portable"
        return local / "Android Workspace" / "Profile"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "android-workspace"


def read_json(path, default):
    if not path.exists():
        return default
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("Unexpected local preference file")
    return json.loads(path.read_text("utf-8"))


def save_json(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("A regular preferences directory is required")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".aw-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(obj, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def valid_icon(value):
    return (isinstance(value, str) and 0 < len(value) <= 16 and value not in ("📱", "📴")
            and any(unicodedata.category(c) == "So" for c in value)
            and all(unicodedata.category(c) in ("So", "Sk", "Mn", "Me")
                    or c == "\u200d" for c in value))


def validate(table):
    if not isinstance(table, dict):
        raise ValueError("Invalid identity table")
    used = set()
    for key, value in table.items():
        if (not ID.fullmatch(key) or not isinstance(value, dict)
                or set(value) != {"name", "emoji"} or not valid_icon(value["emoji"])
                or value["emoji"] in used or not isinstance(value["name"], str)
                or not 0 < len(value["name"]) <= 64
                or any(unicodedata.category(c).startswith("C") for c in value["name"])):
            raise ValueError("A unique icon and a display name are required per phone")
        used.add(value["emoji"])
    return table


def from_legacy(table):
    """Derive a display-only map. Never copy wireless enrollment or session files."""
    return validate({identity(serial): {
        "emoji": row["emoji"],
        "name": row.get("name") or clean_name(row.get("model") or "Android"),
    } for serial, row in table.items()})


class Profiles:
    def __init__(self, folder=None):
        self.folder = folder or private_dir()
        self.path = self.folder / "identities.json"
        self.ui_path = self.folder / "dashboard.json"
        self.table = validate(read_json(self.path, {}))
        self.ui = read_json(self.ui_path, {})
        if not isinstance(self.ui, dict) or not isinstance(self.ui.get("devices", {}), dict):
            raise ValueError("Invalid dashboard preferences")
        legacy = self.folder / "devices.json"
        if legacy.is_file() and not self.path.exists():
            self.merge(from_legacy(read_json(legacy, {})))

    def merge(self, items):
        combined = self.table.copy()
        for key, item in validate(items).items():
            if key in combined and combined[key] != item:
                raise ValueError("An existing phone has different display preferences")
            combined[key] = item
        validate(combined)
        if self.table != combined:
            save_json(self.path, combined)
            self.table = combined

    def import_map(self, items):
        """An explicit import overrides confirmed identities with a recoverable backup."""
        items = validate(items)
        merged = dict(self.table)
        merged.update(items)
        reserved = {row["emoji"] for row in items.values()}
        used = reserved | {row["emoji"] for row in self.table.values()}
        for key in self.table.keys() - items.keys():
            if merged[key]["emoji"] in reserved:
                icon = next((x for x in ICONS if x not in used), None)
                if icon is None:
                    raise ValueError("Free a duplicate icon before importing")
                used.add(icon)
                merged[key] = dict(merged[key], emoji=icon)
        if validate(merged) == self.table:
            return
        if self.table:
            from uuid import uuid4
            save_json(self.folder / ("identities.before-" + uuid4().hex + ".json"), self.table)
        save_json(self.path, merged)
        self.table = merged

    def rename(self, key, details):
        if key not in self.table or not isinstance(details, dict):
            raise ValueError("Select an enrolled phone")
        updated = self.table.copy()
        updated[key] = dict(details)
        validate(updated)
        if not updated[key]["name"].strip():
            raise ValueError("A display name is required")
        save_json(self.path, updated)
        self.table = updated

    def move(self, key, direction, visible):
        if key not in self.table or direction not in (-1, 1):
            raise ValueError("Invalid move")
        keys = list(self.table)
        active = [k for k in keys if k in visible]
        if key not in active:
            return
        index = active.index(key) + direction
        if not 0 <= index < len(active):
            return
        a, b = keys.index(key), keys.index(active[index])
        keys[a], keys[b] = keys[b], keys[a]
        updated = {k: self.table[k] for k in keys}
        save_json(self.path, updated)
        self.table = updated

    def assign(self, devices):
        used = {v["emoji"] for v in self.table.values()}
        new = {}
        for phone in devices:
            if phone.id in self.table or phone.id in new:
                continue
            icon = next((e for e in ICONS if e not in used), None)
            if not icon:
                icon = next(a + b for a in ICONS for b in ICONS if a + b not in used)
            used.add(icon)
            new[phone.id] = {"emoji": icon, "name": phone.name}
        if new:
            self.merge(new)

    def remember(self, settings):
        """Keep a disconnected phone's pane and keyboard choices across reconnects."""
        updated = {"zoom_id": settings.get("zoom_id"), "devices": dict(self.ui.get("devices", {}))}
        updated["devices"].update(settings.get("devices", {}))
        if updated != self.ui:
            save_json(self.ui_path, updated)
            self.ui = updated
