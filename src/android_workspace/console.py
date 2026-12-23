"""A VTE SSH terminal next to each phone mirror. No host-shell fallback."""

import os
import signal
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gdk, GdkX11, GLib, Gtk, Pango, Vte
from Xlib import error

from mux import attach_args, balance, size_client, zoom

STYLE = b"""
window.android, .android .panel { background-color:#10151e; color:#e6edf5; }
.android .head { background-color:#1b2330; border-bottom:1px solid #344150; padding:12px 15px; }
.android .foot { background-color:#1b2330; border-top:1px solid #313d4a; padding:9px 15px; }
.android .title { font-size:16px; font-weight:700; color:#f1f6fc; }
.android .identity { font-size:26px; }
.android .minor { color:#adbdce; font-size:13px; }
.android .live { color:#68dcac; font-size:13px; font-weight:bold; }
.android .wait { color:#f4c27b; font-size:13px; }
.android .badge { color:#9dc4f7; font-family:monospace; font-size:13px; }
.android button { border-radius:6px; padding:5px 10px; color:#e5edf7; border:1px solid #42516a;
                  background-image:none; background-color:#253247; box-shadow:none; text-shadow:none; }
.android button:hover { background-color:#354760; }
.android button:active { background-color:#152031; }
.android button:disabled { color:#8290a4; }
.android .welcome { padding:32px; }
"""


def css():
    sheet = Gtk.CssProvider()
    sheet.load_from_data(STYLE)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), sheet, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def styled(widget, *classes):
    for c in classes:
        widget.get_style_context().add_class(c)
    return widget


def row(gap=10):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=gap)


def column(gap=0):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=gap)


def label(text, kind="minor"):
    result = styled(Gtk.Label(label=text, xalign=0), kind)
    result.set_ellipsize(Pango.EllipsizeMode.END)
    result.set_width_chars(1)
    return result


def fixed(text, kind="minor"):
    return styled(Gtk.Label(label=text, xalign=0), kind)


def button(text, action, hint):
    b = Gtk.Button(label=text)
    b.set_tooltip_text(hint)
    b.connect("clicked", lambda *a: action())
    b.set_can_focus(False)
    return b


def color(value):
    c = Gdk.RGBA()
    c.parse(value)
    return c


class Window:
    def __init__(self, desktop, name, title):
        self.desktop = desktop
        self.win = styled(Gtk.Window(title=title), "android")
        self.win.set_wmclass(name, "AndroidWorkspace")
        self.win.set_icon_name("scrcpy")
        self.win.set_focus_on_map(False)
        self.win.set_gravity(Gdk.Gravity.NORTH_WEST)
        self.win.connect("delete-event", self.minimize)
        self.xid = None
        self.placed = None
        self.correction = 0
        self.closed = False

    def minimize(self, *_):
        self.win.iconify()
        return True

    def put(self, index, box, check):
        if self.closed:
            return
        now = time.monotonic()
        if self.xid is None:
            x, y, w, h = box
            self.win.set_default_size(max(240, w - 10), max(140, h - 36))
            self.win.move(x, y)
            self.win.realize()
            Gdk.Display.get_default().sync()
            self.xid = GdkX11.X11Window.get_xid(self.win.get_window())
            self.desktop.place(self.xid, index, pre=True)
            self.desktop.x.sync()
            # Xfwm can replace a pre-map workspace property while it adds the
            # frame. Repeat the request in X11 order after the first map.
            self.win.show_all()
            Gdk.Display.get_default().sync()
            self.win.get_window().move_to_desktop(index)
            Gdk.Display.get_default().flush()
            self.desktop.place(self.xid, index)
            self.correction = now + 0.45
        try:
            if check or self.correction or self.placed != (index, box):
                if self.desktop.desktop_of(self.xid) != index:
                    self.desktop.place(self.xid, index)
            if self.placed != (index, box) or (self.correction and now >= self.correction):
                # Header controls change their minimum size in the next GTK
                # layout cycle when a phone arrives or leaves.
                self.correction = 0 if self.placed == (index, box) else now + 0.4
                self.desktop.align(self.xid, box)
                self.placed = (index, box)
        except error.XError:
            pass

    def reveal(self):
        self.win.deiconify()
        self.placed = None

    def close(self):
        self.closed = True
        self.win.destroy()


class Welcome(Window):
    def __init__(self, desktop):
        super().__init__(desktop, "android-wait", "Android  ·  USB and Wi-Fi")
        panel = styled(column(14), "welcome")
        self.win.add(panel)
        top = row(13)
        top.pack_start(fixed("📱", "identity"), False, False, 0)
        top.pack_start(fixed("Android over USB and Wi-Fi", "title"), False, False, 0)
        panel.pack_start(top, False, False, 0)
        self.message = label("Waiting for an authorized phone", "wait")
        panel.pack_start(self.message, False, False, 0)
        for text in [
            "For a new phone, connect a data cable and enable USB debugging.",
            "Approve this computer, or enable Wireless debugging on an enrolled phone.",
        ]:
            line = fixed(text)
            line.set_line_wrap(True)
            line.set_max_width_chars(65)
            panel.pack_start(line, False, False, 0)
        import base64
        import hashlib
        from pathlib import Path

        try:
            key = (Path.home() / ".android/adbkey.pub").read_text().split()[0]
            printkey = (
                hashlib.md5(base64.b64decode(key), usedforsecurity=False).digest().hex(":").upper()
            )
            panel.pack_start(fixed("This computer’s ADB fingerprint", "minor"), False, False, 0)
            panel.pack_start(fixed(printkey, "badge"), False, False, 0)
        except (ValueError, OSError, IndexError):
            pass


class Console(Window):
    def __init__(self, app, phone, mirror, icon):
        super().__init__(app.desktop, "android-ssh-" + phone.tid, icon + "  SSH  ·  " + phone.model)
        self.app = app
        self.session = app.table[phone.serial]["session"]
        self.sized = None
        self.layout_key = None
        self.balance_at = None
        self.phone = phone
        self.mirror = mirror
        self.icon = icon
        self.child = None
        self.pending = False
        self.next_ssh = 0
        self.attempt = 0
        self.hold = False
        self.started = 0
        self.active = False
        self.last = None
        self.ready = False
        self.dismissed = False
        panel = styled(column(), "panel")
        self.win.add(panel)
        top = styled(row(12), "head")
        panel.pack_start(top, False, False, 0)
        self.symbol = fixed(icon, "identity")
        top.pack_start(self.symbol, False, False, 0)
        self.info = column(1)
        self.name = label(phone.model, "title")
        self.detail = label(f"{mirror.profile.version}   ·   {phone.link_label}   ·   {self.session}")
        self.detail.set_tooltip_text(f"Persistent session   android-tmux {self.session}")
        self.info.pack_start(self.name, False, False, 0)
        self.info.pack_start(self.detail, False, False, 0)
        top.pack_start(self.info, True, True, 0)
        self.pane_buttons = row(5)
        for role, caption in [("shell", "Shell"), ("stats", "System"), ("logs", "Logcat")]:
            b = button(
                caption,
                lambda r=role: self.zoom(r),
                "Expand this tmux pane. Select it again to restore the split.",
            )
            self.pane_buttons.pack_start(b, False, False, 0)
        top.pack_start(self.pane_buttons, False, False, 0)
        self.ssh_state = fixed("Attaching", "wait")
        top.pack_start(self.ssh_state, False, False, 0)
        self.connect_btn = button("Attach", self.again, "Reattach the persistent tmux session")
        top.pack_start(self.connect_btn, False, False, 0)
        self.action = button(
            "Show here", self.toggle, "Show this phone on this desktop, or pause a live mirror"
        )
        top.pack_start(self.action, False, False, 0)
        self.term = Vte.Terminal()
        self.term.set_scrollback_lines(8000)
        self.term.set_font(Pango.FontDescription("DejaVu Sans Mono 12"))
        self.term.set_color_foreground(color("#e4ecf4"))
        self.term.set_color_background(color("#10151e"))
        self.term.set_color_cursor(color("#82dbc0"))
        self.term.set_color_highlight(color("#345574"))
        self.term.set_scroll_on_keystroke(True)
        self.term.set_scroll_on_output(False)
        self.term.set_audible_bell(False)
        self.term.set_allow_hyperlink(False)
        self.term.set_size(28, 5)
        self.term.connect("child-exited", self.exited)
        self.term.connect("key-press-event", self.keypress)
        mid = row(3)
        self.term.set_margin_top(13)
        self.term.set_margin_bottom(12)
        self.term.set_margin_start(16)
        self.term.set_margin_end(5)
        mid.pack_start(self.term, True, True, 0)
        mid.pack_end(
            Gtk.Scrollbar.new(Gtk.Orientation.VERTICAL, self.term.get_vadjustment()), False, False, 0
        )
        panel.pack_start(mid, True, True, 0)
        foot = styled(row(14), "foot")
        panel.pack_start(foot, False, False, 0)
        self.status = fixed("Connecting", "live")
        foot.pack_start(self.status, False, False, 0)
        self.hint = label("")
        foot.pack_start(self.hint, True, True, 0)
        self.input_btn = button(
            "Input", self.input_mode, "Switch between Android touch and a virtual keyboard and mouse"
        )
        foot.pack_start(self.input_btn, False, False, 0)
        self.retry_btn = button(
            "Restart screen", self.restart, "Restart only this screen. SSH stays connected."
        )
        foot.pack_start(self.retry_btn, False, False, 0)
        self.win.set_focus(self.term)
        self.term.connect("realize", lambda *a: self.term.grab_focus())
        self.wide = None

    def change_link(self, phone, mirror):
        # Keep the VTE child and tmux client across a USB/Wi-Fi handoff.
        old = self.mirror
        mirror.pause, mirror.hid = old.pause, old.hid
        old.close()
        self.mirror = mirror
        self.phone = phone
        self.last = None

    def keypress(self, term, event):
        mask = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        if (event.state & mask) == mask:
            key = Gdk.keyval_to_lower(event.keyval)
            if key == Gdk.KEY_c:
                term.copy_clipboard_format(Vte.Format.TEXT)
                return True
            if key == Gdk.KEY_v:
                term.paste_clipboard()
                return True
            if key in (Gdk.KEY_minus, Gdk.KEY_equal, Gdk.KEY_plus, Gdk.KEY_0):
                scale = term.get_font_scale()
                term.set_font_scale(
                    1
                    if key == Gdk.KEY_0
                    else max(0.65, min(2, scale + (-0.1 if key == Gdk.KEY_minus else 0.1)))
                )
                return True
        return False

    def zoom(self, role):
        zoom(self.session, role)
        self.term.grab_focus()

    def toggle(self):
        if not self.active:
            self.app.take()
            self.mirror.pause = False
        else:
            self.mirror.pause = not self.mirror.pause
            if not self.mirror.pause:
                self.mirror.restart()
        self.app.update()

    def restart(self):
        self.app.take()
        self.mirror.restart()
        self.app.update()

    def input_mode(self):
        self.mirror.hid = not self.mirror.hid
        self.restart()

    def again(self):
        self.hold = False
        self.attempt = 0
        self.next_ssh = 0
        self.term.grab_focus()
        self.app.update()

    def launch(self):
        self.pending = True
        self.ready = False
        self.started = time.monotonic()
        flags = GLib.SpawnFlags(Vte.SPAWN_NO_SYSTEMD_SCOPE)
        self.sized = None
        self.term.spawn_async(
            Vte.PtyFlags.DEFAULT,
            "/",
            attach_args(self.session),
            ["TERM=xterm-256color", "COLORTERM=truecolor"],
            flags,
            None,
            None,
            15000,
            None,
            self.spawned,
            None,
        )

    def spawned(self, term, pid, err, *_):
        self.pending = False
        if err or pid <= 0:
            self.next_ssh = time.monotonic() + 8
            return
        if self.closed:
            try:
                os.kill(pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
        else:
            self.child = pid

    def exited(self, term, status):
        self.child = None
        self.pending = False
        self.ready = False
        if self.closed:
            return
        rc = os.waitstatus_to_exitcode(status)
        if rc == 0:
            self.hold = True
        else:
            if time.monotonic() - self.started > 30:
                self.attempt = 0
            self.attempt = min(5, self.attempt + 1)
            self.next_ssh = time.monotonic() + min(45, 2**self.attempt)
        self.last = None

    def refresh(self, active, box):
        self.active = active
        m = self.mirror
        now = time.monotonic()
        if not (self.child or self.pending or self.hold) and now >= self.next_ssh:
            self.launch()
        if self.child and self.sized != active and now - self.started > 0.4:
            if size_client(self.child, active):
                self.ready = True
                self.sized = active
        layout_key = (self.child, active, box, self.sized)
        if self.layout_key != layout_key:
            self.layout_key = layout_key
            self.balance_at = now + 0.95
        if (self.ready and active and self.balance_at is not None and now >= self.balance_at):
            self.balance_at = None
            balance(self.session)
        text = (
            "tmux attached"
            if self.ready
            else "Detached"
            if self.hold
            else "Retrying"
            if now < self.next_ssh
            else "Attaching"
        )
        wide = box[2] >= 790
        key = active, m.status, m.pause, m.hid, text, wide, self.hold, box[2]
        if key == self.last:
            return
        self.last = key
        self.detail.set_text(
            f"{m.profile.version}   ·   {self.phone.link_label}"
            + (f"   ·   {self.session}" if box[2] >= 585 else "")
        )
        self.pane_buttons.set_visible(wide and self.ready)
        self.ssh_state.set_text("●  " + text if wide else "●  tmux")
        self.ssh_state.set_tooltip_text(text)
        ctx = self.ssh_state.get_style_context()
        ctx.remove_class("wait" if self.ready else "live")
        ctx.add_class("live" if self.ready else "wait")
        self.connect_btn.set_visible(self.hold)
        self.ssh_state.set_visible(not self.hold)
        self.action.set_label(
            "Show here" if not active else "Resume" if m.pause else "Pause screen" if wide else "Pause"
        )
        self.status.set_text("Screen  ·  " + m.status if wide else m.status)
        self.status.get_style_context().remove_class("wait" if m.status == "Live" else "live")
        self.status.get_style_context().add_class("live" if m.status == "Live" else "wait")
        hint = (
            ("Left Alt releases the mouse" if m.hid else "Click and drag to touch")
            if active
            else "Select Show here to move the mirrors to this desktop"
        )
        if box[2] > 950:
            hint += "     ·     Ctrl+B then Z zooms a pane     ·     Ctrl+Shift+C / V copy and paste"
        elif box[2] > 585:
            hint += "    ·    Ctrl+B then Z to zoom"
        self.hint.set_text(hint)
        self.hint.set_tooltip_text(hint)
        self.input_btn.set_visible(active and m.profile.has_hid and not m.pause)
        self.input_btn.set_label("Use touch" if m.hid else "Use HID")
        self.retry_btn.set_visible(wide and active and not m.pause)
        if self.wide != wide:
            self.term.set_font_scale(1 if wide else 0.88)
            self.wide = wide

    def close(self):
        self.closed = True
        if self.child:
            try:
                os.kill(self.child, signal.SIGHUP)
            except ProcessLookupError:
                pass
        self.mirror.close()
        super().close()
