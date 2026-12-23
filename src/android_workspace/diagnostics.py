"""Android telemetry. All counters are read-only and collected through the selected ADB transport."""

import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

QUERY = """
exec 2>/dev/null
echo @cpu
grep -E '^(cpu|procs_running|procs_blocked)' /proc/stat
echo @up
cat /proc/uptime
echo @load
cat /proc/loadavg
echo @memory
grep -E '^(MemAvailable:|MemTotal:|MemFree:|Buffers:|Cached:|SwapTotal:|SwapFree:|Dirty:)' /proc/meminfo
echo @disk
df -k /data | tail -1
echo @battery
dumpsys battery | grep -E '^[[:space:]]*(level:|status:|health:|USB powered:|AC powered:|Wireless powered:|temperature:|voltage:|scale:)'
echo @thermal
dumpsys thermalservice | grep -E 'Thermal Status:|mType=(0|1|2),'
echo @freq
cat /sys/devices/system/cpu/cpufreq/policy*/scaling_cur_freq
echo @net
cat /proc/net/dev
echo @io
for disk in /sys/block/sda/stat /sys/block/mmcblk0/stat; do if test -r "$disk"; then cat "$disk";break;fi;done
echo @end
"""
# Only the fast counters need the short interval. Disk capacity, power
# and thermal service dumps are substantially more expensive on Android.
FAST_QUERY = QUERY[:QUERY.index("echo @disk")] + QUERY[QUERY.index("echo @freq"):]
BASE = """
getprop ro.build.version.release
getprop ro.build.version.security_patch
getprop ro.product.cpu.abi
uname -r
getprop ro.soc.model
"""
ESC = "\033["
RESET = ESC + "0m"
MINT = "75dbb1"
SKY = "8fc9ff"
GOLD = "facb7d"
RED = "ff8787"
LILAC = "bda8fb"
MUTED = "92a4bc"
TEXT = "e5edf7"


def safe(text, cap=4096):
    # Do not allow an Android log entry to send control sequences to tmux/VTE.
    return "".join(c for c in text[:cap] if c.isprintable() and unicodedata.category(c) != "Cf")


def tint(text, hexcolor):
    r, g, b = bytes.fromhex(hexcolor)
    return f"{ESC}38;2;{r};{g};{b}m{text}{RESET}"


def values(line, kind=int):
    try:
        return [kind(v) for v in line.split()]
    except ValueError:
        return []


def intof(value, default=0):
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def pct(used, total):
    return min(100, max(0, round(used * 100 / total))) if total else None


def rate(value):
    if value is None:
        return "…"
    v = max(0, value)
    for suffix in ("B/s", "K/s", "M/s", "G/s"):
        if v < 1024:
            return (f"{v:.0f}" if v >= 10 or suffix == "B/s" else f"{v:.1f}") + suffix
        v /= 1024
    return f"{v:.0f}T/s"


def uptime(t):
    days, remain = divmod(int(t), 86400)
    return (
        f"{days}d " if days else ""
    ) + f"{remain // 3600:02d}:{remain // 60 % 60:02d}:{remain % 60:02d}"


def sections(raw):
    res = {}
    key = None
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("@"):
            key = line[1:]
            res[key] = []
        elif key and line:
            res[key].append(line)
    return res


def first(src, key):
    return next(iter(src.get(key, ())), "")


@dataclass
class Sample:
    stamp: float = 0
    counters: dict = field(default_factory=dict)
    cpu: dict = field(default_factory=dict)
    load: list = field(default_factory=list)
    mem: dict = field(default_factory=dict)
    battery: dict = field(default_factory=dict)
    temps: dict = field(default_factory=dict)
    freqs: list = field(default_factory=list)
    network: list = field(default_factory=list)
    diskio: list = field(default_factory=list)
    data: tuple = (0, 0, 0)
    running: int = 0
    blocked: int = 0
    threads: int = 0
    up: float = 0
    thermal: str = ""
    io_wait: int | None = None
    rx: float | None = None
    tx: float | None = None
    rd: float | None = None
    wr: float | None = None
    activity: list = field(default_factory=list)


def sample(raw, prev=None, stamp=None):
    s = Sample(stamp=time.monotonic() if stamp is None else stamp)
    data = sections(raw)
    if "end" not in data:
        raise ValueError("Incomplete ADB response")
    dt = s.stamp - prev.stamp if prev else 0
    for line in data.get("cpu", []):
        fields = line.split()
        k = fields[0]
        if k in ("procs_running", "procs_blocked"):
            setattr(s, k[6:], intof(fields[-1]))
            continue
        numbers = values(" ".join(fields[1:9]))
        if len(numbers) < 4:
            continue
        s.counters[k] = numbers
        s.cpu[k] = None
        if prev and k in prev.counters and dt > 0:
            delta = [a - b for a, b in zip(numbers, prev.counters[k], strict=False)]
            total = sum(delta)
            if total > 0:
                wait = delta[4] if len(delta) > 4 else 0
                s.cpu[k] = pct(total - delta[3] - wait, total)
                if k == "cpu":
                    s.io_wait = pct(wait, total)
    rawup = values(first(data, "up"), float)
    if rawup:
        s.up = rawup[0]
    load = first(data, "load").split()
    if len(load) >= 4:
        s.load = values(" ".join(load[:3]), float)
        s.threads = intof(load[3].partition("/")[2])
    for row in data.get("memory", []):
        cols = row.split()
        if len(cols) > 1:
            s.mem[cols[0].rstrip(":")] = intof(cols[1])
    disk = first(data, "disk").split()
    if len(disk) >= 4:
        s.data = tuple(intof(n) for n in disk[1:4])
    if prev and "battery" not in data and "disk" not in data and "thermal" not in data:
        s.data = prev.data
        s.battery = prev.battery.copy()
        s.temps = prev.temps.copy()
        s.thermal = prev.thermal
    for line in data.get("battery", []):
        k, _, v = line.partition(":")
        s.battery[k.lower()] = v.strip()
    for line in data.get("thermal", []):
        m = re.search(r"mValue=([\d.]+),\s*mType=([012]),", line)
        if m:
            kind = int(m[2])
            reading = float(m[1])
            if 0 < reading < 140:
                s.temps[kind] = max(s.temps.get(kind, 0), reading)
        if "Thermal Status:" in line:
            n = intof(line.partition(":")[2], -1)
            if 0 <= n <= 6:
                s.thermal = [
                    "normal",
                    "light",
                    "moderate",
                    "severe",
                    "critical",
                    "emergency",
                    "shutdown",
                ][n]
    s.freqs = sorted({intof(v) for v in data.get("freq", []) if 0 < intof(v) < 12000000})
    net = [0, 0]
    for line in data.get("net", []):
        name, sep, rest = line.partition(":")
        if not sep or name == "lo":
            continue
        cols = rest.split()
        if len(cols) >= 10:
            net[0] += intof(cols[0])
            net[1] += intof(cols[8])
            s.network = net
    io = values(first(data, "io"))
    if len(io) > 6:
        s.diskio = [io[2] * 512, io[6] * 512]
    if prev and dt > 0 and s.up >= prev.up:
        if prev.network and s.network:
            s.rx, s.tx = [max(0, x - y) / dt for x, y in zip(s.network, prev.network, strict=True)]
        if prev.diskio and s.diskio:
            s.rd, s.wr = [max(0, x - y) / dt for x, y in zip(s.diskio, prev.diskio, strict=True)]
    if prev and dt > 0 and s.up >= prev.up:
        s.activity = [point for point in prev.activity if s.stamp - point[0] <= 120]
    total = s.mem.get("MemTotal", 0)
    free = s.mem.get("MemAvailable", s.mem.get("MemFree", 0))
    s.activity.append((s.stamp, s.cpu.get("cpu"), pct(total - free, total)))
    return s


def trend(points, idx, cols, title, tone):
    values = [(t, p) for t, *rest in points if (p := rest[idx]) is not None]
    if len(values) < 2:
        return ""
    capacity = max(6, min(48, cols - 24))
    series = values[-capacity:]
    chart = "".join("▁▂▃▄▅▆▇█"[min(7, max(0, round(v * 7 / 100)))] for _, v in series)
    seconds = round(series[-1][0] - series[0][0])
    mean = round(sum(v for _, v in series) / len(series))
    return info(title, chart + f"  {seconds}s  avg {mean}%", tone)


def meter(label, p, text, cols):
    n = max(5, min(26, cols - len(text) - 14))
    value = " -- " if p is None else f"{p:3d}%"
    c = (
        MINT
        if p is not None and p < 70
        else GOLD
        if p is not None and p < 90
        else RED
        if p is not None
        else MUTED
    )
    fill = round((p or 0) * n / 100)
    return (
        tint(f"{label:<5}", SKY)
        + tint("━" * fill, c)
        + tint("─" * (n - fill), "526176")
        + " "
        + tint(value, c)
        + "  "
        + tint(text, TEXT)
    )


def info(name, text, tone=TEXT):
    return tint(f"{name:<6}", MUTED) + tint(text, tone)


def render(s, device, width, height):
    cols = max(20, width - 2)
    two_columns = cols >= 88
    mid = min(78, cols // 2)
    gauge_width = mid - 2 if two_columns else cols
    cores = [p for k, p in s.cpu.items() if k != "cpu"]
    load = " ".join(f"{v:.2f}" for v in s.load)
    sys = (f"{len(cores)} core" + ("s" if len(cores) != 1 else "")) if cores else "not reported"
    if s.io_wait is not None:
        sys += f" · IO {s.io_wait}%"
    basic = [meter("CPU", s.cpu.get("cpu"), sys, gauge_width)]
    for title, a, b in [("RAM", "MemTotal", "MemAvailable"), ("Swap", "SwapTotal", "SwapFree")]:
        total = s.mem.get(a, 0)
        free = s.mem.get(b, s.mem.get("MemFree", 0) + s.mem.get("Cached", 0) + s.mem.get("Buffers", 0))
        if total:
            basic.append(
                meter(
                    title,
                    pct(total - free, total),
                    f"{(total - free) / 2**20:.1f} / {total / 2**20:.1f} GiB",
                    gauge_width,
                )
            )
    size, used, avail = s.data
    if size:
        basic.append(meter("Data", pct(used, size), f"{avail / 2**20:.1f} GiB free", gauge_width))
    if load:
        basic.append(info("Load", load + "   1 / 5 / 15 min"))
    if s.network:
        basic.append(info("Net", f"↓ {rate(s.rx)}    ↑ {rate(s.tx)}"))
    b = s.battery
    if "level" in b:
        charge = pct(intof(b["level"]), intof(b.get("scale"), 100))
        state = {2: "charging", 3: "discharging", 4: "idle", 5: "full"}.get(intof(b.get("status")), "")
        source = next((k for k in ("usb", "ac", "wireless") if b.get(k + " powered") == "true"), "")
        volts = intof(b.get("voltage")) / 1000
        basic.append(
            info(
                "Power",
                f"{charge}%  {source.upper()} {state}  {volts:.2f} V",
                MINT if charge and charge > 20 else GOLD,
            )
        )
    temps = []
    if 0 in s.temps:
        temps.append(f"CPU {s.temps[0]:.0f}°")
    if 1 in s.temps:
        temps.append(f"GPU {s.temps[1]:.0f}°")
    if "temperature" in b:
        temps.append(f"Batt {intof(b['temperature']) / 10:.1f}°C")
    if temps:
        basic.append(info("Temp", "  ".join(temps)))
    if s.up:
        basic.append(
            info("Up", uptime(s.up) + "   " + datetime.now().strftime("%H:%M:%S") + "  live", SKY)
        )
    detail = []
    if size:
        detail.append(info("Disk", f"/data  {used / 2**20:.1f} / {size / 2**20:.1f} GiB"))
    if s.threads:
        detail.append(info("Tasks", f"{s.running} run   {s.blocked} blocked   {s.threads} threads"))
    if s.freqs:
        freq = " · ".join(f"{x / 1000000:.2f}" for x in s.freqs[:4])
        detail.append(info("Clock", freq + " GHz"))
    if cores:
        graph = " ".join(f"{p:2d}" if p is not None else "--" for p in cores)
        detail.append(info("Core", graph + " %", LILAC))
    if s.diskio:
        detail.append(info("I/O", f"Read {rate(s.rd)}   Write {rate(s.wr)}"))
    if s.thermal:
        detail.append(info("Heat", "Thermal status  " + s.thermal))
    if len(device) >= 4:
        release, patchlevel, arch, kernel = device[:4]
        detail.extend(
            [
                info("OS", f"Android {release}  ·  {arch}"),
                info("Patch", patchlevel),
                info("Linux", kernel),
            ]
        )
    if len(device) >= 5 and device[4]:
        detail.append(info("Chip", device[4]))
    # Place identity lines in a second column on a wide terminal.
    if two_columns:
        rows = []
        for i in range(min(height, max(len(basic), len(detail)))):
            a = basic[i] if i < len(basic) else ""
            b = detail[i] if i < len(detail) else ""
            rows.append(clip(a, mid - 2) + f"{ESC}{mid + 2}G" + clip(b, cols - mid - 2))
        if len(rows) < height:
            rows.append(
                clip(trend(s.activity, 0, mid - 2, "CPU", MINT), mid - 2)
                + f"{ESC}{mid + 2}G"
                + clip(trend(s.activity, 1, cols - mid - 2, "RAM", LILAC), cols - mid - 2)
            )
        return rows
    trends = [trend(s.activity, 0, cols, "CPU", MINT), trend(s.activity, 1, cols, "RAM", LILAC)]
    return [clip(line, cols) for line in (basic + detail + trends)[:height]]


def clip(s, n):
    out = []
    for seg in re.split(r"(\x1b\[[0-9;]*m)", s):
        if seg.startswith(ESC):
            out.append(seg)
        elif n > 0:
            out.append(seg[:n])
            n -= len(seg)
    return "".join(out) + RESET


def redraw(lines, height):
    # Overwrite this live gauge pane only. Logcat has its own independent pane.
    return (
        ESC
        + "?25l"
        + "".join(
            f"{ESC}{i + 1};1H{ESC}2K " + (lines[i] if i < len(lines) else "") for i in range(height)
        )
        + RESET
    )


def format_log(raw):
    clean = safe(raw.replace("\t", " ").rstrip("\r\n"))
    m = re.match(
        r"^(?:\d\d-\d\d\s+)?(\d\d:\d\d:\d\d)(?:\.\d+)?\s+\d+\s+\d+\s+([VDIWEFAS])\s+([^:]+):\s?(.*)",
        clean,
    )
    if not m:
        return tint(clean, MUTED)
    clock, priority, tag, body = m.groups()
    color = {"W": GOLD, "E": RED, "F": RED, "I": SKY, "D": MUTED}.get(priority, LILAC)
    return tint(clock, MUTED) + " " + tint(priority + " " + tag.strip(), color) + " " + body
