"""Only use transport IDs authorized on this computer's local ADB server."""
from __future__ import annotations

import hashlib
import os
import re
import socket
import struct
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

ENDPOINT = ("127.0.0.1", 5037)
ID = re.compile(r"[1-9][0-9]{0,18}")
SERIAL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,125}")
TLS = re.compile(r"(adb-[a-zA-Z0-9_.-]+)\._adb-tls-connect\._tcp(?:\.local)?\.?")
META = (
    "getprop ro.serialno; getprop ro.build.version.release; "
    "getprop ro.product.cpu.abi; getprop ro.product.model; "
    "getprop ro.adb.secure; settings get global adb_wifi_enabled; "
    "id -u; if test -w /dev/uhid; then echo yes; else echo no; fi"
)


class BridgeError(OSError):
    """The local device state changed or ADB declined the request."""


def exact(sock, size):
    if size < 0 or size > 16 * 1024 * 1024:
        raise BridgeError("Unexpected packet length")
    chunks = bytearray()
    while len(chunks) < size:
        part = sock.recv(size - len(chunks))
        if not part:
            raise BridgeError("Stream closed")
        chunks.extend(part)
    return bytes(chunks)


def _reply(sock):
    try:
        return exact(sock, int(exact(sock, 4), 16))
    except ValueError as exc:
        raise BridgeError("Malformed ADB response") from exc


def _request(sock, service):
    msg = service.encode("utf-8")
    if not 0 < len(msg) <= 65535:
        raise BridgeError("Invalid service request")
    sock.sendall(f"{len(msg):04x}".encode("ascii") + msg)
    status = exact(sock, 4)
    if status == b"FAIL":
        _reply(sock)  # Never log raw device or transport identifiers.
        raise BridgeError("ADB service unavailable")
    if status != b"OKAY":
        raise BridgeError("Unexpected ADB response")


def local_query(service):
    with socket.create_connection(ENDPOINT, timeout=5) as sock:
        _request(sock, service)
        return _reply(sock).decode("utf-8", "replace")


def ensure_server():
    """Start installed Android platform tools only when necessary."""
    try:
        local_query("host:version")
        return
    except ConnectionRefusedError:
        pass
    if Path("/.flatpak-info").exists():
        raise BridgeError("Start the host ADB server in Desktop Mode, then retry.")
    if os.name == "nt":
        local = Path(os.environ["LOCALAPPDATA"]) / "Android"
        choices = [local / "platform-tools/adb.exe", local / "Sdk/platform-tools/adb.exe"]
    else:
        choices = [Path("/usr/bin/adb"), Path("/usr/local/bin/adb")]
    adb = next((p for p in choices if p.is_file()), None)
    if not adb:
        filename = "adb.exe" if os.name == "nt" else "adb"
        adb = next((Path(p) / filename for p in os.get_exec_path()
                    if os.path.isabs(p) and (Path(p) / filename).is_file()), None)
    if not adb:
        raise BridgeError("Install Android SDK Platform-Tools and retry.")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ADB_", "ANDROID_ADB_", "ANDROID_SERIAL"))}
    subprocess.run([str(adb), "start-server"], env=env, check=True, timeout=15,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    local_query("host:version")


def stream(tid, service, timeout=8):
    if not ID.fullmatch(tid):
        raise BridgeError("Select an authorized phone")
    sock = socket.create_connection(ENDPOINT, timeout=timeout)
    try:
        _request(sock, "host:transport-id:" + tid)
        _request(sock, service)
        return sock
    except BaseException:
        sock.close()
        raise


def read_command(tid, command, timeout=8, limit=512 * 1024):
    with stream(tid, "exec:" + command, timeout) as sock:
        data = bytearray()
        deadline = time.monotonic() + timeout
        while True:
            rest = deadline - time.monotonic()
            if rest <= 0:
                raise TimeoutError("Android query timeout")
            sock.settimeout(rest)
            chunk = sock.recv(16384)
            if not chunk:
                return data.decode("utf-8", "replace")
            data.extend(chunk)
            if len(data) > limit:
                raise BridgeError("Oversize Android response")


def identity(serial):
    if not SERIAL.fullmatch(serial):
        raise BridgeError("The phone has no stable identity")
    return hashlib.sha256(serial.encode()).hexdigest()


def clean_name(text):
    return re.sub(r"[^ \w().+/-]", "", text.replace("_", " "))[:64].strip() or "Android"


@dataclass(frozen=True)
class Link:
    tid: str
    selector: str = field(repr=False)
    wifi: bool = False
    service: str = field(default="", repr=False)


@dataclass(frozen=True)
class Device:
    link: Link
    id: str = field(repr=False)
    name: str
    android: str
    abi: str
    hid: bool
    shell_uid: str = "2000"

    @property
    def tid(self):
        return self.link.tid

    @property
    def wifi(self):
        return self.link.wifi

    def check(self):
        serial = read_command(self.tid, "getprop ro.serialno", limit=256).strip()
        if identity(serial) != self.id:
            raise BridgeError("The selected phone has changed")


def tls_services(raw):
    """Use only ADB's own TLS-connect advertisements, never a pairing endpoint."""
    result = {}
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) != 3 or fields[1].rstrip(".") != "_adb-tls-connect._tcp":
            continue
        name, _, address = fields
        if not re.fullmatch(r"adb-[a-zA-Z0-9_.-]{1,180}", name):
            continue
        if address.endswith(":5555"):
            continue
        result.setdefault(address, set()).add(name)
    return {k: next(iter(v)) for k, v in result.items() if len(v) == 1}


def parse_transports(raw, advertised=None):
    """Ignore offline devices, emulators, legacy TCP and unapproved phones."""
    found = []
    pending = 0
    for line in raw.splitlines():
        row = line.split()
        if len(row) < 3 or row[0] == "List" or row[0].startswith(("emulator-", "-", "*")):
            continue
        selector, state = row[:2]
        if state in {"unauthorized", "no"}:
            pending += 1
        attrs = dict(part.split(":", 1) for part in row[2:] if ":" in part)
        tid = attrs.get("transport_id", "")
        if state != "device" or not ID.fullmatch(tid):
            continue
        match = TLS.fullmatch(selector)
        service = match[1] if match else (advertised or {}).get(selector)
        if service and not selector.endswith(":5555"):
            found.append(Link(tid, selector, True, service))
        elif SERIAL.fullmatch(selector) and "_adb-" not in selector and not selector.startswith("adb-"):
            # Windows USB may omit the Linux topology field. Verify exact serial as well.
            found.append(Link(tid, selector))
    return found, pending


def inspect_phone(link):
    fields = read_command(link.tid, META, timeout=10, limit=4096).splitlines()
    if len(fields) != 8:
        raise BridgeError("Incomplete device information")
    serial, android, abi, model, secure, wireless, uid, hid = (s.strip() for s in fields)
    key = identity(serial)
    if link.wifi:
        if (secure != "1" or wireless != "1" or not re.fullmatch(
                "adb-" + re.escape(serial) + "-[a-zA-Z0-9_-]{4,32}", link.service)):
            raise BridgeError("Wireless identity did not match an authorized TLS service")
    elif serial != link.selector:
        raise BridgeError("Unexpected USB identity")
    return Device(link, key, clean_name(model), clean_name(android), abi, hid == "yes", uid)


def select_devices(devices):
    selected = {}
    for dev in devices:
        if dev.id not in selected or (selected[dev.id].wifi and not dev.wifi):
            selected[dev.id] = dev
    return selected


class LocalDevices:
    """Only inspect already authorized transports known to local platform tools."""

    def __init__(self):
        self.cache = {}

    def discover(self):
        try:
            raw = local_query("host:devices-l")
        except OSError:
            self.cache.clear()
            raise
        ads = {}
        if any(":" in ln.split()[0] for ln in raw.splitlines() if ln.split()):
            try:
                ads = tls_services(local_query("host:mdns:services"))
            except OSError:
                pass
        links, pending = parse_transports(raw, ads)
        fresh = {}
        now = time.monotonic()
        for link in links:
            old = self.cache.get(link)
            if old and old[0] > now:
                fresh[link] = old
                continue
            try:
                fresh[link] = (now + (12 if link.wifi else 60), inspect_phone(link))
            except OSError:
                pending += 1
        self.cache = fresh
        return [data[1] for data in fresh.values()], pending


def stage_file(phone, path, remote):
    """Send one application-owned file with ADB sync. Verify bytes before use."""
    if not re.fullmatch(r"/data/local/tmp/aw-(?:screen|ssh)-[a-f0-9]{32}(?:\.jar)?", remote):
        raise BridgeError("Unexpected staging destination")
    phone.check()
    dest = (remote + ",33152").encode("ascii")
    digest = hashlib.sha256()
    with path.open("rb") as src, stream(phone.tid, "sync:", 30) as sock:
        sock.sendall(b"SEND" + struct.pack("<I", len(dest)) + dest)
        while data := src.read(64 * 1024):
            digest.update(data)
            sock.sendall(b"DATA" + struct.pack("<I", len(data)) + data)
        sock.sendall(b"DONE" + struct.pack("<I", int(time.time())))
        if exact(sock, 8) != b"OKAY\x00\x00\x00\x00":
            raise BridgeError("Android did not accept the application component")
    result = read_command(phone.tid, "sha256sum " + remote, timeout=12, limit=512).split()
    if not result or result[0] != digest.hexdigest():
        raise BridgeError("Device component checksum mismatch")
    return digest.hexdigest()
