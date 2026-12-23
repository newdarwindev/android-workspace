#!/usr/bin/python3 -Bu
"""Use a verified local copy for scrcpy's single standard wireless push."""

import hashlib
import os
import secrets
import subprocess
import sys
from pathlib import Path

from cache_helper import payload
from phones import ADB, DeviceError, phones

SERVER = Path("/usr/share/scrcpy/scrcpy-server")
REMOTE = "/data/local/tmp/scrcpy-server.jar"


def install_server(phone):
    # Saved over USB, no credentials or settings. A package upgrade changes
    # both digests, so an older server can never substitute for the current one.
    _, digest, path = payload(SERVER, SERVER.stat().st_mtime_ns)
    actual = hashlib.sha256(SERVER.read_bytes()).hexdigest()
    temp = "/data/local/tmp/aw-screen-" + secrets.token_hex(12)
    command = (
        f'test -f {path} && test ! -L {path} || exit 46; '
        f'test "$(sha256sum {path} | cut -d " " -f 1)" = "{digest}" || exit 46; '
        'umask 077; set -C; '
        f"trap 'rm -f {temp}' EXIT; "
        f"gzip -dc {path} > {temp} && "
        f'test "$(sha256sum {temp} | cut -d " " -f 1)" = "{actual}" && '
        f"chmod 600 {temp} && test ! -d {REMOTE} && mv -f {temp} {REMOTE}"
    )
    r = phone.shell(command, timeout=32, check=False)
    if r.returncode not in (0, 46):
        raise DeviceError("Could not verify the scrcpy server on this phone.")
    return r.returncode == 0


def main():
    args = sys.argv[1:]
    if len(args) == 5 and args[0] == "-s" and args[2:] == ["push", str(SERVER), REMOTE]:
        phone = next((p for p in phones(wifi_only=True) if p.selector == args[1]), None)
        if not phone:
            raise DeviceError("Wireless phone is no longer connected.")
        if install_server(phone):
            return
        # A missing or stale archive falls back to the normal scrcpy upload.
    os.execv(ADB, [ADB, *args])


if __name__ == "__main__":
    try:
        main()
    except subprocess.TimeoutExpired:
        print("Android mirror: the wireless connection timed out.", file=sys.stderr)
        sys.exit(1)
    except (DeviceError, OSError, TimeoutError) as e:
        print("Android mirror:", e, file=sys.stderr)
        sys.exit(1)
