"""Offscreen checks for the reusable Qt terminal view (no PTY or host process)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from desktop.terminal import Terminal


class TerminalWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.terminal = Terminal()
        self.terminal.resize(640, 240)
        self.terminal.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.terminal.close()

    def test_receives_vt_output_and_clear_resets_screen(self) -> None:
        self.terminal.feed(b"\x1b[31mred\x1b[0m plain\r\nsecond")
        self.assertEqual(self.terminal._screen.display[0][:9], "red plain")
        self.assertEqual(self.terminal._screen.display[1][:6], "second")
        self.terminal.clear()
        self.assertTrue(all(not line.strip() for line in self.terminal._screen.display))
        self.terminal.feed(b"\x1b]52;c;")
        self.terminal.clear()
        self.terminal.feed(b"recovered")
        self.assertIn("recovered", self.terminal._screen.display[0])

    def test_utf8_codepoint_can_span_output_chunks(self) -> None:
        self.terminal.feed(b"price: \xe2\x82")
        self.terminal.feed(b"\xac")
        self.assertIn("price: €", self.terminal._screen.display[0])

    def test_keyboard_input_is_emitted_as_bytes(self) -> None:
        received: list[bytes] = []
        self.terminal.input_bytes.connect(received.append)
        self.terminal.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier))
        self.terminal.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"))
        self.assertEqual(received, [b"\x1b[A", b"a"])

    def test_control_letter_uses_key_when_qt_text_is_control(self) -> None:
        received: list[bytes] = []
        self.terminal.input_bytes.connect(received.append)
        self.terminal.keyPressEvent(QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_C,
            Qt.KeyboardModifier.ControlModifier, "\x03",
        ))
        self.assertEqual(received, [b"\x03"])

    def test_tab_is_sent_to_terminal_without_changing_focus(self) -> None:
        received: list[bytes] = []
        self.terminal.input_bytes.connect(received.append)
        self.terminal.setFocus()
        self.app.sendEvent(self.terminal, QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t",
        ))
        self.assertEqual(received, [b"\t"])
        self.assertIs(self.app.focusWidget(), self.terminal)

    def test_resize_signal_reports_columns_then_rows(self) -> None:
        observed: list[tuple[int, int]] = []
        self.terminal.resized.connect(lambda cols, rows: observed.append((cols, rows)))
        self.terminal.resize(320, 120)
        self.app.processEvents()
        self.assertTrue(observed)
        self.assertEqual(observed[-1], (self.terminal.columns, self.terminal.rows))
        self.assertGreater(self.terminal.columns, 1)
        self.assertGreater(self.terminal.rows, 1)

    def test_zoom_changes_font_and_zero_resets(self) -> None:
        initial = self.terminal._font.pixelSize()
        initial_grid = (self.terminal.columns, self.terminal.rows)
        grid_events: list[tuple[int, int]] = []
        self.terminal.resized.connect(lambda cols, rows: grid_events.append((cols, rows)))
        self.terminal.set_zoom(1)
        self.assertEqual(self.terminal._font.pixelSize(), initial + 1)
        self.app.processEvents()
        self.assertNotEqual((self.terminal.columns, self.terminal.rows), initial_grid)
        self.assertEqual(grid_events[-1], (self.terminal.columns, self.terminal.rows))
        self.terminal.set_zoom(-1)
        self.assertEqual(self.terminal._font.pixelSize(), initial)
        self.terminal.set_zoom(1)
        self.terminal.set_zoom(0)
        self.assertEqual(self.terminal._font.pixelSize(), initial)

    def test_copy_and_paste_require_explicit_shortcuts(self) -> None:
        self.terminal.feed(b"copied")
        self.terminal._selection = ((0, 0), (0, 5))
        self.terminal._copy_selection()
        self.assertEqual(self.app.clipboard().text(), "copied")
        sent: list[bytes] = []
        self.terminal.input_bytes.connect(sent.append)
        self.app.clipboard().setText("paste")
        self.terminal.keyPressEvent(QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_V,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        ))
        self.assertEqual(sent, [b"paste"])

    def test_untrusted_osc_clipboard_sequence_is_display_only(self) -> None:
        before = self.app.clipboard().text()
        self.terminal.feed(b"\x1b]52;c;ZXZpbA==\x07visible")
        self.assertEqual(self.app.clipboard().text(), before)
        self.assertIn("visible", "".join(self.terminal._screen.display))

    def test_mocked_output_paints_terminal_color(self) -> None:
        self.terminal.resize(320, 120)
        self.terminal.feed(b"\x1b[31mR\x1b[0m")
        self.app.processEvents()
        image = self.terminal.grab().toImage()
        red_pixels = 0
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color.red() > 150 and color.green() < 160 and color.blue() < 170:
                    red_pixels += 1
        self.assertGreater(red_pixels, 0)

    def test_mocked_output_paints_truecolor_sgr(self) -> None:
        self.terminal.resize(320, 120)
        self.terminal.feed(b"\x1b[38;2;12;240;56mG\x1b[0m")
        self.app.processEvents()
        self.assertEqual(self.terminal._screen.buffer[0][0].fg, "0cf038")
        image = self.terminal.grab().toImage()
        green_pixels = 0
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color.green() > 150 and color.red() < 60 and color.blue() < 100:
                    green_pixels += 1
        self.assertGreater(green_pixels, 0)


if __name__ == "__main__":
    unittest.main()
