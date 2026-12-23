#!/usr/bin/python3 -Bu
"""Maintain the map of connected Android devices and notify each XFCE display once."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from phones import DeviceError, phones
from registry import associations, ordered
from workspaces import runtime

STATE = runtime() / "connected.json"


def write_json(dest, data):
    with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", delete=False, encoding="utf-8") as tmp:
        json.dump(data, tmp, ensure_ascii=False)
    os.replace(tmp.name, dest)


def read_state():
    try:
        return json.loads(STATE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def info(phone):
    try:
        cmd = """getprop ro.build.version.release
awk '/^MemTotal:/{print $2}' /proc/meminfo
df -k /data | tail -1 | awk '{print $4}'
dumpsys battery | awk '/^ *level:/{print $2; exit}'"""
        data = phone.shell(cmd, timeout=5).stdout.strip().splitlines()
        release = re.sub("[^0-9A-Za-z._-]", "", data[0])[:14]
        text = f"Android {release}  ·  {phone.link_label}"
        if len(data) == 4 and all(v.isdigit() for v in data[1:]):
            text += f"  ·  Battery {int(data[3])}%\n{int(data[1]) / 2**20:.1f} GiB RAM  ·  {int(data[2]) / 2**20:.1f} GiB storage free"
        return text
    except (DeviceError, IndexError, OSError, subprocess.SubprocessError):
        return phone.link_label


def displays():
    seen = set()
    for f in sorted(runtime().glob("display-*.env")):
        values = dict(row.split("=", 1) for row in f.read_text().splitlines() if "=" in row)
        display = values.get("DISPLAY", "")
        bus = values.get("DBUS_SESSION_BUS_ADDRESS", "")
        if (
            not re.fullmatch(":[0-9]+", display)
            or not re.fullmatch(r"unix:[a-zA-Z0-9_:,./=@%+-]+", bus)
            or bus in seen
        ):
            continue
        if not (Path("/tmp/.X11-unix") / ("X" + display[1:])).is_socket():
            continue
        seen.add(bus)
        env = os.environ.copy()
        env.update(
            DISPLAY=display, DBUS_SESSION_BUS_ADDRESS=bus, XAUTHORITY=str(Path.home() / ".Xauthority")
        )
        yield display, env


def send_notification(icon, summary, details):
    for display, env in displays():
        try:
            reply = subprocess.run(
                [
                    "/usr/bin/notify-send",
                    "-p",
                    "-a",
                    "Android Workspace",
                    "-i",
                    "scrcpy",
                    "-c",
                    "device.added",
                    "-t",
                    "8500",
                    summary,
                    details,
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=4,
            )
            receipt = reply.stdout.strip() if reply.returncode == 0 else "unavailable"
            print(f"Phone connection {icon} on {display}, notification {receipt}", flush=True)
        except (OSError, subprocess.SubprocessError):
            print("Notification unavailable on", display, flush=True)


def announce_changes(old, current, selected):
    icons = " ".join(v["emoji"] for v in current.values())
    for name, v in current.items():
        past = old.get(name, {})
        if all(past.get(k) == v[k] for k in ("serial", "tid", "port")):
            continue
        phone = next((p for p in selected if p.tid == v["tid"]), None)
        if phone is None:
            continue
        message = "connected"
        if past.get("serial") == v["serial"] and past.get("via", "USB") != phone.via:
            message = "switched to " + phone.via
        send_notification(
            v["emoji"],
            f"{v['emoji']}  {phone.model} {message}",
            info(phone) + f"\n📱 {icons}   ·   tmux   {name}",
        )


def pending_notices(devices, pending, now):
    # Ignore the very short unauthorized state seen on already approved phones.
    active = set()
    for phone in devices:
        if phone.state not in ("unauthorized", "no permissions"):
            continue
        key = (phone.port, phone.tid, phone.state)
        active.add(key)
        since = pending.setdefault(key, now)
        if since is None or now - since < 4:
            continue
        pending[key] = None
        message = (
            "Unlock the phone and approve USB debugging for this computer."
            if phone.state == "unauthorized"
            else "Check Android USB permissions and reconnect the cable."
        )
        send_notification("🔒", f"🔒  {phone.model} on {phone.link_label}", message)
    for key in set(pending) - active:
        del pending[key]


def collect():
    devices = phones()
    table = associations(devices)
    live = {}
    selected = ordered(table, devices)
    for p in selected:
        entry = table[p.serial]
        if entry["session"] in live:
            continue
        live[entry["session"]] = {
            "serial": p.serial,
            "tid": p.tid,
            "port": p.port,
            "via": p.via,
            "model": p.model,
            "emoji": entry["emoji"],
        }
    return live, devices


def main():
    os.umask(0o077)
    import wireless
    wireless.start()
    announcements = ThreadPoolExecutor(max_workers=2, thread_name_prefix="Phone notification")
    prev = read_state()
    last_error = None
    next_sessions = 0
    pending = {}
    while True:
        try:
            current, devices = collect()
            pending_notices(devices, pending, time.monotonic())
            # A lost USB link deserves an immediate new mDNS lookup, even
            # if the phone was previously in a reconnect cooldown.
            lost_usb = any(
                prior.get("via", "USB") == "USB" and
                current.get(name, {}).get("via") != "USB"
                for name, prior in prev.items()
            )
            if lost_usb:
                wireless.reconnect()
            changed = current != prev
            if changed or not STATE.exists():
                write_json(STATE, current)
            old = prev
            prev = current
            if changed:
                announcements.submit(announce_changes,old,current,devices)
            if changed or time.monotonic() >= next_sessions:
                from mux import ensure

                for name in current:
                    ensure(name)
                next_sessions = time.monotonic() + 12
            last_error = None
        except (OSError, ValueError, DeviceError, subprocess.SubprocessError, RuntimeError) as e:
            if str(e) != last_error:
                print("Phone hub:", e, file=sys.stderr, flush=True)
            last_error = str(e)
        time.sleep(1.4)


if __name__ == "__main__":
    main()
