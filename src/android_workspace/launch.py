#!/usr/bin/python3 -B
"""Manage the Android desktop for the invoking XFCE session only."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from workspaces import runtime


def main():
    parser = argparse.ArgumentParser(
        prog="android-workspace", description="Open the Android workspace on this XFCE desktop."
    )
    action = parser.add_mutually_exclusive_group()
    for switch, text in [
        ("autostart", "Start quietly on this display"),
        ("stop", "Stop on this display until next login"),
        ("restart", "Restart this display’s supervisor"),
        ("status", "Show the supervisor and connected phones"),
    ]:
        action.add_argument("--" + switch, action="store_true", help=text)
    args = parser.parse_args()
    display = os.environ.get("DISPLAY", "")
    match = re.fullmatch(r":([0-9]+)(?:\.0)?", display)
    if not match:
        raise SystemExit("Run this on an XFCE X11 desktop. The command ssh android works without X11.")
    number = match.group(1)
    unit = "android-workspace@" + number + ".service"

    def ctl(*cmd, check=True):
        return subprocess.run(["/usr/bin/systemctl", "--user", *cmd, unit], check=check).returncode

    if args.stop:
        return ctl("stop")
    if args.status:
        ctl("is-active", check=False)
        return subprocess.run(["/usr/local/bin/android-ssh", "--list"]).returncode
    bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    authority = os.environ.get("XAUTHORITY") or str(Path.home() / ".Xauthority")
    if not re.fullmatch(r"unix:[a-zA-Z0-9_:,./=@%+-]+", bus):
        raise SystemExit("A local XFCE D-Bus session is required")
    if not re.fullmatch(r"/[a-zA-Z0-9_./@+-]+", authority):
        raise SystemExit("Unexpected Xauthority file path")
    dest = runtime() / ("display-" + number + ".env")
    body = f"DISPLAY=:{number}\nXAUTHORITY={authority}\nDBUS_SESSION_BUS_ADDRESS={bus}\n"
    different = dest.exists() and dest.read_text() != body
    with tempfile.NamedTemporaryFile(dir=runtime(), mode="w", delete=False) as f:
        f.write(body)
    os.replace(f.name, dest)
    ctl("restart" if different or args.restart else "start")
    if not args.autostart and not args.restart:
        from workspaces import Desktop, slot

        desktop = Desktop()
        for _ in range(30):
            n = slot(desktop.names())
            if n is not None:
                desktop.go(n)
                break
            time.sleep(0.12)
        # Avoid signalling an interpreter that has not installed handlers.
        for _ in range(25):
            pid = subprocess.check_output(
                ["/usr/bin/systemctl", "--user", "show", unit, "--property=MainPID", "--value"],
                text=True,
            ).strip()
            if pid.isdigit() and pid != "0":
                try:
                    state = (Path("/proc") / pid / "status").read_text()
                    mask = int(re.search(r"^SigCgt:\s*(\w+)", state, re.M).group(1), 16)
                    if mask & (1 << 9):
                        ctl("kill", "--kill-whom=main", "--signal=USR1")
                        break
                except OSError:
                    pass
            time.sleep(0.16)
    return 0


if __name__ == "__main__":
    sys.exit(main())
