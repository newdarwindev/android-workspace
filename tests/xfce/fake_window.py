"""Synthetic, offline phone screen shown in the real XFWM mirror window."""

import os
import signal
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gtk
from gi.repository import GdkX11
from Xlib import Xatom, display


values = dict(arg.split("=", 1) for arg in sys.argv[1:] if "=" in arg)
title = values["--window-title"]
model = next((name for name in ("Pixel 3a", "Galaxy S21", "Moto g 5G") if name in title), "Demo phone")
width = int(values["--window-width"])
height = round(width / 0.45)


def draw(area, cr):
    """Paint a consistent Android-like screen using synthetic local content."""
    allocation = area.get_allocation()
    w, h = allocation.width, allocation.height
    cr.scale(w / 360.0, h / 800.0)
    cr.set_source_rgb(0.055, 0.075, 0.10)
    cr.paint()

    def text(x, y, value, size, color=(0.91, 0.94, 0.98), bold=False):
        cr.select_font_face("Sans", 0, 1 if bold else 0)
        cr.set_font_size(size)
        cr.set_source_rgb(*color)
        cr.move_to(x, y)
        cr.show_text(value)

    def card(y, height, heading, detail, accent):
        cr.set_source_rgb(0.105, 0.14, 0.19)
        cr.new_path()
        cr.arc(32, y + 14, 14, 3.14, 4.71)
        cr.arc(328, y + 14, 14, 4.71, 6.28)
        cr.arc(328, y + height - 14, 14, 0, 1.57)
        cr.arc(32, y + height - 14, 14, 1.57, 3.14)
        cr.close_path()
        cr.fill()
        cr.set_source_rgb(*accent)
        cr.rectangle(30, y + 20, 4, height - 40)
        cr.fill()
        text(48, y + 36, heading, 17, bold=True)
        text(48, y + 65, detail, 13, (0.70, 0.77, 0.86))

    text(24, 32, "09:41", 13, bold=True)
    text(222, 32, "DEMO  ·  OFFLINE", 11, (0.44, 0.88, 0.68), True)
    text(24, 76, "Workspace preview", 22, bold=True)
    text(24, 101, "Offline synthetic phone screen", 12, (0.66, 0.73, 0.82))
    card(126, 104, "Sample data", "3 demo cards  ·  no real activity", (0.36, 0.74, 0.97))
    card(248, 112, "Fixture preview", "No build or test result", (0.42, 0.84, 0.66))
    card(378, 112, "Notes", "Display-only synthetic content", (0.94, 0.70, 0.36))
    text(24, 534, "Quick controls", 17, bold=True)
    for i, (label, color) in enumerate((("System", (0.24, 0.42, 0.61)),
                                         ("Logcat", (0.22, 0.49, 0.42)),
                                         ("Shell", (0.47, 0.35, 0.62)))):
        x = 24 + i * 106
        cr.set_source_rgb(*color)
        cr.rectangle(x, 552, 96, 56)
        cr.fill()
        text(x + 12, 586, label, 13, bold=True)
    text(24, 652, model, 15, bold=True)
    text(24, 677, "Synthetic fixture · no phone connected", 11, (0.65, 0.73, 0.82))
    cr.set_source_rgb(0.24, 0.31, 0.40)
    cr.rectangle(124, 755, 112, 4)
    cr.fill()


window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
window.set_title(title)
window.set_wmclass("scrcpy", "scrcpy")
window.set_default_size(width, height)
window.set_resizable(True)
window.move(int(values["--window-x"]), int(values["--window-y"]))
area = Gtk.DrawingArea()
area.connect("draw", draw)
window.add(area)
window.connect("destroy", Gtk.main_quit)
window.show_all()

# Preserve the PID-to-window lookup used by the actual desktop integration.
x = display.Display()
xwin = x.create_resource_object("window", window.get_window().get_xid())
xwin.change_property(x.intern_atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()])
x.sync()
signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())
Gtk.main()
