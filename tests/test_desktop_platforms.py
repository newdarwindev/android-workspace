"""Session lock, window restoration, sign-in and identity migration boundaries."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMainWindow
from desktop import app, bridge, identity, platforms, startup
from desktop.ui import Dashboard


class PrivateMapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.profiles = identity.Profiles(self.path)
        self.a, self.b, self.c = [bridge.identity(k) for k in ("SAMPLE1", "SAMPLE2", "SAMPLE3")]
        self.base = {self.a: {"emoji": "🌻", "name": "Example A"},
                     self.b: {"emoji": "🪐", "name": "Example B"},
                     self.c: {"emoji": "🎈", "name": "Example C"}}
        self.profiles.import_map(self.base)

    def test_explicit_import_retains_conflicting_preferences(self):
        self.profiles.import_map({self.b: {"emoji": "🌻", "name": "Correct phone"}})
        table = identity.Profiles(self.path).table
        self.assertEqual(table[self.b], {"name": "Correct phone", "emoji": "🌻"})
        self.assertEqual(table[self.a]["name"], "Example A")
        self.assertNotEqual(table[self.a]["emoji"], "🌻")
        backup, = self.path.glob("identities.before-*.json")
        self.assertEqual(identity.read_json(backup, {}), self.base)
        self.profiles.import_map(table)
        self.assertEqual(list(self.path.glob("identities.before-*.json")), [backup])

    def test_names_and_order_persist_without_moving_absent_phones(self):
        p = self.profiles
        with self.assertRaises(ValueError):
            p.rename(self.a, self.base[self.b])
        p.rename(self.a, {"emoji": "🐬", "name": "Personal choice"})
        p.move(self.a, 1, [self.a, self.c])
        p.move(self.a, 1, [self.a, self.c])
        reloaded = identity.Profiles(self.path)
        self.assertEqual(list(reloaded.table), [self.c, self.b, self.a])
        self.assertEqual(reloaded.table[self.a]["name"], "Personal choice")

    def test_no_broad_settings_or_pairing_in_import(self):
        for props in [{"name": "New", "emoji": "🎈", "connection": "local"},
                      {"name": "bad\nname", "emoji": "🌻"}]:
            with self.assertRaises(ValueError):
                self.profiles.import_map({self.a: props})
        self.assertEqual(identity.Profiles(self.path).table, self.base)


class PlatformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui = QApplication.instance() or QApplication(["desktop-check"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)

    def test_window_never_stranded_after_undock(self):
        window = QMainWindow()
        identity.save_json(self.path / "window.json",
                           {"geometry": [30000, 30000, 1200, 780], "maximized": False})
        platforms.restore(window, self.path)
        self.gui.processEvents()
        self.assertTrue(window.isVisible())
        self.assertTrue(any(s.availableGeometry().intersects(window.geometry())
                            for s in self.gui.screens()))
        platforms.remember(window, self.path)
        window.close()
        current = identity.read_json(self.path / "window.json", None)
        self.assertLess(current["geometry"][0], 30000)

    def test_lock_blocks_input_and_keeps_terminal(self):
        session = Mock()
        window = Dashboard()
        ctl = app.Application(window, identity.Profiles(self.path), scan=Mock())
        ctl.sessions = {"test": session}
        ctl.visible = True
        ctl.lock_changed(True)
        session.set_view.assert_called_once_with(visible=False)
        self.assertFalse(window.isEnabled())
        ctl.action("test", "input", b"never replay")
        session.action.assert_not_called()
        session.close.assert_not_called()
        ctl.lock_changed(False)
        self.assertTrue(window.isEnabled())
        ctl.action("test", "input", b"new")
        session.action.assert_called_once_with("input", b"new")
        ctl.close()
        session.close.assert_called_once_with()
        window.close()

    def test_sign_in_cannot_replace_an_unrecognized_command(self):
        with patch.dict("sys.modules", {"winreg": Mock()}):
            callback = Mock()
            option = startup.WindowsStartup(Path("App/AndroidWorkspace.exe"), callback)
            with patch.object(option, "current", return_value="Other"):
                option.request(True)
            option.registry.CreateKeyEx.assert_not_called()
            callback.assert_called_once_with(None, False)

    def test_portal_refusal_does_not_enable_sign_in(self):
        window = QMainWindow()
        callback = Mock()
        with patch("PySide6.QtDBus.QDBusConnection.sessionBus", return_value=Mock()):
            portal = startup.PortalStartup(window, self.path, callback)
            portal.requested = True
            portal.response(1, {})
            self.assertFalse(portal.active)
            self.assertFalse(portal.file.exists())
            portal.response(0, {"autostart": True})
            self.assertTrue(portal.active)
            self.assertEqual(identity.read_json(portal.file, {}), {"enabled": True})
        window.close()

