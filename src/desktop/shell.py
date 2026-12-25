"""SSH on an approved local Android shell transport. No network SSH listener."""
from __future__ import annotations

import contextlib
import io
import logging
import re
import secrets
from pathlib import Path

from .bridge import BridgeError, exact, read_command, stage_file, stream

ROOT = Path(__file__).resolve().parents[2]
HELPERS = ROOT / "helpers"
ARCH = {"arm64-v8a": "arm64", "armeabi-v7a": "arm", "x86": "386",
        "x86_64": "amd64", "riscv64": "riscv64"}


@contextlib.contextmanager
def staged(phone, path, kind):
    if kind not in ("ssh", "screen"):
        raise ValueError("Unknown staged component")
    remote = "/data/local/tmp/aw-" + kind + "-" + secrets.token_hex(16)
    if kind == "screen":
        remote += ".jar"
    try:
        digest = stage_file(phone, path, remote)
        phone.check()
        yield remote, digest
    finally:
        with contextlib.suppress(OSError):
            phone.check()
            read_command(phone.tid, "rm -f " + remote, timeout=3, limit=256)


def check_digest(path, digest):
    return f'test "$(sha256sum {path} | cut -d " " -f 1)" = "{digest}" && '


def client_key():
    import paramiko
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization as ser

    key = Ed25519PrivateKey.generate().private_bytes(
        ser.Encoding.PEM, ser.PrivateFormat.OpenSSH, ser.NoEncryption())
    return paramiko.Ed25519Key.from_private_key(io.StringIO(key.decode("ascii")))


def host_pin(sock):
    line = bytearray()
    for _ in range(160):
        char = exact(sock, 1)
        if char == b"\n":
            break
        line.extend(char)
    match = re.fullmatch(rb"ssh-ed25519 ([a-zA-Z0-9+/]{68})", line)
    if not match:
        raise BridgeError("No Android SSH host key received")
    return match[1].decode("ascii")


@contextlib.contextmanager
def open_shell(phone, size=(80, 24), helpers=HELPERS):
    import paramiko
    if phone.abi not in ARCH or phone.shell_uid != "2000":
        raise BridgeError("SSH requires a supported unprivileged Android shell")
    key = client_key()
    helper = helpers / ("usbssh-" + ARCH[phone.abi])
    with contextlib.ExitStack() as stack:
        with staged(phone, helper, "ssh") as (path, digest):
            command = (check_digest(path, digest) + f"chmod 700 {path} && "
                       f"exec {path} {key.get_base64()}")
            sock = stack.enter_context(stream(phone.tid, "exec:" + command, timeout=15))
            pin = host_pin(sock)
        transport = paramiko.Transport(sock)
        stack.callback(transport.close)
        # Do not send shell details or device identifiers to root loggers.
        logger = logging.getLogger("androidworkspace.transport")
        logger.propagate = False
        if not logger.handlers:
            logger.addHandler(logging.NullHandler())
        transport.set_log_channel(logger.name)
        transport.auth_timeout = 12
        transport.banner_timeout = 12
        transport.start_client(timeout=15)
        host = transport.get_remote_server_key()
        if host.get_name() != "ssh-ed25519" or host.get_base64() != pin:
            raise BridgeError("Android SSH session identity changed")
        transport.auth_publickey("shell", key)
        if not transport.is_authenticated():
            raise BridgeError("Android SSH authentication failed")
        channel = transport.open_session(timeout=10)
        stack.callback(channel.close)
        channel.settimeout(5)
        channel.get_pty(term="xterm-256color", width=size[0], height=size[1])
        channel.invoke_shell()
        yield channel
