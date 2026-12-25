"""Select USB first, then a matching, enrolled Android wireless debugging transport."""

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

ADB = "/usr/bin/adb"
LIB = Path(__file__).resolve().parent


def helper_root(module_dir=None):
    """Locate packaged helper binaries while keeping Python helpers beside modules."""
    module_dir = Path(module_dir or LIB).resolve()
    # Debian keeps the legacy Python tree under legacy/src but installs
    # architecture helpers at the package root. Manual installs remain flat.
    if module_dir.parent.name == "src" and module_dir.parent.parent.name == "legacy":
        root = module_dir.parent.parent.parent
        if (root / "usbssh-amd64").is_file():
            return root
    return module_dir


BIN = helper_root()


def adb_env():
    env = os.environ.copy()
    for key in [
        "ANDROID_SERIAL",
        "ADB_SERVER_SOCKET",
        "ANDROID_ADB_SERVER_PORT",
        "ANDROID_ADB_SERVER_ADDRESS",
        "ADB_VENDOR_KEYS",
        "ADB_TRACE",
        "SCRCPY_SERVER_PATH",
        "SCRCPY_ICON_DIR",
    ]:
        env.pop(key, None)
    env.update(ADB=ADB)
    return env


class DeviceError(Exception):
    pass


def run_adb(*args, timeout=6, check=True):
    result = subprocess.run(
        [ADB, *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=adb_env(),
        timeout=timeout,
    )
    if check and result.returncode:
        raise DeviceError(
            "ADB could not reach the selected phone. Check its connection and authorization."
        )
    return result


@dataclass(frozen=True)
class Phone:
    serial: str
    state: str
    tid: str
    port: str
    model: str
    wireless_target: str = ""

    @property
    def selector(self):
        return self.wireless_target or self.serial

    @property
    def via(self):
        return "Wi-Fi" if self.wireless_target else "USB"

    @property
    def link_label(self):
        return f"{self.via} {self.port}"

    def call(self, *args, **kwargs):
        return run_adb("-t", self.tid, *args, **kwargs)

    def shell(self, command, **kwargs):
        return self.call("shell", "-T", "-e", "none", command, **kwargs)

    def verify(self):
        if self.wireless_target:
            # Validate both the ADB transport handle and Android's stable serial.
            if self.call("get-serialno",timeout=4).stdout.strip() != self.selector:
                raise DeviceError("The wireless connection changed.")
            data = self.shell(
                "getprop ro.serialno; getprop ro.adb.secure; settings get global adb_wifi_enabled",
                timeout=12,
            ).stdout.strip().splitlines()
            if data != [self.serial, "1", "1"]:
                raise DeviceError("Wireless debugging identity or authorization changed.")
            return
        if not self.port or self.call("get-devpath").stdout.strip() != "usb:" + self.port:
            raise DeviceError("The USB transport changed. Reconnect to the desired phone.")


def clean(s):
    return re.sub(r"[^ a-zA-Z0-9.()+/-]", "", s.replace("_", " "))[:58].strip()


def parse_list(raw):
    items = []
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) < 3 or line.startswith(("List of devices", "*")):
            continue
        params = dict(f.split(":", 1) for f in fields[2:] if ":" in f)
        tid = params.get("transport_id", "")
        port = params.get("usb", "")
        serial, state = fields[:2]
        # Linux USB topology, e.g. 3-6 or 1-2.3. TCP and emulator transports
        # do not carry this attribute. No serial goes into a shell command.
        if not re.fullmatch(r"[0-9]+-[0-9]+(?:\.[0-9]+)*", port):
            continue
        if not re.fullmatch(r"[0-9]{1,20}", tid):
            continue
        if ":" in serial or serial.startswith(("emulator-", "-")):
            continue
        if state == "no" and "permissions" in line:
            state = "no permissions"
        model = clean(params.get("model", "Android")) or "Android"
        items.append(Phone(serial, state, tid, port, model))
    return items


def select_links(usb, wireless):
    # Never duplicate a handset that appears in both ADB lists.
    result = list(usb)
    wired = {p.serial for p in usb if p.state == "device"}
    for p in wireless:
        if p.serial not in wired:
            result = [old for old in result if old.serial != p.serial]
            result.append(p)
            wired.add(p.serial)
    return result


def phones(*, all_links=False, wifi_only=False):
    from wireless import cached
    raw = run_adb("devices", "-l").stdout
    wireless = cached(raw)
    if wifi_only:
        return wireless
    usb = parse_list(raw)
    return usb + wireless if all_links else select_links(usb, wireless)



def choose(items, tid=None, serial=None):
    candidates = [
        p
        for p in items
        if p.state == "device"
        and (tid is None or tid == p.tid)
        and (serial is None or serial == p.serial)
    ]
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise DeviceError(
            "Multiple phones. Run android-ssh --list and choose one with android-ssh -e EMOJI or -s SERIAL."
        )
    if any(p.state == "unauthorized" for p in items):
        raise DeviceError("Unlock the phone and approve USB debugging for this computer.")
    raise DeviceError(
        "No matching Android phone. Connect USB or enable paired wireless debugging."
    )
