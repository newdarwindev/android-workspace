"""Small native Qt terminal display backed by pyte.

The widget deliberately does not create a process or interpret host commands.  It
accepts terminal output with :meth:`feed` and exposes encoded keyboard input via
``input_bytes`` for an owning session to route.
"""

from __future__ import annotations

import codecs
from typing import Any

import pyte
from wcwidth import wcwidth
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QKeyEvent, QPainter
from PySide6.QtWidgets import QApplication, QWidget


_PALETTE = {
    "black": "#17191f", "red": "#f07178", "green": "#c3e88d",
    "brown": "#ffcb6b", "blue": "#82aaff", "magenta": "#c792ea",
    "cyan": "#89ddff", "white": "#d0d7e2", "brightblack": "#676e83",
    "brightred": "#ff8b92", "brightgreen": "#d8f5aa", "brightbrown": "#ffe08a",
    "brightblue": "#9dbbff", "brightmagenta": "#d9a8ff", "brightcyan": "#a8e8ff",
    "brightwhite": "#f4f7fb",
}
_ANSI16 = tuple(_PALETTE.values())


def _color(value: Any, default: QColor) -> QColor:
    if value in (None, "default", "default_fg", "default_bg"):
        return QColor(default)
    if isinstance(value, int):
        return QColor(_ANSI16[value % 16])
    text = str(value).lower()
    if text in _PALETTE:
        return QColor(_PALETTE[text])
    if text.startswith("#"):
        return QColor(text)
    if len(text) == 6 and all(char in "0123456789abcdef" for char in text):
        # pyte represents SGR 38;2/48;2 colors as six bare hexadecimal digits.
        return QColor(f"#{text}")
    try:
        index = int(text)
    except ValueError:
        return QColor(default)
    if 0 <= index < 16:
        return QColor(_ANSI16[index])
    if index < 232:
        index -= 16
        levels = (0, 95, 135, 175, 215, 255)
        return QColor(levels[index // 36], levels[(index // 6) % 6], levels[index % 6])
    if index < 256:
        level = 8 + (index - 232) * 10
        return QColor(level, level, level)
    return QColor(default)


class Terminal(QWidget):
    """A monospace, scrollable VT screen with explicit input and resize signals."""

    input_bytes = Signal(bytes)
    resized = Signal(int, int)  # columns, rows

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.setMinimumSize(24, 24)
        self.setStyleSheet("background: #17191f; color: #d0d7e2;")

        self._columns = 80
        self._rows = 24
        self._base_size = 12
        self._zoom = 0
        families = {name.casefold(): name for name in QFontDatabase.families()}
        family = next((families[name.casefold()] for name in (
            "Menlo", "Consolas", "DejaVu Sans Mono", "Liberation Mono", "Fira Code",
        ) if name.casefold() in families), None)
        self._font = QFont(family) if family else QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self._font.setStyleHint(QFont.StyleHint.Monospace)
        self._font.setPixelSize(self._base_size)
        self._metrics = self._font_metrics()
        self._screen = pyte.HistoryScreen(self._columns, self._rows, history=5000)
        self._stream = pyte.Stream(self._screen)
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._pending_escape = False
        self._in_osc = False
        self._osc_escape = False
        self._scroll = 0.0
        self._selection: tuple[tuple[int, int], tuple[int, int]] | None = None
        self._selecting = False
        self._last_resize = (0, 0)
        self._cursor_visible = True
        self.setMouseTracking(True)

    @property
    def columns(self) -> int:
        return self._columns

    @property
    def rows(self) -> int:
        return self._rows

    def feed(self, data: bytes) -> None:
        """Apply terminal output bytes to the local VT screen and repaint."""
        if not data:
            return
        safe = bytearray()
        for byte in data:
            if self._in_osc:
                if self._osc_escape:
                    if byte == ord("\\"):
                        self._in_osc = self._osc_escape = False
                    else:
                        self._osc_escape = byte == 0x1B
                        if byte == 0x07:
                            self._in_osc = self._osc_escape = False
                elif byte == 0x1B:
                    self._osc_escape = True
                elif byte == 0x07:
                    self._in_osc = False
                continue
            if self._pending_escape:
                if byte == ord("]"):
                    self._in_osc = True
                    self._pending_escape = False
                    continue
                safe.append(0x1B)
                self._pending_escape = False
            if byte == 0x1B:
                self._pending_escape = True
            else:
                safe.append(byte)
        if self._pending_escape:
            # Hold ESC until the following chunk tells us whether it starts OSC.
            pass
        if safe:
            self._stream.feed(self._decoder.decode(safe, final=False))
        self._cursor_visible = bool(getattr(self._screen, "cursor", None) and self._screen.cursor.hidden is False)
        self._selection = None
        self._scroll = 0.0
        self.update()

    def clear(self) -> None:
        self._screen.reset()
        self._stream = pyte.Stream(self._screen)
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._pending_escape = self._in_osc = self._osc_escape = False
        self._selection = None
        self._scroll = 0.0
        self.update()

    def set_zoom(self, delta: int) -> None:
        """Change font size one step, or reset to the default when delta is zero."""
        self._zoom = 0 if delta == 0 else max(-6, min(10, self._zoom + (1 if delta > 0 else -1)))
        self._font.setPixelSize(max(7, min(30, self._base_size + self._zoom)))
        self._metrics = self._font_metrics()
        self._update_size()
        self.update()

    def _font_metrics(self) -> tuple[float, float, float]:
        from PySide6.QtGui import QFontMetricsF
        metrics = QFontMetricsF(self._font)
        return max(1.0, metrics.horizontalAdvance("M")), max(1.0, metrics.height()), metrics.ascent()

    def _update_size(self) -> None:
        width, height = self._metrics[:2]
        columns = max(1, int(self.contentsRect().width() // width))
        rows = max(1, int(self.contentsRect().height() // height))
        if (columns, rows) == (self._columns, self._rows):
            return
        self._columns, self._rows = columns, rows
        self._screen.resize(lines=rows, columns=columns)
        if self._last_resize != (columns, rows):
            self._last_resize = (columns, rows)
            self.resized.emit(columns, rows)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._update_size()
        self.update()

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor("#17191f"))
        painter.setFont(self._font)
        cell_w, cell_h, ascent = self._metrics
        lines = self._all_lines()
        max_top = max(0, len(lines) - self._rows)
        top = max(0, max_top - int(self._scroll))
        y_offset = int((self._scroll % 1.0) * cell_h)
        default_fg, default_bg = QColor("#d0d7e2"), QColor("#17191f")
        selection = self._ordered_selection()
        for visible_row in range(self._rows + 1):
            line_index = top + visible_row
            if line_index >= len(lines):
                break
            line = lines[line_index]
            y = int(visible_row * cell_h - y_offset)
            for column in range(self._columns):
                char = line.get(column)
                if char is None:
                    continue
                text = char.data or " "
                fg, bg = _color(char.fg, default_fg), _color(char.bg, default_bg)
                if getattr(char, "reverse", False):
                    fg, bg = bg, fg
                if selection and self._in_selection(line_index, column, selection):
                    fg, bg = QColor("#17191f"), QColor("#89ddff")
                x = int(column * cell_w)
                painter.fillRect(QRect(x, y, max(1, int(cell_w + 0.5)), int(cell_h + 1)), bg)
                if text.strip() or text != " ":
                    painter.setPen(fg)
                    font = QFont(self._font)
                    font.setBold(bool(getattr(char, "bold", False)))
                    font.setItalic(bool(getattr(char, "italics", False)))
                    painter.setFont(font)
                    if wcwidth(text[0]) != 0:
                        painter.drawText(QPoint(x, int(y + ascent)), text)
                    painter.setFont(self._font)
                if getattr(char, "underscore", False):
                    painter.fillRect(QRect(x, y + int(cell_h) - 1, max(1, int(cell_w)), 1), fg)
        cursor = getattr(self._screen, "cursor", None)
        if self.hasFocus() and self._cursor_visible and cursor and not cursor.hidden and self._scroll < 0.5:
            painter.fillRect(QRect(int(cursor.x * cell_w), int((top + cursor.y) * cell_h - y_offset), 2, int(cell_h)), QColor("#d0d7e2"))
        painter.end()

    def _all_lines(self) -> list[Any]:
        history = getattr(getattr(self._screen, "history", None), "top", ())
        lines = list(history)
        lines.extend(self._screen.buffer[row] for row in range(self._rows) if row in self._screen.buffer)
        return lines

    def _ordered_selection(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        if self._selection is None:
            return None
        a, b = self._selection
        return (a, b) if a <= b else (b, a)

    @staticmethod
    def _in_selection(row: int, column: int, selection: tuple[tuple[int, int], tuple[int, int]]) -> bool:
        start, end = selection
        return (row, column) >= start and (row, column) <= end

    def _position(self, point: QPoint) -> tuple[int, int]:
        cell_w, cell_h, _ = self._metrics
        lines = self._all_lines()
        top = max(0, len(lines) - self._rows - int(self._scroll))
        row = top + max(0, min(self._rows - 1, int((point.y() + int(self._scroll % 1 * cell_h)) // cell_h)))
        column = max(0, min(self._columns - 1, int(point.x() // cell_w)))
        return row, column

    def _copy_selection(self) -> None:
        selection = self._ordered_selection()
        if selection is None:
            return
        lines = self._all_lines()
        start, end = selection
        chunks: list[str] = []
        for row in range(start[0], min(end[0], len(lines) - 1) + 1):
            first = start[1] if row == start[0] else 0
            last = end[1] if row == end[0] else self._columns - 1
            text = "".join((lines[row].get(col).data if lines[row].get(col) else " ") for col in range(first, last + 1))
            chunks.append(text.rstrip())
        QApplication.clipboard().setText("\n".join(chunks))

    def mousePressEvent(self, event: Any) -> None:
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if event.button() == Qt.MouseButton.LeftButton:
            self._selection = (self._position(event.position().toPoint()),) * 2
            self._selecting = True
            self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        if self._selecting and self._selection:
            self._selection = (self._selection[0], self._position(event.position().toPoint()))
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._selecting = False
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: Any) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        pixel_delta = event.pixelDelta().y()
        if pixel_delta:
            movement = pixel_delta / self._metrics[1]
        else:
            movement = (event.angleDelta().y() / 120.0) * 3.0
        max_scroll = max(0, len(self._all_lines()) - self._rows)
        self._scroll = max(0.0, min(float(max_scroll), self._scroll + movement))
        self.update()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier and mods & Qt.KeyboardModifier.ShiftModifier:
            if key == Qt.Key.Key_C:
                self._copy_selection()
                return
            if key == Qt.Key.Key_V:
                text = QApplication.clipboard().text()
                if text:
                    self.input_bytes.emit(text.encode("utf-8"))
                return
        if mods & Qt.KeyboardModifier.ControlModifier and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus, Qt.Key.Key_0):
            self.set_zoom(0 if key == Qt.Key.Key_0 else (1 if key != Qt.Key.Key_Minus else -1))
            return
        sequences = {
            Qt.Key.Key_Return: b"\r", Qt.Key.Key_Enter: b"\r", Qt.Key.Key_Backspace: b"\x7f",
            Qt.Key.Key_Tab: b"\t", Qt.Key.Key_Escape: b"\x1b", Qt.Key.Key_Up: b"\x1b[A",
            Qt.Key.Key_Down: b"\x1b[B", Qt.Key.Key_Right: b"\x1b[C", Qt.Key.Key_Left: b"\x1b[D",
            Qt.Key.Key_Home: b"\x1b[H", Qt.Key.Key_End: b"\x1b[F", Qt.Key.Key_Delete: b"\x1b[3~",
            Qt.Key.Key_Insert: b"\x1b[2~", Qt.Key.Key_PageUp: b"\x1b[5~", Qt.Key.Key_PageDown: b"\x1b[6~",
        }
        if key in sequences:
            if key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown) and not (mods & Qt.KeyboardModifier.ShiftModifier):
                self._scroll = max(0.0, min(float(max(0, len(self._all_lines()) - self._rows)), self._scroll + (self._rows - 1 if key == Qt.Key.Key_PageUp else -(self._rows - 1))))
                self.update()
            else:
                self.input_bytes.emit(sequences[key])
            return
        if mods & Qt.KeyboardModifier.ControlModifier:
            if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
                self.input_bytes.emit(bytes((key - Qt.Key.Key_A + 1,)))
                return
            if len(event.text()) == 1 and event.text() in "@[\\]^_":
                self.input_bytes.emit(bytes((ord(event.text()) & 0x1F,)))
                return
            if key == Qt.Key.Key_Space:
                self.input_bytes.emit(b"\x00")
                return
        if event.text() and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)):
            self.input_bytes.emit(event.text().encode("utf-8"))
            return
        super().keyPressEvent(event)
