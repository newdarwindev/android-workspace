"""A VTE SSH terminal for each phone mirror. No host-shell fallback."""

import os
import signal
import subprocess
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
.android .head { background-color:#1b2330; color:#adbdce; border-bottom:1px solid #344150; padding:0 5px; }
.android .head separator { background:#405067; min-width:1px; margin:4px 2px; }
.android .title { font-size:16px; font-weight:700; color:#f1f6fc; }
.android .identity { font-size:26px; }
.android .minor { color:#adbdce; font-size:13px; }
.android .wait { color:#f4c27b; font-size:13px; }
.android .badge { color:#9dc4f7; font-family:monospace; font-size:13px; }
.android button { border:0; border-radius:3px; padding:0 4px; min-height:22px; min-width:0;
                  color:#cedbec; background:none; box-shadow:none; text-shadow:none; }
.android button:hover { background-color:#354760; }
.android button:active { background-color:#152031; }
.android button.selected { color:#eef6ff; background-color:#354e70;
                           box-shadow:inset 0 -2px #83bdff; }
.android button:checked { color:#0b2924; background-color:#68dcac; box-shadow:none; }
.android button.selected:checked { box-shadow:inset 0 -3px #3079bd; }
.android button:checked:hover { background-color:#91ecc6; }
.android .head .live { color:#68dcac; }
.android .head .wait { color:#f4c27b; }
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


def glyph(name):
    icon = Gtk.Image.new_from_icon_name(name + "-symbolic", Gtk.IconSize.MENU)
    icon.set_pixel_size(16)
    return icon


def describe(widget, hint):
    widget.set_tooltip_text(hint)
    widget.get_accessible().set_name(hint.splitlines()[0])


def button(name, action, hint, *, toggle=False):
    b = Gtk.ToggleButton() if toggle else Gtk.Button()
    b.set_image(glyph(name))
    b.set_always_show_image(True)
    describe(b, hint)
    b.action_id = b.connect("clicked", lambda *a: action())
    b.set_can_focus(False)
    return b


def indicator(widget, live, hint):
    ctx = widget.get_style_context()
    ctx.remove_class("wait" if live else "live")
    ctx.add_class("live" if live else "wait")
    describe(widget, hint)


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
            self.desktop.hide_app_icon(self.xid)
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
        self.selection = None
        panel = styled(column(), "panel")
        self.win.add(panel)
        panel.pack_start(self.header(), False, False, 0)
        self.term = Vte.Terminal()
        self.term.set_scrollback_lines(8000)
        self.font_size = None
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
        mid = row(1)
        self.term.set_margin_top(3)
        self.term.set_margin_bottom(3)
        self.term.set_margin_start(7)
        self.term.set_margin_end(3)
        mid.pack_start(self.term, True, True, 0)
        mid.pack_end(
            Gtk.Scrollbar.new(Gtk.Orientation.VERTICAL, self.term.get_vadjustment()), False, False, 0
        )
        panel.pack_start(mid, True, True, 0)
        self.win.set_focus(self.term)
        self.term.connect("realize", lambda *a: self.term.grab_focus())

    def header(self):
        # XFWM already shows the model. Keep identification, status and
        # controls on one icon row, with full names available on hover.
        top = styled(row(5), "head")
        self.link = glyph("drive-harddisk-usb")
        self.status = glyph("video-display")
        for widget in (self.link, self.status, Gtk.Separator.new(Gtk.Orientation.VERTICAL)):
            top.pack_start(widget, False, False, 0)

        panes = row(1)
        self.selectors = {}
        for role, icon, title in [
            ("shell", "utilities-terminal", "Shell"),
            ("stats", "utilities-system-monitor", "System"),
            ("logs", "view-list", "Logcat"),
        ]:
            b = button(icon, lambda r=role: self.select_pane(r), title, toggle=True)
            self.selectors[role] = (b, title)
            panes.pack_start(b, False, False, 0)
        top.pack_start(panes, False, False, 0)

        controls = row(1)
        self.input_btn = button("input-keyboard", self.input_mode, "Switch keyboard mode")
        self.retry_btn = button("view-refresh", self.restart, "Restart screen · Keep SSH connected")
        self.action = button("media-playback-start", self.toggle, "Show here")
        for widget in (self.input_btn, self.retry_btn, self.action):
            controls.pack_start(widget, False, False, 0)
        top.pack_end(controls, False, False, 0)
        return top

    def select_pane(self, role):
        if self.ready:
            _, modifiers = Gtk.get_current_event_state()
            try:
                zoom(self.session, role, shift=bool(modifiers & Gdk.ModifierType.SHIFT_MASK))
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                self.app.warn(f"Changing panes for {self.session} failed ({exc})")
        elif self.hold and role == "shell":
            self.again()
        # Read the result immediately, including a failed or ignored command.
        self.layout_key = None
        self.selection = None
        self.app.sync_panes()
        self.term.grab_focus()

    def show_selection(self, role, picked):
        if not self.ready:
            role, picked = None, frozenset()
        if self.selection == (role, picked):
            return
        if self.selection and len(self.selection[1]) == 1 and len(picked) != 1:
            # Apply a deferred resize after unzooming from the keyboard.
            self.layout_key = None
        self.selection = role, picked
        for name, (selector, title) in self.selectors.items():
            selected = name == role
            ctx = selector.get_style_context()
            if selected:
                ctx.add_class("selected")
            else:
                ctx.remove_class("selected")
            # set_active also emits clicked. Never send a second zoom command.
            with selector.handler_block(selector.action_id):
                selector.set_active(name in picked)
            if self.ready:
                action = "Restore split" if picked == {name} else "Expand pane"
                toggle = "remove" if name in picked else "add"
                describe(selector, f"{title} · {action}\nShift-click to {toggle} this pane")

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
            # Shift produces '_' and ')' on common layouts.
            smaller = (Gdk.KEY_minus, Gdk.KEY_underscore)
            reset = (Gdk.KEY_0, Gdk.KEY_parenright)
            if key in (*smaller, *reset, Gdk.KEY_equal, Gdk.KEY_plus):
                scale = term.get_font_scale()
                term.set_font_scale(
                    1
                    if key in reset
                    else max(0.65, min(2, scale + (-0.1 if key in smaller else 0.1)))
                )
                return True
        return False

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
        # Set the base size separately from the user's Ctrl+Shift zoom. A
        # rotation or desktop handoff should never overwrite manual zoom.
        size = 10 if box[2] >= 790 else 9
        if box[2] < 530 or box[3] < 450:
            size = 8.5
        if size != self.font_size:
            self.term.set_font(Pango.FontDescription(f"DejaVu Sans Mono {size}"))
            self.font_size = size
        layout_key = (
            self.child, active, self.sized, self.term.get_column_count(), self.term.get_row_count()
        )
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
        key = active, m.status, m.pause, m.hid, text
        if key == self.last:
            return
        self.last = key
        link = "network-wireless" if self.phone.wireless_target else "drive-harddisk-usb"
        self.link.set_from_icon_name(link + "-symbolic", Gtk.IconSize.MENU)
        link_info = f"{self.phone.link_label} · {m.profile.version}\n{self.phone.model}"
        indicator(self.link, self.ready, f"{link_info}\nSSH · {text}\nandroid-tmux {self.session}")
        live = m.status == "Live"
        hint = "\nClick and drag to touch" if live else ""
        indicator(self.status, live, "Screen · " + m.status + hint)

        for name, (selector, _) in self.selectors.items():
            selector.set_visible(name == "shell" or self.ready)
        if not self.ready:
            self.show_selection(None, frozenset())
            hint = "Attach · Reopen the saved tmux session" if self.hold else text
            describe(self.selectors["shell"][0], hint)

        playing = active and not m.pause
        action = "media-playback-pause" if playing else "media-playback-start"
        self.action.get_image().set_from_icon_name(action + "-symbolic", Gtk.IconSize.MENU)
        describe(self.action, "Show here" if not active else "Resume screen" if m.pause else "Pause screen")
        self.input_btn.set_visible(playing and m.profile.has_hid)
        describe(self.input_btn, "Use Android keyboard input" if m.hid else "Use a virtual HID keyboard")
        keyboard = self.input_btn.get_style_context()
        if m.hid:
            keyboard.add_class("live")
        else:
            keyboard.remove_class("live")
        self.retry_btn.set_visible(playing)

    def close(self):
        self.closed = True
        if self.child:
            try:
                os.kill(self.child, signal.SIGHUP)
            except ProcessLookupError:
                pass
        self.mirror.close()
        super().close()
