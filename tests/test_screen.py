"""Viewer checks without launching scrcpy or accessing a phone."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from phones import Phone
import screen


class ScreenTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(screen, "runtime", return_value=Path(tmp)))
        self.desktop = Mock()
        phone = Phone("test", "device", "1", "1-2", "Test phone")
        self.mirror = screen.Mirror(self.desktop, phone, screen.Profile(ratio=0.45), "🦊")
        self.addCleanup(self.mirror.close)

    def test_keyboard_switch_never_captures_mouse(self):
        with patch.object(screen.subprocess, "Popen") as start:
            for hid in (False, True):
                self.mirror.hid = hid
                self.mirror.start((0, 35, 480, 264))
                args = start.call_args.args[0]
                self.assertEqual([a for a in args if a.startswith("--mouse=")], ["--mouse=sdk"])
                self.assertEqual("--keyboard=uhid" in args, hid)
                self.assertNotIn("Left Alt", self.mirror.title())
                self.mirror.stop()

    def test_fitted_frame_does_not_trigger_rotation(self):
        # A wide screen may occupy a tall tile on a small desktop.
        box = (0, 35, 278, 364)
        self.mirror.window = 1
        self.mirror.placed = (2, box)
        self.mirror.landscape = True
        self.desktop.video_geometry.return_value = box, 268, 328
        self.assertGreater(self.mirror.view_ratio(), 1)
        self.desktop.video_geometry.return_value = (0, 35, 170, 400), 160, 364
        self.assertLess(self.mirror.view_ratio(), 1)
