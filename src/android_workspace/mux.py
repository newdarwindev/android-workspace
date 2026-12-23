#!/usr/bin/python3 -Bu
"""Create one reusable, independently reconnecting three-pane tmux session per phone."""

import argparse
import fcntl
import os
import re
import subprocess
import sys
from pathlib import Path

from registry import associations
from workspaces import runtime

ROOT = Path(__file__).resolve().parent
CMD = ["/usr/bin/tmux", "-L", "android"]
ROLES = [("shell", "SSH"), ("stats", "System  ·  2.5s"), ("logs", "Logcat  ·  system + crash")]


def env():
    e = os.environ.copy()
    e.pop("TMUX", None)
    e.pop("TMUX_TMPDIR", None)
    return e


def run(*args, check=True):
    result = subprocess.run([*CMD, *args], env=env(), capture_output=True, text=True, timeout=6)
    if check and result.returncode:
        raise RuntimeError("tmux: " + result.stderr.strip()[:180])
    return result


def valid(name):
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", name):
        raise ValueError("Invalid phone session name")


def pane_cmd(name, role):
    return ["/usr/bin/python3", "-Bu", str(ROOT / "pane.py"), name, role]


def ensure(name):
    valid(name)
    with (runtime() / "tmux.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target = "=" + name
        if run("has-session", "-t", target, check=False).returncode:
            # Do not let new-session create an unmanaged server in a race with systemd.
            run("show-options", "-sg", "exit-empty")
            run(
                "new-session",
                "-d",
                "-s",
                name,
                "-n",
                "Android",
                "-x",
                "116",
                "-y",
                "49",
                *pane_cmd(name, "shell"),
            )
            run("set-option", "-t", target + ":", "@phone_session", "1")
        if run("show-options", "-qv", "-t", target + ":", "@phone_session").stdout.strip() != "1":
            raise RuntimeError("Refusing to reuse an unrelated tmux session")
        win = target + ":0"
        rows = run(
            "list-panes", "-t", win, "-F", "#{pane_id} #{pane_dead} #{@android_pane}"
        ).stdout.splitlines()
        byrole = {r.split()[2]: r.split()[:2] for r in rows if len(r.split()) == 3}
        if not byrole and len(rows) == 1:
            byrole["shell"] = rows[0].split()[:2]
        created = False
        for role, title in ROLES:
            if role in byrole:
                pid, dead = byrole[role]
                if dead == "1":
                    run("respawn-pane", "-t", pid, *pane_cmd(name, role))
            else:
                parent = byrole.get("stats", byrole.get("shell", rows[0].split()))[0]
                fraction = {"stats": "59%", "logs": "42%", "shell": "40%"}[role]
                pid = run(
                    "split-window",
                    "-v",
                    "-d",
                    "-P",
                    "-F",
                    "#{pane_id}",
                    "-l",
                    fraction,
                    "-t",
                    parent,
                    *pane_cmd(name, role),
                ).stdout.strip()
                byrole[role] = [pid, "0"]
                created = True
            if not any(r.startswith(pid + " ") and r.endswith(" " + role) for r in rows):
                run("set-option", "-p", "-t", pid, "@android_pane", role)
                run("set-option", "-p", "-t", pid, "@android_role", title)
        if created:
            run("select-pane", "-t", byrole["shell"][0])
    return name


def balance(name):
    """Recover from a resize that left the log pane with only one text row."""
    valid(name)
    win = "=" + name + ":0"
    lines = run("list-panes", "-t", win, "-F",
        "#{pane_id} #{@android_pane} #{pane_height} #{window_zoomed_flag}",
        check=False).stdout.splitlines()
    parts = [r.split() for r in lines]
    if len(parts) != 3 or any(len(row) != 4 or row[3] != "0" for row in parts):
        return
    if [row[1] for row in parts] != ["shell", "stats", "logs"]:
        return
    heights = [int(row[2]) for row in parts]
    h = sum(heights)
    if h < 10:
        return
    logs = max(3, round(h * .24))
    stats = max(4, round(h * .36))
    shell = h - logs - stats
    if any(abs(a - b) > 1 for a,b in zip(heights,(shell,stats,logs))):
        run("resize-pane", "-t", parts[2][0], "-y", str(logs), ";",
            "resize-pane", "-t", parts[0][0], "-y", str(shell), check=False)


def attach_args(name):
    valid(name)
    return [str(ROOT / "mux.py"), name]


def size_client(pid, active):
    lines = run("list-clients", "-F", "#{client_pid} #{client_tty} #{client_flags}", check=False).stdout
    for line in lines.splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[0] != str(pid):
            continue
        ignored = "ignore-size" in line
        if ignored == active:
            run(
                "refresh-client",
                "-t",
                fields[1],
                "-f",
                "!ignore-size" if active else "ignore-size",
                check=False,
            )
        return True
    return False


def zoom(name, role):
    valid(name)
    target = "=" + name + ":0"
    rows = run(
        "list-panes",
        "-t",
        target,
        "-F",
        "#{pane_id} #{@android_pane} #{pane_active} #{window_zoomed_flag}",
        check=False,
    ).stdout
    for line in rows.splitlines():
        fields = line.split()
        if len(fields) != 4 or fields[1] != role:
            continue
        pid, _, selected, zoomed = fields
        if zoomed == "1":
            run("resize-pane", "-Z", "-t", pid, check=False)
            if selected == "1":
                run("select-pane", "-t", target + ".0", check=False)
                return
        run("select-pane", "-t", pid, ";", "resize-pane", "-Z", "-t", pid, check=False)
        return


def attach(name):
    valid(name)
    ensure(name)
    os.execve(CMD[0], [*CMD, "attach-session", "-t", "=" + name], env())


def main():
    parser = argparse.ArgumentParser(
        prog="android-tmux",
        description="Attach to an Android phone’s saved SSH, diagnostics and logcat panes.",
    )
    parser.add_argument("phone", nargs="?", help="Emoji or session name")
    parser.add_argument("--list", action="store_true", help="List saved sessions and connection status")
    a = parser.parse_args()
    table = associations([])
    if a.list or not a.phone:
        from hub import read_state

        current = read_state()
        for entry in table.values():
            name = entry["session"]
            state = current[name].get("via", "USB") if name in current else "offline"
            print(f"{entry['emoji']}  {name:<28} {state:8}  {entry.get('model', '')}")
        return 0
    for entry in table.values():
        if a.phone in [entry["emoji"], entry["session"]]:
            attach(entry["session"])
    raise ValueError("Unknown phone. Run android-tmux --list.")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)
