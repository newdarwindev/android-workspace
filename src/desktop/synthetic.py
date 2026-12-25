"""Fictional phone fixtures for local UI review and screenshot automation."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen


SCENARIOS = ("idle", "single", "grid", "mixed", "zoom", "paused", "panes", "wireless")

_PHONES = [
    ("demo-01", "Pixel 3a", "🌻", 0.46, "USB", ""),
    ("demo-02", "Galaxy S21", "🪐", 0.48, "Wi-Fi", ""),
    ("demo-03", "Moto g 5G", "🎈", 0.47, "USB", ""),
    ("demo-04", "Redmi Note 9 Pro", "🐬", 0.44, "USB", ""),
    ("demo-05", "Pixel 3a", "🌼", 0.46, "Wi-Fi", ""),
    ("demo-06", "Galaxy S21", "🪁", 0.49, "USB", ""),
]


def fixture_devices(scenario: str) -> list[dict]:
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown synthetic scenario: {scenario}")
    if scenario == "idle":
        return []
    count = 1 if scenario == "single" else 2 if scenario in ("zoom", "wireless") else 4 if scenario in ("mixed", "panes") else 6
    items = []
    for index, (device_id, name, emoji, ratio, link, android) in enumerate(_PHONES[:count]):
        landscape = scenario == "mixed" and index in (1, 3)
        item = {
            "id": device_id,
            "name": name,
            "emoji": emoji,
            "link": ("Wi-Fi" if index == 1 else link) if scenario == "wireless" else link,
            "state": "waiting" if scenario == "wireless" and index == 1 else "ready",
            "paused": scenario == "paused" and index == 2,
            "keyboard": "uhid" if index == 0 and scenario in ("grid", "mixed") else "sdk",
            "ratio": (1 / ratio if landscape else ratio),
            "android": android,
            "status": "",
        }
        items.append(item)
    return items


def demo_frame(device: dict, *, clock: str = "09:41") -> QImage:
    """Paint a fictional, privacy-safe Android home screen image."""
    ratio = float(device.get("ratio", .46))
    if ratio > 1:
        width, height = 960, round(960 / ratio)
    else:
        width, height = 540, 1170
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#182535"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # Soft abstract wallpapers are intentionally synthetic and contain no personal content.
    painter.fillRect(image.rect(), QColor("#1b2b3e"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#314f65"))
    painter.drawEllipse(int(width * .48), int(height * .15), int(width * .92), int(height * .55))
    painter.setBrush(QColor("#24594f"))
    painter.drawEllipse(-int(width * .35), int(height * .44), int(width * .98), int(height * .5))
    painter.setPen(QColor("#eff6fb"))
    painter.setFont(QFont("Inter", max(12, width // 28), QFont.Weight.DemiBold))
    painter.drawText(28, 44, clock)
    painter.setPen(QColor("#a9bdcb"))
    painter.setFont(QFont("Inter", max(8, width // 54)))
    painter.drawText(width - 168, 42, "◉ 5G   ▰ 82%")
    painter.setPen(QColor("#eaf3f5"))
    painter.setFont(QFont("Inter", max(17, width // 13), QFont.Weight.Light))
    painter.drawText(30, int(height * .29), "Good morning")
    painter.setPen(QColor("#c1d4dc"))
    painter.setFont(QFont("Inter", max(9, width // 42)))
    painter.drawText(32, int(height * .33), "Your workspace is ready")
    names = [("Notes", "✎"), ("Gallery", "▧"), ("Maps", "⌖"), ("Settings", "⚙")]
    size = min(86, int(width * .15))
    start_y = int(height * .69) if ratio <= 1 else int(height * .52)
    gap = (width - 2 * 24 - 4 * size) // 3
    for i, (name, glyph) in enumerate(names):
        x = 24 + i * (size + gap)
        painter.setBrush(QColor("#d8eced"))
        painter.drawRoundedRect(x, start_y, size, size, 22, 22)
        painter.setPen(QColor("#24404c"))
        painter.setFont(QFont("Inter", max(16, size // 2), QFont.Weight.Medium))
        painter.drawText(x, start_y, size, size, Qt.AlignmentFlag.AlignCenter, glyph)
        painter.setPen(QColor("#d8e5e7"))
        painter.setFont(QFont("Inter", max(7, width // 65)))
        painter.drawText(x - 4, start_y + size + 22, size + 8, 20, Qt.AlignmentFlag.AlignCenter, name)
    painter.setPen(QPen(QColor(220, 239, 240, 180), 1))
    painter.setBrush(QColor(238, 247, 248, 28))
    painter.drawRoundedRect(26, height - 88, width - 52, 58, 28, 28)
    painter.setPen(QColor("#e5f0f1"))
    painter.setFont(QFont("Inter", max(9, width // 48)))
    painter.drawText(48, height - 51, "◉   Search apps and devices")
    painter.end()
    return image


def populate(window, scenario: str = "grid") -> None:
    """Fill a Dashboard with fictional hardware, status, frames and diagnostic text."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown synthetic scenario: {scenario}")
    window.set_synthetic_mode(True)
    window.set_devices(fixture_devices(scenario))
    if scenario == "idle":
        window.set_status("Connect a phone by USB or use an already paired wireless device.")
        return
    for index, device in enumerate(fixture_devices(scenario)):
        image = demo_frame(device, clock=f"09:{41 + index:02d}")
        window.set_frame(device["id"], image)
        window.set_system(device["id"], _system_text(device, index))
        window.append_log(device["id"], _log_text(device, index))
        window.feed_terminal(device["id"], _terminal_text(device, index).encode())
    if scenario == "zoom":
        window._set_zoom("demo-01")
    elif scenario == "panes":
        tile = window.tiles["demo-01"]
        tile.multi_btn.setChecked(True)
        tile._selected_panes = {"SSH", "Logcat"}
        tile._focused_pane = "Logcat"
        for pane, button in tile.pane_buttons.items():
            button.setChecked(pane in tile._selected_panes)
        tile._render_panes()
        window._set_zoom("demo-01")
    window.set_status("")


def _terminal_text(device, index):
    return (f"SYNTHETIC PREVIEW · SAMPLE DATA\r\n$ workspace status\r\n{device['name']}  sample  ·  {device['link']}\r\n"
            "Android runtime: sample value only\r\n$ _")


def _system_text(device, index):
    return (f"SYNTHETIC TELEMETRY · SAMPLE DATA\nDEVICE       {device['name']}\nMODEL        {device['name']}\n"
            f"CONNECTION   {device['link']} · sample\nCPU          sample value only\n"
            "MEMORY       sample value only\nBATTERY      sample value only\n"
            "TEMPERATURE  sample value only\nUPTIME       sample value only\n")


def _log_text(device, index):
    return (f"SYNTHETIC LOG · SAMPLE DATA\n09:41:2{index}.104  I Workspace   frame stream ready · {device['link']}\n"
            f"09:41:2{index}.210  D SurfaceFlinger   display config stable\n"
            f"09:41:2{index}.482  I InputDispatcher   pointer channel active\n"
            f"09:41:2{index}.733  D PowerManager   interactive=true\n")
