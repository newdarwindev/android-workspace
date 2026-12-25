"""Per-phone workers. Streams have independent lifetimes and bounded buffers."""
from __future__ import annotations

import collections
import queue
import re
import socket
import threading
import time

from android_workspace import diagnostics as diag

from .bridge import BridgeError, read_command, stream
from .mirror import Mirror
from .shell import open_shell

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
LOG = 'exec logcat -b system -b crash -v threadtime -T 30 "*:I"'


def plain(text):
    return ANSI.sub("", text)


class Mailbox:
    """Coalesce frames and diagnostics before delivering them to the GUI."""
    def __init__(self):
        self.lock = threading.Lock()
        self.frame = self.system = None
        self.log = collections.deque(maxlen=250)
        self.terminal = bytearray()
        self.counts = collections.Counter()

    def write(self, kind, value):
        with self.lock:
            self.counts[kind] += 1
            if kind == "frame":
                self.frame = value
            elif kind == "system":
                self.system = value
            elif kind == "log":
                self.log.append(value)
            elif kind == "terminal":
                if len(self.terminal) + len(value) > 512 * 1024:
                    self.terminal.clear()
                    self.terminal.extend(b"\x1bc[Excess output skipped]\r\n")
                self.terminal.extend(value[-512 * 1024:])

    def read(self):
        with self.lock:
            result = (self.frame, self.system, "\n".join(self.log), bytes(self.terminal))
            self.frame = self.system = None
            self.log.clear()
            self.terminal.clear()
            return result


class Session:
    """One identity on one verified Android transport. Rebind on a transport change."""
    def __init__(self, phone, keyboard="sdk", paused=False):
        self.phone = phone
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.monitor = threading.Lock()
        self.threads = []
        self.mail = Mailbox()
        self.ssh_queue = None
        self.pty = (80, 24)
        self.mirror = None
        self.visible = False
        self.paused = paused
        self.keyboard = keyboard if phone.hid and keyboard in ("sdk", "uhid") else "sdk"
        self.state = dict.fromkeys(("SSH", "System", "Logcat", "Screen"), "Starting")

    def start(self):
        for area, fn in (("SSH", self._ssh), ("System", self._system),
                         ("Logcat", self._log), ("Screen", self._screen)):
            worker = threading.Thread(target=self._run, args=(area, fn), daemon=True,
                                      name=f"Workspace-{area}")
            self.threads.append(worker)
            worker.start()

    def _run(self, area, fn):
        failures = 0
        while not self.stopped.is_set():
            try:
                fn()
                failures = 0
            except Exception:
                # Fail each pane independently. Exceptions may include private data.
                failures = min(5, failures + 1)
                self.state[area] = "Retrying"
                if area == "SSH" and failures == 1:
                    self.mail.write("terminal", b"\r\n[Waiting for the Android shell]\r\n")
            if area == "Screen":
                self.wake.wait(0.12 if not failures else min(20, 2 ** failures))
                self.wake.clear()
            else:
                self.stopped.wait(min(20, 2 ** failures))

    def prefer_usb(self, phone):
        """Switch new work to USB while an existing, verified Wi-Fi shell drains."""
        if (phone.id != self.phone.id or not self.phone.wifi or phone.wifi
                or self.ssh_queue is None or self.stopped.is_set()):
            return False
        self.phone = phone
        if not phone.hid:
            self.keyboard = "sdk"
        self.set_view(restart=True)
        return True

    def set_view(self, visible=None, paused=None, restart=False):
        if visible is not None:
            self.visible = visible
        if paused is not None:
            self.paused = paused
        if restart or not self.visible or self.paused:
            self._stop_screen()
        self.wake.set()

    def _stop_screen(self):
        with self.monitor:
            if self.mirror:
                self.mirror.close()
            with self.mail.lock:
                self.mail.frame = None

    def close(self):
        self.stopped.set()
        self._stop_screen()
        self.wake.set()

    def join(self, limit=2):
        deadline = time.monotonic() + limit
        for thread in self.threads:
            thread.join(max(0, deadline - time.monotonic()))

    def action(self, op, payload=None):
        if self.stopped.is_set():
            return False
        if op == "pause":
            self.set_view(paused=bool(payload))
        elif op == "restart":
            self.set_view(restart=True)
        elif op == "resize":
            self.pty = tuple(max(2, min(1000, int(n))) for n in payload)
        elif op == "input":
            dest = self.ssh_queue
            if dest is None or not isinstance(payload, bytes) or len(payload) > 65536:
                return False
            try:
                dest.put_nowait(payload)
            except queue.Full:
                return False
        elif op in {"keyboard", "key", "touch", "rotate", "release"}:
            if op == "keyboard":
                if payload not in ("sdk", "uhid") or (payload == "uhid" and not self.phone.hid):
                    return False
                self.keyboard = payload
            mirror = self.mirror
            if mirror:
                return mirror.send(op, payload) or op == "keyboard"
            return op == "keyboard"
        else:
            return False
        return True

    def _screen(self):
        if self.paused or not self.visible:
            self.state["Screen"] = "Paused" if self.paused else "Hidden"
            self.wake.wait(2)
            return
        with self.monitor:
            if self.stopped.is_set() or not self.visible or self.paused:
                return
            self.mirror = mirror = Mirror(self.phone, self.keyboard)
        self.state["Screen"] = "Starting"

        def receive(frame):
            if not mirror.stopped.is_set() and self.visible and not self.paused:
                self.state["Screen"] = "Live"
                self.mail.write("frame", frame)

        try:
            mirror.run(receive)
        finally:
            with self.monitor:
                self.mirror = None
            self.state["Screen"] = "Stopped"

    def _ssh(self):
        size = self.pty
        inbox = queue.Queue(128)
        with open_shell(self.phone, size) as channel:
            self.state["SSH"] = "Live"
            self.ssh_queue = inbox
            try:
                while not self.stopped.is_set():
                    if self.pty != size:
                        size = self.pty
                        channel.resize_pty(width=size[0], height=size[1])
                    if channel.recv_ready():
                        data = channel.recv(16384)
                        if not data:
                            break
                        self.mail.write("terminal", data)
                    elif channel.closed or channel.exit_status_ready():
                        break
                    try:
                        data = inbox.get(timeout=0 if channel.recv_ready() else 0.025)
                    except queue.Empty:
                        continue
                    channel.sendall(data)
            finally:
                self.ssh_queue = None
                self.state["SSH"] = "Disconnected"
        if not self.stopped.is_set():
            self.mail.write("terminal", b"\r\n[Opening a new Android shell]\r\n")

    def _system(self):
        phone = self.phone
        phone.check()
        base = [diag.safe(line, 100) for line in read_command(phone.tid, diag.BASE).splitlines()]
        old = None
        slow = 0
        while not self.stopped.is_set() and phone == self.phone:
            start = time.monotonic()
            full = start >= slow
            if full:
                phone.check()
                slow = start + 9.8
            data = read_command(phone.tid, diag.QUERY if full else diag.FAST_QUERY)
            old = diag.sample(data, old)
            lines = diag.render(old, base, 48, 32)
            self.state["System"] = "Live"
            self.mail.write("system", "\n".join(lines))
            self.stopped.wait(max(0.1, 2.5 - (time.monotonic() - start)))

    def _log(self):
        phone = self.phone
        phone.check()
        with stream(phone.tid, "exec:" + LOG) as sock:
            sock.settimeout(0.5)
            pending = b""
            self.state["Logcat"] = "Live"
            while not self.stopped.is_set() and phone == self.phone:
                try:
                    data = sock.recv(8192)
                except socket.timeout:
                    continue
                if not data:
                    raise BridgeError("Logcat stream closed")
                *lines, pending = (pending + data).split(b"\n")
                pending = pending[:8192]
                for line in lines:
                    self.mail.write("log", diag.format_log(line.decode("utf-8", "replace")))
