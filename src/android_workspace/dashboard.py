#!/usr/bin/python3 -Bu
"""A supervised Android workspace for one XFCE display."""

import collections
import signal
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from gi.repository import GLibUnix
from Xlib import error

from arrange import cells
from wireless import enrolled
from console import Console, GLib, Gtk, Welcome, css
from mux import pane_states
from phones import DeviceError, phones
from registry import associations, icons, ordered
from screen import Mirror, Owner, profile
from workspaces import Desktop


def discover(previous):
    found = phones()
    table = associations(found)
    ready = ordered(table, found)
    meta = {}
    previous_by_serial = {p.serial: data for p, data in previous.items()}
    for phone in ready:
        # A cable change does not change screen size, OS or input mode.
        meta[phone] = previous.get(phone) or previous_by_serial.get(phone.serial) or profile(phone)
    if len(ready) > 1 and ready != ordered(table, phones()):
        raise DeviceError("Phones changed during enumeration")
    return found, table, meta


class App:
    def __init__(self):
        self.desktop = Desktop()
        self.owner = Owner()
        self.panels = {}
        self.link_wait = {}
        self.wait = None
        self.meta = {}
        self.table = {}
        self.found = []
        self.seen = False
        self.active = False
        self.visible = None
        self.last_check = 0
        self.repair = 0
        self.last_error = ""
        self.failure_count = 0
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="USB")
        self.work = None
        self.index = None
        self.stopped = False
        self.next_scan = 0
        self.next_pane_check = 0
        self.exitcode = 0

    def warn(self, message):
        if message and message != self.last_error:
            print(message, file=sys.stderr, flush=True)
        self.last_error = message

    def take(self):
        self.active = self.owner.claim(True)

    def sync_panes(self):
        states = pane_states()
        for c in self.panels.values():
            c.show_selection(*states.get(c.session, (None, frozenset())))
        self.next_pane_check = time.monotonic() + 0.45

    def open(self):
        if self.index is not None:
            self.desktop.go(self.index)
            self.take()
            for c in self.panels.values():
                c.reveal()
                c.mirror.placed = None
                c.mirror.pause = False
                if c.mirror.window:
                    subprocess.run(
                        ["/usr/bin/xdotool", "windowmap", str(c.mirror.window)], check=False, timeout=2
                    )
            if self.wait:
                self.wait.reveal()
            self.last_check = 0
            self.update()
        return True

    def stop(self):
        if self.stopped:
            return False
        self.stopped = True
        self.owner.release()
        if self.wait:
            self.wait.close()
        for c in self.panels.values():
            c.mirror.request_stop()
        for c in self.panels.values():
            try:
                c.close()
            except Exception:
                traceback.print_exc()
        self.pool.shutdown(wait=False, cancel_futures=True)
        Gtk.main_quit()
        return False

    def apply(self, found, table, meta):
        # Do not discard the user's terminal while a newly advertised TLS
        # port is being authenticated. This grace period only affects the UI.
        now = time.monotonic()
        current = {p.serial for p in found if p.state == "device"}
        allowed = enrolled() if self.panels else set()
        for p, c in self.panels.items():
            if p.serial in current or p.serial not in allowed or p.serial not in table:
                self.link_wait.pop(p.serial, None)
                c.mirror.waiting = False
                continue
            until = self.link_wait.setdefault(p.serial, now + 12)
            if now < until:
                c.mirror.waiting = True
                found = [*found, p]
                meta[p] = self.meta[p]
            else:
                self.link_wait.pop(p.serial, None)
        ready = ordered(table, found)
        counts = collections.Counter(p.serial for p in ready)
        for p in list(self.panels):
            if p not in ready:
                c = self.panels.pop(p)
                replacement = next((q for q in ready if q.serial == p.serial), None)
                if replacement and counts[p.serial] == 1 and replacement not in self.panels:
                    c.change_link(replacement, Mirror(self.desktop, replacement, meta[replacement], c.icon))
                    self.panels[replacement] = c
                    print(c.icon, "switched to", replacement.via, flush=True)
                else:
                    print(p.via, "disconnected", c.icon, flush=True)
                    c.close()
        self.found, self.table, self.meta = found, table, meta
        self.seen = True
        if ready and self.wait:
            self.wait.close()
            self.wait = None
        for p in ready:
            icon = table[p.serial]["emoji"]
            if p not in self.panels:
                print(p.via, "connected", icon, flush=True)
                self.panels[p] = Console(self, p, Mirror(self.desktop, p, meta[p], icon), icon)
            c = self.panels[p]
            c.mirror.can_start = counts[p.serial] == 1
            if icon != c.icon:
                c.icon = icon
                c.win.set_title(icon + "  SSH  ·  " + p.model)
                c.mirror.icon = icon
                c.mirror.restart()
        self.panels = {p: self.panels[p] for p in ready}
        if not ready:
            if not self.wait:
                self.wait = Welcome(self.desktop)
            states = {p.state for p in found}
            what = "Waiting for USB or a paired Wi-Fi phone"
            if "unauthorized" in states:
                what = "Approve USB debugging on the unlocked phone"
            elif "no permissions" in states:
                what = "USB access denied. Unplug and reconnect after checking the USB rules."
            elif states:
                what = "Waiting for Android to finish connecting"
            self.wait.message.set_text(what)
        self.last_check = 0

    def update(self):
        if self.stopped:
            return False
        try:
            return self._update()
        except (error.ConnectionClosedError, BrokenPipeError):
            return self.stop()
        except (
            BlockingIOError,
            RuntimeError,
            IndexError,
            subprocess.SubprocessError,
            error.XError,
        ) as e:
            self.warn("Waiting for XFCE: " + str(e))
            return True
        except Exception:
            traceback.print_exc()
            self.exitcode = 1
            return self.stop()

    def _update(self):
        now = time.monotonic()
        if self.work and self.work.done():
            done, self.work = self.work, None
            try:
                result = done.result()
            except (OSError, ValueError, DeviceError, subprocess.SubprocessError) as e:
                self.warn("Android discovery: " + str(e))
                self.failure_count += 1
                self.next_scan = now + min(12, self.failure_count * 2)
            else:
                self.failure_count = 0
                self.warn("")
                if self.link_wait or not self.seen or result != (self.found, self.table, self.meta):
                    self.apply(*result)
                self.next_scan = now + 1.2
        if not self.work and now >= self.next_scan:
            self.work = self.pool.submit(discover, self.meta.copy())
        if not self.seen:
            return True
        check = now - self.last_check >= 2
        if check or self.index is None:
            self.index = self.desktop.ensure(icons(self.table, self.found))
            self.last_check = now
        exposed = self.desktop.current() == self.index
        want = exposed and self.visible is False
        was_active = self.active
        if not exposed:
            if self.visible or self.active:
                self.owner.release()
            self.active = False
        elif want or check or not self.repair or now > self.repair:
            self.active = self.owner.claim(want)
            self.repair = now + 0.5
        if was_active and not self.active:
            for c in self.panels.values():
                c.mirror.request_stop()
        self.visible = exposed
        area = self.desktop.workarea(self.index)
        if len(area) != 4:
            return True
        if not self.panels and self.wait:
            x, y, width, height = area
            w, h = min(650, width - 20), min(370, height - 20)
            self.wait.put(self.index, (x + (width - w) // 2, y + (height - h) // 2, w, h), check)
        else:
            ratios = [c.mirror.view_ratio() if self.active else c.mirror.profile.ratio
                      for c in self.panels.values()]
            paused = {
                i for i, c in enumerate(self.panels.values())
                if c.mirror.pause or c.mirror.waiting or not c.mirror.can_start
            }
            pairs = cells(area, ratios, mirrors=self.active, paused=paused)
            for c, (screen, terminal) in zip(self.panels.values(), pairs, strict=True):
                c.put(self.index, terminal, check)
                c.mirror.tick(self.active, self.index, screen, check)
                c.refresh(self.active, terminal)
            # Also follow Ctrl+B z, mouse selection and other tmux clients.
            if exposed and self.panels and (want or now >= self.next_pane_check):
                self.sync_panes()
        return True


def main():
    GLib.set_prgname("android-workspace")
    GLib.set_application_name("Android Workspace")
    css()
    app = App()
    for sig in [signal.SIGINT, signal.SIGTERM]:
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sig, app.stop)
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, app.open)
    GLib.timeout_add(240, app.update)
    Gtk.main()
    return app.exitcode


if __name__ == "__main__":
    sys.exit(main())
