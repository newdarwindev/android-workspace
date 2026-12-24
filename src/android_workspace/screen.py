"""Android screen process lifetime, profile discovery and desktop handoff."""

import fcntl
import hashlib
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from Xlib import error

from phones import LIB, DeviceError, adb_env
from workspaces import runtime


@dataclass(frozen=True)
class Profile:
    version: str = "Android"
    ratio: float = 0.46
    hid: bool = False
    has_hid: bool = False


def profile(phone):
    try:
        phone.verify()
        lines = phone.shell(
            "getprop ro.product.manufacturer; getprop ro.product.brand; "
            "getprop ro.build.version.release; "
            "if test -w /dev/uhid; then echo hid; else echo sdk; fi; wm size"
        ).stdout.splitlines()
        if len(lines) < 4:
            return Profile()
        maker = " ".join(lines[:2]).lower()
        sizes = re.findall(r"(\d+)x(\d+)", " ".join(lines[4:]))
        ratio = 0.46
        if sizes:
            w, h = map(int, sizes[-1])
            if min(w, h) > 0:
                ratio = max(0.30, min(w, h) / max(w, h))
        version = "Android " + re.sub("[^0-9A-Za-z._-]", "", lines[2])[:16]
        uhid = lines[3] == "hid"
        return Profile(
            version.strip(), ratio, uhid and any(k in maker for k in ("xiaomi", "poco", "redmi")), uhid
        )
    except (OSError, DeviceError, subprocess.SubprocessError, ValueError):
        return Profile()


class Owner:
    """One desktop at a time decodes the phones. An SSH shell stays on each desktop."""

    def __init__(self):
        self.pid = os.getpid()
        self.file = runtime() / "current-desktop"
        self.display = os.environ["DISPLAY"].split(".")[0]

    def release(self):
        # A hidden desktop must never keep the encoder lock or evict a newer owner.
        with self.file.open("a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            words = f.read().strip().split()
            if words and words[0] == str(self.pid):
                f.seek(0)
                f.truncate()

    def claim(self, requested=False):
        with self.file.open("a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            words = f.read().strip().split()
            holder = int(words[0]) if len(words) == 2 and words[0].isdigit() else None
            if holder == self.pid:
                return True
            if not requested and holder:
                try:
                    proc = Path("/proc") / str(holder)
                    if (
                        proc.stat().st_uid == os.getuid()
                        and b"/android-workspace/dashboard.py" in (proc / "cmdline").read_bytes()
                    ):
                        return False
                except (OSError, ValueError):
                    pass
            f.seek(0)
            f.truncate()
            f.write(f"{self.pid} {self.display}\n")
            return True


class Mirror:
    def __init__(self, desktop, phone, profile, icon):
        self.desktop = desktop
        self.phone = phone
        self.profile = profile
        self.icon = icon
        self.hid = profile.hid
        self.process = None
        self.window = None
        identity = hashlib.sha256(phone.serial.encode()).hexdigest()[:24]
        self.lock = (runtime() / ("mirror-" + identity + ".lock")).open("a")
        self.failures = 0
        self.after = 0
        self.pause = False
        self.started = 0
        self.pending = 0
        self.placed = None
        self.status = "Waiting"
        self.retry_correction = 0
        self.can_start = True
        self.waiting = False
        self.landscape = False
        self.settle = 0
        self.last_geometry = None
        self.suspended = False

    def view_ratio(self):
        # scrcpy changes the client extent on device and local rotations.
        # Read only the direction from X, never scale a previous rectangle.
        if self.window and time.monotonic() >= self.settle:
            try:
                geometry = self.desktop.video_geometry(self.window)
                self.suspended = geometry is None
                if geometry:
                    self.last_geometry, width, height = geometry
                    # An edge-to-edge tile can have letterboxing. Only a
                    # resize from scrcpy can tell us the phone rotated.
                    if self.placed is None or self.last_geometry[2:] != self.placed[1][2:]:
                        if width > height * 1.1:
                            self.landscape = True
                        elif height > width * 1.1:
                            self.landscape = False
            except error.XError:
                self.window = None
                self.last_geometry = None
        base = self.profile.ratio
        return 1 / base if self.landscape else base

    def title(self):
        return f"{self.icon}  {self.phone.model}   ·   {self.phone.via}"

    def start(self, box):
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        x, y, w, h = box
        # Match the longest visible dimension; H.264 requires no color
        # conversion or extra buffering. Limit motion and remote traffic.
        wireless = bool(self.phone.wireless_target)
        size = 960 if wireless else 1024
        if self.failures >= 2:
            size = 768
        local_gpu = os.environ.get("DISPLAY","").split(".")[0] == ":0" and not self.failures
        renderer = "opengl" if local_gpu else "software"
        args = [
            "/usr/bin/scrcpy",
            "--serial=" + self.phone.selector,
            "--no-terminal-title",
            "--no-audio",
            "--no-clipboard-autosync",
            "--hwdec=disabled",
            "--render-driver=" + renderer,
            "--video-codec=h264",
            "--video-bit-rate=" + ("1100K" if wireless else "2400K"),
            "--max-size=" + str(size),
            "--max-fps=24",
            # Relative UHID mice grab the desktop pointer. Use absolute
            # input even when the phone needs a physical keyboard.
            "--mouse=sdk",
            "--no-window-aspect-ratio-lock",
            "--window-title=" + self.title(),
            "--window-x=" + str(x + 5),
            "--window-y=" + str(y + 31),
            "--window-width=" + str(max(118, w - 10)),
        ]
        if wireless:
            args += ["--force-adb-forward"]
        if self.hid:
            args += ["--keyboard=uhid"]
        env = adb_env()
        env.update(SDL_VIDEO_DRIVER="x11")
        if self.phone.wireless_target:
            env["ADB"] = str(LIB / "mirror_adb.py")
        try:
            self.process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, close_fds=True)
        except Exception:
            fcntl.flock(self.lock, fcntl.LOCK_UN)
            raise
        self.started = time.monotonic()
        self.last_geometry = None
        self.suspended = False
        self.settle = 0
        self.status = "Connecting"
        self.placed = None
        self.window = None
        self.retry_correction = 0

    def request_stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)

    def stop(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.send_signal(signal.SIGINT)
                try:
                    self.process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=1)
            self.process = None
            self.window = None
            fcntl.flock(self.lock, fcntl.LOCK_UN)
        self.placed = None

    def close(self):
        self.stop()
        self.lock.close()

    def restart(self):
        self.stop()
        self.after = time.monotonic() + 0.4
        self.failures = 0
        self.pause = False

    def tick(self, active, idx, box, check):
        now = time.monotonic()
        if self.waiting:
            self.stop()
            self.status = "Reconnecting"
            return
        if not self.can_start or self.pause or not active:
            self.stop()
            self.status = (
                "Duplicate serial"
                if not self.can_start
                else "Paused"
                if self.pause
                else "On other desktop"
            )
            return
        timeout = 68 if self.phone.wireless_target else 24
        if self.process is not None and (
            self.process.poll() is not None or (self.window is None and now - self.started > timeout)
        ):
            self.stop()
            self.failures = 1 if now - self.started > 40 else min(5, self.failures + 1)
            self.after = now + min(30, 1.5 * 2 ** (self.failures - 1))
            self.status = "Reconnecting"
        if self.process is None:
            if now >= self.after:
                self.status = "Connecting"
                self.start(box)
            return
        if self.window is None:
            self.window = self.desktop.lookup(self.process.pid)
            if self.window is None:
                return
            self.status = "Live"
            self.retry_correction = now + 0.45
            self.settle = 0
            self.view_ratio()
            # The next tick will use this window's initial orientation,
            # including a phone that rotated while the workspace was hidden.
            if self.landscape != (box[2]-10 > box[3]-36):
                return
        if self.suspended:
            return
        try:
            if self.placed is None:
                self.desktop.hide_app_icon(self.window)
            if self.placed != (idx, box) or check:
                if self.desktop.desktop_of(self.window) != idx:
                    self.desktop.place(self.window, idx)
            drift = (self.last_geometry and now >= self.settle and
                     any(abs(a-b)>2 for a,b in zip(self.last_geometry,box)))
            if self.placed != (idx,box) or drift or (self.retry_correction and now >= self.retry_correction):
                if self.placed == (idx, box):
                    self.retry_correction = 0
                self.desktop.align(self.window, box)
                self.placed = (idx, box)
                self.last_geometry = None
                self.settle = now + 0.18
        except error.XError:
            self.window = None
