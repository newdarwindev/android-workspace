"""Monitor only this interactive desktop's lock state and restore its window safely."""
from __future__ import annotations

import ctypes
import os
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QRect, SLOT, Slot
from PySide6.QtWidgets import QApplication

from .identity import read_json, save_json


class WindowsLock(QAbstractNativeEventFilter):
    def __init__(self, window, changed):
        super().__init__()
        from ctypes import wintypes
        self.message = wintypes.MSG
        self.hwnd = wintypes.HWND(int(window.winId()))
        self.callback = changed
        self.wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
        self.wts.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
        self.wts.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
        self.listening = bool(self.wts.WTSRegisterSessionNotification(self.hwnd, 0))
        if not self.listening:
            changed(True)
            return
        QApplication.instance().installNativeEventFilter(self)
        # Windows 11 exposes the current lock flag via WTSSessionInfoEx.
        raw = ctypes.c_void_p()
        size = wintypes.DWORD()
        query = self.wts.WTSQuerySessionInformationW
        query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                          ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
        if not query(None, 0xFFFFFFFF, 25, ctypes.byref(raw), ctypes.byref(size)):
            changed(True)
            return
        try:
            class SessionHeader(ctypes.Structure):
                _fields_ = [("level", wintypes.DWORD), ("padding", wintypes.DWORD),
                            ("session", wintypes.DWORD), ("state", wintypes.DWORD),
                            ("flags", wintypes.LONG)]
            if size.value < ctypes.sizeof(SessionHeader):
                changed(True)
                return
            info = SessionHeader.from_address(raw.value)
            changed(info.level != 1 or info.state != 0 or info.flags != 1)
        finally:
            self.wts.WTSFreeMemory(raw)

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            native = self.message.from_address(int(message))
            if native.hwnd == self.hwnd.value and native.message == 0x02B1:
                # Lock/unlock, console and remote disconnect/reconnect.
                if native.wParam in (2, 4, 7):
                    self.callback(True)
                elif native.wParam in (1, 3, 8):
                    self.callback(False)
        return False

    def close(self):
        QApplication.instance().removeNativeEventFilter(self)
        self.wts.WTSUnRegisterSessionNotification(self.hwnd)


class GnomeLock(QObject):
    def __init__(self, window, changed):
        super().__init__(window)
        from PySide6.QtDBus import QDBusConnection, QDBusMessage
        self.callback = changed
        self.bus = QDBusConnection.sessionBus()
        self.service = "org.gnome.ScreenSaver"
        self.path = "/org/gnome/ScreenSaver"
        self.listening = self.bus.connect(self.service, self.path, self.service, "ActiveChanged",
                                          self, SLOT("changed(bool)"))
        call = QDBusMessage.createMethodCall(self.service, self.path, self.service, "GetActive")
        reply = self.bus.call(call, timeout=1500)
        if self.listening and reply.type() == QDBusMessage.MessageType.ReplyMessage:
            self.changed(bool(reply.arguments()[0]))
        elif os.environ.get("XDG_CURRENT_DESKTOP", "").upper().find("GNOME") >= 0:
            self.changed(True)

    @Slot(bool)
    def changed(self, value):
        self.callback(value)

    def close(self):
        if self.listening:
            self.bus.disconnect(self.service, self.path, self.service, "ActiveChanged",
                                self, SLOT("changed(bool)"))


def observe_lock(window, changed):
    if sys.platform == "win32":
        return WindowsLock(window, changed)
    if sys.platform.startswith("linux") and (
            "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
            or os.environ.get("FLATPAK_ID", "") == "io.github.newdarwindev.AndroidWorkspace"):
        return GnomeLock(window, changed)
    return None


def restore(window, folder):
    try:
        data = read_json(folder / "window.json", {})
        rect = QRect(*data.get("geometry", []))
        if rect.width() >= 650 and rect.height() >= 480:
            # A removed dock or changed scaling should never strand a window.
            area = next((s.availableGeometry() for s in QApplication.screens()
                         if s.availableGeometry().contains(rect.center())), None)
            if area and area.contains(rect):
                window.setGeometry(rect)
                if data.get("maximized") is True:
                    window.showMaximized()
                else:
                    window.show()
                return
    except (OSError, ValueError, AttributeError, TypeError, OverflowError):
        pass
    area = QApplication.primaryScreen().availableGeometry()
    if area.width() <= 1366 or area.height() < 860:
        window.showMaximized()
    else:
        window.resize(min(area.width(), 1440), 850)
        window.show()


def remember(window, folder):
    rect = window.normalGeometry()
    if rect.isValid():
        try:
            save_json(folder / "window.json", {"geometry": list(rect.getRect()),
                                                "maximized": window.isMaximized()})
        except OSError:
            pass

def check_desktop(app, report=None):
    """Exercise a native interactive window with fixtures, without reading any phone."""
    from PySide6.QtCore import QTimer
    from . import __version__, synthetic
    from .live import publish
    from .payload import installed
    import datetime as dt
    from .ui import Dashboard

    name = app.platformName().lower()
    result = {"schema": 1, "version": __version__, "kind": "desktop",
              "backend": name if name in ("windows", "xcb", "wayland", "wayland-egl") else "other",
              "status": "pending", "payload": installed(),
              "started_utc": dt.datetime.now(dt.timezone.utc).isoformat()}
    if result["backend"] == "other":
        publish(result, report)
        return 2
    window = Dashboard()
    window.setWindowTitle("Android Workspace · synthetic desktop check")
    area = app.primaryScreen().availableGeometry()
    window.resize(min(1280, area.width()), min(800, area.height()))
    state = []
    watcher = observe_lock(window, state.append)

    def check():
        window_handle = window.windowHandle()
        visible = window_handle and window_handle.isExposed() and window.isVisible()
        fits = all(t.width() > 0 and t.height() > 0 and t.isVisible()
                   for t in window.tiles.values()) and len(window.tiles) == 6
        if visible and fits and not any(state):
            result["status"] = "passed"
        result["lock_monitor"] = bool(watcher and getattr(watcher, "listening", False))
        window.close()
        app.quit()

    try:
        if not any(state):
            window.show()
            synthetic.populate(window, "grid")
            QTimer.singleShot(1700, check)
            app.exec()
        publish(result, report)
        return 0 if result["status"] == "passed" else 2
    finally:
        if watcher:
            watcher.close()
