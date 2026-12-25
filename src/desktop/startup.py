"""Opt-in sign-in integration, never enabled by an installation or first launch."""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

from PySide6.QtCore import QObject, SLOT, Slot, QTimer

from .identity import read_json, save_json


class WindowsStartup:
    name = "Android Workspace"
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def __init__(self, launcher, done):
        import winreg
        self.registry = winreg
        self.command = f'"{launcher}"'
        self.done = done

    def current(self):
        registry = self.registry
        try:
            with registry.OpenKey(registry.HKEY_CURRENT_USER, self.key) as key:
                text, kind = registry.QueryValueEx(key, self.name)
                return text if kind == registry.REG_SZ else None
        except FileNotFoundError:
            return ""

    def enabled(self):
        value = self.current()
        return value == self.command if value in ("", self.command) else None

    def request(self, enabled):
        registry = self.registry
        try:
            state = self.enabled()
            if state is None:
                self.done(None, False)
                return
            if enabled != state:
                with registry.CreateKeyEx(registry.HKEY_CURRENT_USER, self.key, 0,
                                          registry.KEY_SET_VALUE) as key:
                    if enabled:
                        registry.SetValueEx(key, self.name, 0, registry.REG_SZ, self.command)
                    else:
                        registry.DeleteValue(key, self.name)
            current = self.enabled()
            self.done(current, current == enabled)
        except OSError:
            self.done(None, False)


class PortalStartup(QObject):
    """GNOME handles approval. The Flatpak cannot write host autostart files."""
    service = "org.freedesktop.portal.Desktop"
    interface = "org.freedesktop.portal.Request"

    def __init__(self, window, folder, done):
        super().__init__(window)
        from PySide6.QtDBus import QDBusConnection
        self.bus = QDBusConnection.sessionBus()
        self.done = done
        self.file = folder / "startup.json"
        self.active = read_json(self.file, {}) == {"enabled": True}
        self.path = ""
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.finish(None))

    def enabled(self):
        return self.active if self.bus.isConnected() else None

    def request(self, enabled):
        from PySide6.QtDBus import QDBusMessage
        if self.path:
            self.done(self.active, False)
            return
        token = "aw" + secrets.token_hex(12)
        sender = self.bus.baseService().lstrip(":").replace(".", "_")
        self.path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        self.requested = enabled
        if not self.bus.connect(self.service, self.path, self.interface, "Response",
                                self, SLOT("response(uint,QVariantMap)")):
            self.finish(None)
            return
        call = QDBusMessage.createMethodCall(self.service, "/org/freedesktop/portal/desktop",
                                              "org.freedesktop.portal.Background",
                                              "RequestBackground")
        call.setArguments(["", {"handle_token": token, "autostart": enabled,
                                "reason": "Open Android Workspace at desktop sign-in."}])
        reply = self.bus.call(call, timeout=2500)
        if (reply.type() != QDBusMessage.MessageType.ReplyMessage or not reply.arguments()
                or reply.arguments()[0].path() != self.path):
            self.finish(None)
            return
        self.timer.start(90000)

    @Slot("uint", "QVariantMap")
    def response(self, code, properties):
        self.finish(properties.get("autostart") if code == 0 else None)

    def finish(self, value):
        self.timer.stop()
        if self.path:
            self.bus.disconnect(self.service, self.path, self.interface, "Response", self,
                                SLOT("response(uint,QVariantMap)"))
            self.path = ""
        if isinstance(value, bool):
            self.active = value
            try:
                save_json(self.file, {"enabled": value})
            except OSError:
                self.done(self.active, False)
                return
        self.done(self.active, value is self.requested)


def startup_for(window, folder, done):
    try:
        if sys.platform == "win32":
            root = Path(__file__).resolve().parents[2]
            binary = root / "AndroidWorkspace.exe"
            if binary.is_file() and not (root / "android-workspace-package.json").exists():
                return WindowsStartup(binary, done)
        if os.environ.get("FLATPAK_ID") == "io.github.newdarwindev.AndroidWorkspace":
            return PortalStartup(window, folder, done)
    except (OSError, ValueError, ImportError):
        return None
    return None
