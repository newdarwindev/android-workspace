"""Coordinate the desktop window, local device discovery, and isolated phone sessions."""
from __future__ import annotations

import queue
import subprocess
import threading
import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage

from .bridge import LocalDevices, ensure_server, select_devices
from .session import Session
from .terminal import Terminal


class Discovery:
    def __init__(self):
        self.events = queue.Queue(1)
        self.retry = threading.Event()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="Workspace-discovery", daemon=True)

    def _run(self):
        local = LocalDevices()
        while not self.done.is_set():
            self.retry.clear()
            try:
                ensure_server()
                devices, waiting = local.discover()
                data = (select_devices(devices), waiting, False)
            except (OSError, subprocess.SubprocessError):
                data = ({}, 0, True)
                local.cache.clear()
            try:
                self.events.put_nowait(data)
            except queue.Full:
                pass
            self.retry.wait(3 if data[2] else 1.5)

    def close(self):
        self.done.set()
        self.retry.set()


class Application:
    def __init__(self, window, profiles, scan=None, factory=Session):
        self.window = window
        self.profiles = profiles
        self.scan = scan or Discovery()
        self.factory = factory
        self.sessions = {}
        self.last = []
        self.shapes = {}
        self.offline = {}
        self.visible = False
        self.locked = False
        self.startup = None
        self.pending = 0
        self.failed = False
        self.notice_until = 0
        self.next_preferences = 0
        self.closed = False
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.poll)
        window.set_terminal_factory(lambda _: Terminal())
        window.visibility_changed.connect(self.visibility)
        window.action.connect(self.action)
        window.confirm_close = self.confirm_close

    def confirm_close(self):
        if self.closed or not any(key not in self.offline for key in self.sessions):
            return True
        from PySide6.QtWidgets import QMessageBox
        return QMessageBox.question(
            self.window, "Close Android Workspace?",
            "Closing ends active phone terminals and mirrors. Minimize to keep terminals open.",
            QMessageBox.StandardButton.Close | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Close

    def set_startup(self, startup):
        self.startup = startup
        self.window.set_autostart(startup.enabled() if startup else None)

    def startup_result(self, enabled, success):
        self.window.set_autostart(enabled)
        self.message(("Start at sign-in enabled." if enabled else "Start at sign-in disabled.")
                     if success else "Could not change the sign-in preference.")

    def lock_changed(self, locked):
        self.locked = bool(locked)
        if self.locked:
            self.stop_screens()
            self.window.setEnabled(False)
        else:
            self.window.setEnabled(True)

    def stop_screens(self):
        for key, session in self.sessions.items():
            session.set_view(visible=False)
            self.window.set_frame(key, None)

    def start(self):
        self.scan.thread.start()
        self.timer.start(33)

    def message(self, text):
        self.window.set_status(text)
        self.notice_until = time.monotonic() + 6

    def action(self, key, op, payload):
        if self.locked or self.closed:
            return
        if op == "autostart" and self.startup:
            self.startup.request(bool(payload))
        elif op in ("rename", "move") and key in self.sessions:
            try:
                if op == "rename":
                    self.profiles.rename(key, payload)
                else:
                    self.profiles.move(key, payload, self.sessions)
            except (OSError, ValueError, KeyError, TypeError):
                self.message("Could not save the change. Each phone needs a name and a unique icon.")
            self.refresh()
        elif op == "retry":
            self.scan.retry.set()
            self.message("Checking this computer’s ADB connections…")
        elif op not in ("pane", "visible") and key in self.sessions:
            accepted = self.sessions[key].action(op, payload)
            if op == "keyboard" and not accepted:
                self.message("HID is unavailable on this phone. Using Android keys.")
            if op == "input" and not accepted:
                self.message("SSH is reconnecting or busy. Unsent input was discarded.")
            if op in ("pause", "restart"):
                self.window.set_frame(key, None)
            if op in ("pause", "keyboard"):
                self.refresh()

    def visibility(self, value):
        self.visible = value
        if not value:
            self.stop_screens()

    def _remember(self):
        if self.window.tiles:
            try:
                self.profiles.remember(self.window.preferences())
            except (OSError, ValueError):
                self.message("Could not save local display preferences.")

    def reconcile(self, devices, waiting, failed):
        self.pending = waiting
        self.failed = failed
        try:
            self.profiles.assign(devices.values())
        except (OSError, ValueError):
            self.message("Cannot save private phone identities. Check the profile folder.")
            devices = {k: d for k, d in devices.items() if k in self.profiles.table}
        now = time.monotonic()
        self._remember()
        for key in list(self.sessions):
            current = self.sessions[key]
            if key not in devices:
                if key not in self.offline:
                    current.close()
                    self.window.set_frame(key, None)
                    self.offline[key] = now + 10
                if now >= self.offline[key]:
                    del self.sessions[key], self.offline[key]
                    self.shapes.pop(key, None)
        for key in self.profiles.table:
            if key not in devices:
                continue
            phone = devices[key]
            current = self.sessions.get(key)
            if current and current.phone == phone and key not in self.offline:
                continue
            if current and key not in self.offline and current.prefer_usb(phone):
                self.window.set_frame(key, None)
                continue
            pref = self.profiles.ui.get("devices", {}).get(key, {})
            if current:
                current.close()
                self.window.set_frame(key, None)
                self.window.feed_terminal(key, b"\r\n[Connection changed. Reopening the shell.]\r\n")
            self.offline.pop(key, None)
            session = self.factory(phone, pref.get("keyboard", "sdk"), current.paused if current else False)
            self.sessions[key] = session
            session.start()
        self.refresh()

    def refresh(self):
        rows = []
        for key in self.profiles.table:
            if key not in self.sessions:
                continue
            session = self.sessions[key]
            phone = session.phone
            screen = session.state["Screen"]
            if key in self.offline:
                state, status = "offline", "Disconnected"
            elif session.paused:
                state, status = "ready", "Paused"
            elif screen == "Retrying":
                state, status = "waiting", "Retrying"
            elif screen == "Starting" and session.visible:
                state, status = "waiting", "Starting"
            else:
                state, status = "ready", "Live" if screen == "Live" else "Connected"
            rows.append(dict(self.profiles.table[key], id=key, link="Wi-Fi" if phone.wifi else "USB",
                             state=state, paused=session.paused, keyboard=session.keyboard,
                             android="Android " + phone.android, status=status, ratio=self.shapes.get(key, 0.46)))
        if self.last != rows:
            restore = set(self.window.tiles) != {row["id"] for row in rows}
            self.last = rows
            self.window.set_devices(rows)
            if restore and self.profiles.ui:
                self.window.set_preferences(self.profiles.ui)
        if time.monotonic() >= self.notice_until:
            if self.failed:
                self.window.set_status("Local ADB unavailable. Start the host ADB server and select Retry.")
            elif self.pending:
                self.window.set_status(f"{self.pending} pending · Unlock your phone and approve this computer.")
            elif rows:
                retry = sorted({k for v in self.sessions.values() for k, s in v.state.items()
                                if s == "Retrying"})
                self.window.set_status(("Reconnecting " + ", ".join(retry)) if retry else
                                       "Double-tap a phone header to zoom · Shift-click to combine panes")
            else:
                self.window.set_status("Connect via USB or pair with this computer in Android Wireless debugging.")

    def poll(self):
        try:
            self.reconcile(*self.scan.events.get_nowait())
        except queue.Empty:
            pass
        for key, session in self.sessions.items():
            if key in self.offline:
                continue
            tile = self.window.tiles.get(key)
            visible = self.visible and not self.locked and tile is not None and tile.screen.isVisible()
            if visible != session.visible:
                session.set_view(visible=visible)
                if not visible:
                    self.window.set_frame(key, None)
            frame, system, log, terminal = session.mail.read()
            if frame and visible and not session.paused:
                width, height, data = frame
                self.shapes[key] = width / height
                image = QImage(data, width, height, 3 * width, QImage.Format.Format_RGB888)
                self.window.set_frame(key, image.copy())
            if system:
                self.window.set_system(key, system)
            if log:
                self.window.append_log(key, log)
            if terminal:
                self.window.feed_terminal(key, terminal)
        if time.monotonic() >= self.next_preferences:
            self.next_preferences = time.monotonic() + 0.5
            self._remember()
            self.refresh()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.scan.close()
        self._remember()
        for session in self.sessions.values():
            session.close()
        deadline = time.monotonic() + 3
        for session in self.sessions.values():
            session.join(max(0, deadline - time.monotonic()))
