#!/usr/bin/python3 -Bu
"""Bind a single authenticated OpenSSH connection to an authorized Android transport."""

import argparse
import base64
import hashlib
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from phones import ADB, BIN, DeviceError, adb_env, choose, phones
from registry import associations, ordered
from ssh_config import ensure_client_key
from workspaces import runtime

CLIENT = Path.home() / ".local/share/android-workspace/id_ed25519"
ARCH = {
    "arm64-v8a": "arm64",
    "armeabi-v7a": "arm",
    "x86": "386",
    "x86_64": "amd64",
    "riscv64": "riscv64",
}


def pin():
    # OpenSSH runs both commands as direct children. Bind to the calling ssh
    # process, so two phones or concurrent connections never share a host key.
    return runtime() / ("hostkey-" + str(os.getppid()))


def known(reason):
    if reason == "HOSTNAME":
        path = pin()
        if not path.is_file():
            raise DeviceError("No Android host key for this SSH session.")
        sys.stdout.write(path.read_text("ascii"))


def public_bytes(data):
    fields = data.split()
    if (
        len(fields) < 2
        or fields[0] != "ssh-ed25519"
        or not re.fullmatch("[A-Za-z0-9+/]{68}", fields[1])
        or not base64.b64decode(fields[1]).startswith(b"\0\0\0\x0bssh-ed25519\0\0\0\x20")
    ):
        raise DeviceError("Invalid SSH public key.")
    return fields[1]


def proxy(tid, expected=None):
    os.umask(0o077)
    phone = choose(phones(all_links=tid is not None), tid=tid)
    phone.verify()
    if expected and hashlib.sha256(phone.serial.encode()).hexdigest() != expected:
        raise DeviceError("The phone changed. Select the authorized device again.")
    meta = phone.shell("id -u; getprop ro.product.cpu.abi").stdout.strip().splitlines()
    if len(meta) != 2 or meta[0] != "2000":
        raise DeviceError("SSH requires a standard Android shell, uid 2000.")
    if meta[1] not in ARCH:
        raise DeviceError("Unsupported Android CPU. Use the USB ADB shell instead.")
    ensure_client_key(CLIENT)
    key = public_bytes(CLIENT.with_suffix(".pub").read_text("ascii"))
    binary = BIN / ("usbssh-" + ARCH[meta[1]])
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    remote = "/data/local/tmp/aw-ssh-" + secrets.token_hex(16)
    hostfile = pin()
    child = None
    launched = False

    def interrupt(*_args):
        raise SystemExit(1)

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        if phone.wireless_target:
            from cache_helper import stage
            stage(phone, binary, remote)
        else:
            phone.call("push", str(binary), remote, timeout=25)
        # Verify the exact executable before running it. It removes its own
        # temporary name before the SSH handshake and never binds a socket.
        cmd = (
            f'if [ "$(sha256sum {remote} | cut -d " " -f 1)" = "{digest}" ] && '
            f"chmod 700 {remote}; then exec {remote} {key}; fi; "
            f"rm -f {remote}; exit 1"
        )
        child = subprocess.Popen(
            [ADB, "-t", phone.tid, "shell", "-T", "-e", "none", cmd],
            stdout=subprocess.PIPE,
            bufsize=0,
            env=adb_env(),
        )
        host = public_bytes(child.stdout.readline(160).decode("ascii"))
        launched = True
        # The first line is the fresh public host key sent on this very same
        # authorized ADB channel. OpenSSH checks it before public-key login.
        with tempfile.NamedTemporaryFile(dir=runtime(), mode="w", delete=False) as temp:
            temp.write("android-usb ssh-ed25519 " + host + "\n")
        os.replace(temp.name, hostfile)
        shutil.copyfileobj(child.stdout, sys.stdout.buffer, 65536)
        sys.stdout.buffer.flush()
        return child.wait(timeout=3)
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        hostfile.unlink(missing_ok=True)
        if child and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if not launched:
            try:
                phone.shell("rm -f " + remote, timeout=3, check=False)
            except (OSError, subprocess.TimeoutExpired):
                pass


def ssh_args(phone, command=None):
    # Transport IDs are validated decimals. Never interpolate a device serial.
    identity = hashlib.sha256(phone.serial.encode()).hexdigest()
    ensure_client_key(CLIENT)
    script = Path(__file__).resolve()
    proxy = shlex.join(["/usr/bin/python3", "-B", str(script), "proxy", phone.tid, identity])
    known_hosts = shlex.join(["/usr/bin/python3", "-B", str(script), "known", "%I"])
    return [
        "/usr/bin/ssh",
        "-F",
        "/dev/null",
        "-o",
        "User=shell",
        "-o",
        f"IdentityFile={CLIENT}",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "PreferredAuthentications=publickey",
        "-o",
        "PasswordAuthentication=no",
        "-o",
        "KbdInteractiveAuthentication=no",
        "-o",
        "HostKeyAlias=android-usb",
        "-o",
        f"KnownHostsCommand={known_hosts}",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "GlobalKnownHostsFile=/dev/null",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "HostKeyAlgorithms=ssh-ed25519",
        "-o",
        "CheckHostIP=no",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        f"ProxyCommand={proxy}",
        "android",
        *(command or []),
    ]


def main():
    if sys.argv[1:2] == ["known"] and len(sys.argv) == 3:
        return known(sys.argv[2])
    if sys.argv[1:2] == ["proxy"] and len(sys.argv) in [2, 3, 4]:
        return proxy(
            sys.argv[2] if len(sys.argv) >= 3 else None, sys.argv[3] if len(sys.argv) == 4 else None
        )
    parser = argparse.ArgumentParser(
        prog="android-ssh", description="Open a USB or paired Wi-Fi Android shell using OpenSSH."
    )
    parser.add_argument("--list", action="store_true", help="List active phone connections")
    parser.add_argument("--wifi", action="store_true", help="Use only a verified Wi-Fi connection, even with USB plugged in")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-e", "--emoji", help="Select a phone by its saved emoji")
    group.add_argument("-s", "--serial", help="Select one device serial if multiple phones are attached")
    parser.add_argument(
        "command", nargs=argparse.REMAINDER, help="Remote command, or omit for an interactive session"
    )
    args = parser.parse_args()
    found = phones(wifi_only=args.wifi)
    table = associations(found)
    if args.list:
        for p in ordered(table, found) + [p for p in found if p.state != "device"]:
            icon = table.get(p.serial, {}).get("emoji", "…")
            session = table.get(p.serial, {}).get("session", "-")
            print(
                f"{icon}  {p.serial.encode('unicode_escape').decode('ascii')}\t{p.state}\t{p.model}\t{p.link_label}\t{session}"
            )
        if not found:
            print("No matching Android transports found.")
        return 0
    if args.emoji:
        keys = [k for k, v in table.items() if v["emoji"] == args.emoji]
        if len(keys) != 1:
            raise DeviceError("Unknown emoji. Run android-ssh --list.")
        args.serial = keys[0]
    phone = choose(found, serial=args.serial)
    argv = ssh_args(phone, args.command)
    os.execv(argv[0], argv)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, UnicodeError, ValueError, DeviceError, subprocess.SubprocessError) as e:
        print("Android SSH:", e, file=sys.stderr)
        sys.exit(1)
