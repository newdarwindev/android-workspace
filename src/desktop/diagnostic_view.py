"""Render generated RGB gauge and log colors as text. No HTML or terminal actions."""
from __future__ import annotations

import re

from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor

SGR = re.compile(r"\x1b\[(?:38;2;([0-9]{1,3});([0-9]{1,3});([0-9]{1,3})|0?)m")
CONTROL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def write(widget, text: str, *, append: bool):
    """Honor only the three-channel foreground colors emitted by diagnostics.py."""
    doc = widget.document()
    position = QTextCursor(doc)
    scroll = widget.verticalScrollBar()
    old = scroll.value()
    following = old == scroll.maximum()
    position.beginEditBlock()
    if append and widget.property("received"):
        position.movePosition(QTextCursor.MoveOperation.End)
        if not doc.isEmpty():
            position.insertBlock()
    else:
        position.select(QTextCursor.SelectionType.Document)
        position.removeSelectedText()
        widget.setProperty("received", True)
    fmt = QTextCharFormat()
    offset = 0
    for match in SGR.finditer(text):
        if match.start() != offset:
            position.insertText(CONTROL.sub("", text[offset:match.start()]), fmt)
        fmt = QTextCharFormat()
        if match[1] is not None:
            channels = tuple(map(int, match.groups()))
            if max(channels) <= 255:
                fmt.setForeground(QColor(*channels))
        offset = match.end()
    if offset < len(text):
        position.insertText(CONTROL.sub("", text[offset:]), fmt)
    position.endEditBlock()
    scroll.setValue(scroll.maximum() if append and following else old)
