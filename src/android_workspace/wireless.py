#!/usr/bin/python3 -Bu
"""Use paired Android TLS services on the enrolled NetworkManager profile only."""
import argparse
import fcntl
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from phones import DeviceError, Phone, parse_list, run_adb
from registry import associations
from workspaces import runtime

CONFIG = Path.home() / ".config/android-workspace/wireless.json"
SERVICE = "_adb-tls-connect._tcp"
IFACE = "wlan0"
ERRORS = (DeviceError, ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError)
EXPIRE = 48
WAKE = threading.Event()


def reconnect():
    WAKE.set()


def private_json(path):
    st = path.lstat()
    if path.is_symlink() or not path.is_file() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise DeviceError("Wireless configuration must be a private regular file.")
    if st.st_size > 1024 * 512:
        raise DeviceError("Wireless configuration too large.")
    return json.loads(path.read_text("utf-8"))


def save(path, obj):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(f.name, path)


def command(*args, timeout=5):
    return subprocess.check_output(
        list(args), timeout=timeout, text=True, errors="replace", stderr=subprocess.DEVNULL,
        env={**os.environ, "LC_ALL": "C"},
    )


def profile():
    data = command("/usr/bin/nmcli", "-t", "-g", "GENERAL.CON-UUID,IP4.ADDRESS",
                   "device", "show", IFACE, timeout=3).splitlines()
    if len(data) < 2 or not re.fullmatch("[a-f0-9-]{36}", data[0]):
        raise DeviceError("Waiting for the enrolled Wi-Fi network.")
    return data[0], ipaddress.IPv4Interface(data[1])


def service_for(service, serial):
    return bool(re.fullmatch("adb-" + re.escape(serial) + "-[A-Za-z0-9_-]{4,32}", service))


def records(raw, network):
    # Only Android's TLS connect advertisements on the Wi-Fi interface.
    # Reject the pairing service, legacy TCP mode, other subnets and ambiguous answers.
    seen = {}
    for line in raw.splitlines():
        row = line.split(";")
        if len(row) < 9 or row[:3] != ["=", IFACE, "IPv4"] or row[4:6] != [SERVICE, "local"]:
            continue
        try:
            addr = ipaddress.IPv4Address(row[7])
            port = int(row[8])
        except ValueError:
            continue
        if (addr not in network.network or addr in (network.ip, network.network.network_address,
                network.network.broadcast_address) or addr.is_loopback or addr.is_multicast
                or not 1024 <= port <= 65535 or port == 5555):
            continue
        if re.fullmatch(r"adb-[a-zA-Z0-9_.-]{1,100}", row[3]):
            seen.setdefault(row[3], set()).add(f"{addr}:{port}")
    return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}


def discover(net):
    return records(command("/usr/bin/avahi-browse", "-rpt", SERVICE, timeout=6), net)


def online(raw):
    out = {}
    for line in raw.splitlines():
        row = line.split()
        if len(row) < 3 or row[1] != "device" or any(x.startswith("usb:") for x in row):
            continue
        tid = next((x[13:] for x in row if x.startswith("transport_id:")), "")
        if re.fullmatch(r"[0-9]{1,20}", tid):
            out[row[0]] = tid
    return out


def bind(serial, model, service, address, transports):
    if not service_for(service, serial):
        return None
    for selector in (address, service + "." + SERVICE, service + "." + SERVICE + ".local"):
        tid = transports.get(selector)
        if tid:
            return Phone(serial, "device", tid, address, model, selector)
    return None


def enrolled():
    try:
        return set(private_json(CONFIG)["devices"])
    except ERRORS:
        return set()


def raw_devices():
    return run_adb("devices", "-l").stdout


def resolve(serial, model, service, address, allow_connect=True):
    if not service_for(service, serial):
        raise DeviceError("Service does not match the enrolled phone.")
    p = bind(serial, model, service, address, online(raw_devices()))
    if p is None and allow_connect:
        run_adb("connect", address, check=False, timeout=6)
        # ADB sometimes shows "offline" briefly during TLS negotiation.
        for delay in (0.0, 0.2, 0.5, 1.0, 1.5, 1.5):
            if delay:
                time.sleep(delay)
            p = bind(serial, model, service, address, online(raw_devices()))
            if p:
                break
    if p is None:
        raise DeviceError("Waiting for a paired wireless debugging connection.")
    p.verify()
    return p


def live_path():
    return runtime() / "wireless-live.json"


def cached(raw):
    # The central hub resolves and verifies links. All other consumers only
    # accept current, matching transport IDs from the same local ADB server.
    try:
        path = live_path()
        if not path.exists() or not CONFIG.exists() or path.stat().st_mtime < CONFIG.stat().st_mtime:
            return []
        age = time.time() - path.stat().st_mtime
        if not -2 <= age < EXPIRE:
            return []
        cfg = private_json(CONFIG)
        state = private_json(path)
        if cfg["network_uuid"] != state["network_uuid"]:
            return []
        found = online(raw)
        out = []
        for fields in state["links"]:
            p = Phone(**fields)
            item = cfg["devices"].get(p.serial)
            if (item and p.state == "device" and p.wireless_target and
                p == bind(p.serial, item["model"], item["service"], p.port, found)):
                out.append(p)
        return out
    except ERRORS + (AttributeError,):
        return []


def refresh(retry, verified=None):
    cfg = private_json(CONFIG)
    uuid, net = profile()
    if cfg["network_uuid"] != uuid:
        raise DeviceError("Off the enrolled network.")
    # A verified, still-connected ADB transport ID is stable until that
    # connection closes. Do not run a new shell every few seconds on an
    # idle phone. Expire the binding immediately when its ID disappears.
    previous = verified if verified is not None else {}
    raw = online(raw_devices()) if previous else {}
    valid = {}
    missing = []
    for serial, item in cfg["devices"].items():
        p = previous.get(serial)
        if (p is not None and p.port.split(":")[0] != str(net.ip)
                and ipaddress.ip_address(p.port.split(":")[0]) in net.network
                and p == bind(serial, item["model"], item["service"], p.port, raw)):
            valid[serial] = p
        else:
            missing.append((serial,item))
    if not missing:
        return {"network_uuid":uuid,"links":[asdict(p) for p in valid.values()]}
    offered = discover(net)

    def one(pair):
        serial, item = pair
        service = item["service"]
        address = offered.get(service)
        if not address or not service_for(service, serial):
            return None
        now = time.monotonic()
        allowed = now >= retry.get(address, 0)
        try:
            p = resolve(serial, item["model"], service, address, allowed)
        except ERRORS:
            if allowed:
                retry[address] = now + 8
            return None
        retry.pop(address, None)
        return p

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="Wi-Fi check") as pool:
        for phone in pool.map(one,missing):
            if phone:
                valid[phone.serial] = phone
    if profile() != (uuid, net) or private_json(CONFIG) != cfg:
        raise DeviceError("Network or enrollment changed during discovery.")
    if verified is not None:
        verified.clear()
        verified.update(valid)
    return {"network_uuid":uuid,"links":[asdict(p) for p in valid.values()]}


def watch():
    retry, verified = {}, {}
    while True:
        if WAKE.is_set():
            retry.clear()
            WAKE.clear()
        try:
            if CONFIG.exists():
                data = refresh(retry,verified)
            else:
                verified.clear()
                data = {"network_uuid": "", "links": []}
            save(live_path(), data)
        except ERRORS + (AttributeError,):
            # Fail closed on network changes, even if an ADB socket is still open.
            verified.clear()
            try:
                save(live_path(), {"network_uuid": "", "links": []})
            except OSError:
                pass
        WAKE.wait(timeout=3.5)


def start():
    threading.Thread(target=watch, daemon=True, name="Paired Wi-Fi").start()


def enroll(icon, table):
    target = next((serial for serial, item in table.items() if icon in
                   (item["emoji"], item["session"])), None)
    usb = [p for p in parse_list(raw_devices()) if p.serial == target and p.state == "device"]
    if len(usb) != 1:
        raise DeviceError("Connect the selected phone by USB and approve debugging first.")
    p = usb[0]
    p.verify()
    if p.shell("settings get global adb_wifi_enabled").stdout.strip() != "1":
        raise DeviceError("Enable Wireless debugging on this phone first.")
    uuid, net = profile()
    offered = discover(net)
    match = [s for s in offered if service_for(s, p.serial)]
    if len(match) != 1:
        raise DeviceError("Waiting for the phone’s wireless debugging service on this Wi-Fi.")
    service = match[0]
    address = offered[service]
    # Match the advertised address against the same USB phone before connecting.
    ips = p.shell("ip -o -4 addr show").stdout
    if address.split(":")[0] not in re.findall(r"\binet ([0-9.]+)/", ips):
        raise DeviceError("The advertised Wi-Fi address does not match the USB phone.")
    wireless = resolve(p.serial, p.model, service, address)
    if profile() != (uuid, net):
        raise DeviceError("Network changed. Please retry.")
    with (runtime() / "enroll.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cfg = private_json(CONFIG) if CONFIG.exists() else {"network_uuid": uuid, "devices": {}}
        if cfg["network_uuid"] != uuid:
            raise DeviceError("Use the previously enrolled Wi-Fi network.")
        cfg["devices"][p.serial] = {"model": p.model, "service": service}
        save(CONFIG, cfg)
    from cache_helper import prepare
    from phones import LIB
    from transport import ARCH
    abi = p.shell("getprop ro.product.cpu.abi").stdout.strip()
    if abi in ARCH:
        prepare(p, LIB / ("usbssh-" + ARCH[abi]))
    from mirror_adb import SERVER
    prepare(p, SERVER)
    print(f"{icon}  {p.model}  ·  Paired Wi-Fi verified on {wireless.port}")


def main():
    parser = argparse.ArgumentParser(prog="android-wireless", description="Show enrolled Android Wi-Fi backups.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--enroll", metavar="PHONE", help="Enroll a USB-connected, paired phone by emoji or tmux name")
    group.add_argument("--list", action="store_true", help="Show wireless standby and active connections")
    args = parser.parse_args()
    table = associations([])
    if args.enroll:
        enroll(args.enroll, table)
        return
    if not CONFIG.exists():
        print("No wireless phones enrolled.")
        return
    cfg = private_json(CONFIG)
    raw = raw_devices()
    usb = {p.serial for p in parse_list(raw) if p.state == "device"}
    ready = {p.serial:p for p in cached(raw)}
    for serial, item in cfg["devices"].items():
        if serial not in table:
            continue
        p = ready.get(serial)
        state = ("standby" if serial in usb else "active") if p else "unavailable"
        print(f"{table[serial]['emoji']}  {item['model']:<25}  Wi-Fi {state:<12}  {p.port if p else ''}")


if __name__ == "__main__":
    try:
        main()
    except ERRORS as e:
        print("Android wireless:", e, file=sys.stderr)
        sys.exit(1)
