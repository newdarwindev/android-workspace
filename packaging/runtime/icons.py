"""Regenerate the static application icons from the project SVG with Qt."""
import os
from pathlib import Path
import struct

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[2] / "assets"


def main():
    app = QGuiApplication(["Android Workspace"])
    svg = QSvgRenderer(QByteArray((ROOT / "android-workspace.svg").read_bytes()))
    if not svg.isValid():
        raise ValueError("Expected a valid application icon")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    headers = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    bodies = bytearray()
    for size in sizes:
        image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        svg.render(painter)
        painter.end()
        stream = QBuffer()
        stream.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(stream, "PNG" if size >= 64 else "ICO"):
            raise ValueError("Cannot encode icon")
        frame = bytes(stream.data())
        if size < 64:
            frame = frame[22:]
        if size == 256:
            (ROOT / "android-workspace.png").write_bytes(frame)
        headers.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(frame),
                                   6 + 16 * len(sizes) + len(bodies)))
        bodies.extend(frame)
    (ROOT / "android-workspace.ico").write_bytes(headers + bodies)
    app.quit()


if __name__ == "__main__":
    main()
