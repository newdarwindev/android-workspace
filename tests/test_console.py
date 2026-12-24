"""Check the compact GTK/VTE controls on an opt-in virtual display."""

import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(os.environ.get("AW_TEST_XVFB") == "1", "Run under Xvfb as in tests/README.md")
class ConsoleTests(unittest.TestCase):
    def test_compact_controls_and_manual_zoom(self):
        import console
        from console import Gdk, Gtk
        from phones import Phone
        from screen import Profile
        from workspaces import Desktop

        console.css()
        Gdk.Screen.get_default().set_resolution(96)
        desktop = Desktop()
        self.addCleanup(desktop.x.close)
        app = Mock(desktop=desktop, table={"test": {"session": "test"}})
        mirror = Mock(profile=Profile(has_hid=True), pause=False, status="Live", hid=False)
        phone = Phone("test", "device", "1", "1-2", "Test Phone")
        self.enterContext(patch.object(console.Console, "launch"))
        self.enterContext(patch.object(console, "balance"))
        zoom = self.enterContext(patch.object(console, "zoom"))
        c = console.Console(app, phone, mirror, "🦊")
        self.addCleanup(c.close)
        c.ready = True
        box = (0, 300, 480, 780)
        c.put(0, box, True)
        c.refresh(True, box)
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

        header, terminal = c.win.get_child().get_children()
        self.assertLessEqual(header.get_allocated_height(), 24)
        self.assertIn(c.term, terminal.get_children())
        self.assertEqual(c.win.get_title().count("🦊"), 1)
        flags, _, decor, *_ = desktop.prop("_MOTIF_WM_HINTS", desktop.win(c.xid))
        self.assertTrue(flags & 2)
        self.assertEqual(decor, 110)
        c.show_selection("shell", frozenset())
        shell = c.selectors["shell"][0]
        self.assertTrue(shell.get_style_context().has_class("selected"))
        self.assertFalse(shell.get_active())
        for role, (b, _) in c.selectors.items():
            self.assertIsNone(b.get_label())
            self.assertTrue(b.get_accessible().get_name())
            b.clicked()
            c.show_selection(role, frozenset([role]))
            zoom.assert_called_once_with("test", role, shift=False)
            zoom.reset_mock()
            self.assertEqual([k for k, (btn, _) in c.selectors.items() if btn.get_active()], [role])
            self.assertIn("Restore split", b.get_tooltip_text())
        with patch.object(Gtk, "get_current_event_state", return_value=(True, Gdk.ModifierType.SHIFT_MASK)):
            shell.clicked()
        zoom.assert_called_once_with("test", "shell", shift=True)
        zoom.reset_mock()
        c.show_selection("logs", frozenset({"shell", "logs"}))
        self.assertEqual({k for k, (btn, _) in c.selectors.items() if btn.get_active()}, {"shell", "logs"})
        self.assertFalse(shell.get_style_context().has_class("selected"))
        self.assertTrue(c.selectors["logs"][0].get_style_context().has_class("selected"))
        self.assertIn("Shift-click to remove", shell.get_tooltip_text())
        self.assertIn("Shift-click to add", c.selectors["stats"][0].get_tooltip_text())

        c.show_selection("stats", frozenset())
        zoom.assert_not_called()
        self.assertFalse(any(btn.get_active() for btn, _ in c.selectors.values()))
        self.assertTrue(c.selectors["stats"][0].get_style_context().has_class("selected"))

        # A click during disconnect should undo GTK's optimistic toggle.
        zoom.side_effect = RuntimeError("No tmux session")
        app.sync_panes.side_effect = lambda: c.show_selection("stats", frozenset())
        shell.clicked()
        self.assertFalse(shell.get_active())
        app.warn.assert_called_once()

        self.assertEqual(c.font_size, 8.5)
        mask = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        c.keypress(c.term, SimpleNamespace(keyval=Gdk.KEY_underscore, state=mask))
        c.refresh(True, (0, 0, 900, 600))
        self.assertEqual(c.font_size, 10)
        self.assertAlmostEqual(c.term.get_font_scale(), 0.9)
        c.keypress(c.term, SimpleNamespace(keyval=Gdk.KEY_parenright, state=mask))
        self.assertEqual(c.term.get_font_scale(), 1)

        c.action.clicked()
        self.assertTrue(mirror.pause)
        c.ready, c.hold = False, True
        c.refresh(True, box)
        self.assertFalse(c.selectors["stats"][0].get_visible())
        self.assertFalse(c.retry_btn.get_visible())
        self.assertTrue(shell.get_tooltip_text().startswith("Attach"))
        shell.clicked()
        self.assertFalse(c.hold)
