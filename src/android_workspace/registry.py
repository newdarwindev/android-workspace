"""Private, user-editable device serial to emoji association table."""

import fcntl
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path

from workspaces import runtime

TABLE = Path.home() / ".config/android-workspace/devices.json"
ICONS = "🦊 🐼 🐸 🐯 🐳 🐨 🐙 🦉 🐵 🦁 🦄 🦋 🐢 🐬 🦖 🐝 🐶 🐱 🐰 🦜 🦩 🦀 🐌 🦔 🐘 🐇 🦒 🐦 🐟 🐴 🐮 🐲 🦎 🐊 🦈 🐧 🐠 🦥 🦕 🐿️ 🥝 🍊 🍋 🍇 🍒 🍉 🍑 🍍 🍓 🥑 🍄 🌵 🌻 🌲 🌴 🪷 🌈 🌙 ☀️ ⭐ ⚡ 🍀 🪐 🚀 🛸 🎈 🎲 🎯 🎸 🎧 🚲 🚗 🚂 ⛵ 🛶".split()


def icon_ok(emoji):
    return (
        isinstance(emoji, str)
        and 0 < len(emoji) <= 16
        and emoji not in ("📱", "📴")
        and any(unicodedata.category(c) == "So" for c in emoji)
        and all(unicodedata.category(c) in ("So", "Sk", "Mn", "Me") or c == "\u200d" for c in emoji)
    )


def validate(table):
    if not isinstance(table, dict):
        raise ValueError("Expected a JSON object in devices.json")
    used = set()
    for v in table.values():
        if not isinstance(v, dict) or not icon_ok(v.get("emoji")) or v["emoji"] in used:
            raise ValueError("A unique emoji is required for each phone in devices.json")
        used.add(v["emoji"])


def assign_names(table):
    used = set()
    for entry in table.values():
        slug = entry.get("session", "")
        if slug:
            if not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", slug) or slug in used:
                raise ValueError("Use a unique lowercase tmux name in devices.json")
            used.add(slug)
    for entry in table.values():
        if not entry.get("session"):
            base = (
                re.sub("[^a-z0-9]+", "-", str(entry.get("model", "Android")).lower())[:42].strip("-")
                or "android"
            )
            slug = base
            i = 2
            while slug in used:
                slug = f"{base}-{i}"
                i += 1
            entry["session"] = slug
            used.add(slug)


def assign(table, items):
    validate(table)
    used = {v["emoji"] for v in table.values()}
    for p in items:
        if p.state != "device" or p.serial in table:
            continue
        emoji = next((e for e in ICONS if e not in used), None)
        if not emoji:
            emoji = next(a + b for a in ICONS for b in ICONS if a + b not in used)
        table[p.serial] = {"emoji": emoji, "model": p.model}
        used.add(emoji)
    assign_names(table)
    return table


def associations(items, path=TABLE):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Use a regular devices.json file")
    with (runtime() / "devices.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        table = json.loads(path.read_text("utf-8")) if path.exists() else {}
        before = json.dumps(table, ensure_ascii=False)
        assign(table, items)
        if before != json.dumps(table, ensure_ascii=False):
            with tempfile.NamedTemporaryFile(
                dir=path.parent, mode="w", encoding="utf-8", delete=False
            ) as tmp:
                json.dump(table, tmp, ensure_ascii=False, indent=2)
                tmp.write("\n")
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
    return table


def ordered(table, items):
    order = {serial: n for n, serial in enumerate(table)}
    return sorted(
        [p for p in items if p.state == "device"], key=lambda p: order.get(p.serial, len(table))
    )


def icons(table, items):
    return " ".join(table[p.serial]["emoji"] for p in ordered(table, items))
