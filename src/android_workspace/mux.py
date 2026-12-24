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
    """Fit the three existing panes to the actual tmux client, preserving zoom."""
    valid(name)
    win = "=" + name + ":0"
    lines = run(
        "list-panes", "-t", win, "-F",
        "#{pane_id} #{@android_pane} #{pane_width} #{pane_height} "
        "#{window_zoomed_flag} #{window_width} #{window_height}",
        check=False,
    ).stdout.splitlines()
    parts = [r.split() for r in lines]
    if len(parts) != 3 or any(len(row) != 7 or row[4] != "0" for row in parts):
        return
    if [row[1] for row in parts] != ["shell", "stats", "logs"]:
        return
    width, height = map(int, parts[0][5:])
    shell, stats, logs = (row[0] for row in parts)
    # Cells are roughly twice as tall as they are wide. Only split across
    # a landscape terminal, leaving at least 44 columns for the gauges.
    # Each pane uses one title row.
    if width >= 100 and height >= 16 and width >= height * 2.5:
        left = round((width - 1) * 0.55)
        top = min(21, round((height - 2) * 0.55))
        if int(parts[0][2]) == left and int(parts[1][3]) == top:
            return
        run("select-layout", "-t", win, "main-vertical", ";",
            "resize-pane", "-t", shell, "-x", str(left), ";",
            "resize-pane", "-t", stats, "-y", str(top), check=False)
    elif height >= 13:
        rows = height - 3
        bottom = max(3, round(rows * 0.25))
        middle = min(21, max(4, round(rows * 0.35)))
        top = rows - middle - bottom
        if all(int(p[2]) == width and int(p[3]) == h for p, h in zip(parts, (top, middle, bottom))):
            return
        run("select-layout", "-t", win, "even-vertical", ";",
            "resize-pane", "-t", logs, "-y", str(bottom), ";",
            "resize-pane", "-t", shell, "-y", str(top), check=False)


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


def pane_states():
    """Read selection and zoom for every phone in one tmux request."""
    result = run(
        "list-windows", "-a", "-f", "#{==:#{window_index},0}",
        "-F", "#{session_name} #{@android_pane} #{window_zoomed_flag}",
        check=False,
    )
    states = {}
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) == 3:
            name, role, zoomed = fields
            states[name] = (role, zoomed == "1")
    return states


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
