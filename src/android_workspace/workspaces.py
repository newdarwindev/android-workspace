"""XFCE desktop discovery, labeling and X11 placement for Android Workspace."""

import fcntl
import os
import subprocess
import time
import unicodedata
from pathlib import Path

from Xlib import X, Xatom, display, protocol

ICON = "📱"
DISCONNECTED = "📴"
SPARE = "➕ Spare"

# Motif window hints. XFWM needs an explicit decoration mask to omit just
# the application menu icon while retaining the frame and caption buttons.
MWM_HINTS_DECORATIONS = 2
MWM_DECOR_ALL = 1
MWM_DECOR_MENU = 16
PHONE_DECORATIONS = 2 | 4 | 8 | 32 | 64  # border, resize, title, minimize, maximize


def runtime():
    parent = Path(os.environ.get("XDG_RUNTIME_DIR") or (Path("/run/user") / str(os.getuid())))
    permissions = parent.lstat()
    if (not parent.is_absolute() or parent.is_symlink() or not parent.is_dir()
            or permissions.st_uid != os.getuid() or permissions.st_mode & 0o077):
        raise RuntimeError("Insecure desktop runtime directory")
    base = parent / "android-workspace"
    base.mkdir(exist_ok=True, mode=0o700)
    st = base.lstat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077 or base.is_symlink():
        raise RuntimeError("Insecure Android runtime directory")
    return base


def label(icons):
    return ICON + " " + (icons or DISCONNECTED)


def slot(names):
    for i, name in enumerate(names):
        if not name.startswith(ICON + " "):
            continue
        suffix = name[len(ICON) + 1:]
        if suffix and any(unicodedata.category(ch) == "So" for ch in suffix) and all(
                ch in (" ", "\u200d") or unicodedata.category(ch) in {"So", "Sk", "Mn", "Me"}
                for ch in suffix):
            return i
    return None


def available_spare(names, occupied):
    return next((i for i, name in enumerate(names) if name == SPARE and i not in occupied), None)


def xf(prop, *args):
    return subprocess.check_output(
        ["/usr/bin/xfconf-query", "-c", "xfwm4", "-p", "/general/workspace_" + prop, *args],
        timeout=5,
        text=True,
    )


def set_names(names):
    args = [s for name in names for s in ["-t", "string", "-s", name]]
    xf("names", "-a", *args)


def layout_lock():
    return (runtime().parent / "monitoring-workspace.lock").open("a")


class Desktop:
    def __init__(self):
        self.x = display.Display()
        self.root = self.x.screen().root
        self.atoms = {}

    def atom(self, key):
        if key not in self.atoms:
            self.atoms[key] = self.x.intern_atom(key)
        return self.atoms[key]

    def prop(self, key, win=None):
        value = (win or self.root).get_full_property(self.atom(key), X.AnyPropertyType)
        return value.value if value is not None else []

    def current(self):
        return int(self.prop("_NET_CURRENT_DESKTOP")[0])

    def names(self):
        count = int(self.prop("_NET_NUMBER_OF_DESKTOPS")[0])
        names = bytes(self.prop("_NET_DESKTOP_NAMES")).decode("utf-8").rstrip("\0").split("\0")
        if len(names) < count or not all(names[:count]):
            raise RuntimeError("Waiting for the XFCE workspace names")
        return names[:count]

    def workarea(self, index):
        wa = self.prop("_NET_WORKAREA")
        return tuple(wa[index * 4 : index * 4 + 4] if len(wa) >= 4 * index + 4 else wa[:4])

    def occupied(self):
        # Include minimized windows. Sticky applications belong to all desktops.
        from Xlib.error import BadWindow
        occupied = set()
        for xid in self.clients():
            try:
                value = self.prop("_NET_WM_DESKTOP", self.win(xid))
                if len(value) and value[0] != 0xFFFFFFFF:
                    occupied.add(int(value[0]))
            except BadWindow:
                continue
        return occupied

    def ensure(self, name):
        target = label(name)
        names = self.names()
        i = slot(names)
        if i is not None and names[i] == target:
            return i
        with layout_lock() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            names = self.names()
            old_count = len(names)
            saved = xf("names").splitlines()[2:]
            if int(xf("count")) != old_count or saved[:old_count] != names:
                raise RuntimeError("XFCE workspace configuration is still loading")
            i = slot(names)
            if i is None:
                i = available_spare(names, self.occupied())
                if i is None:
                    if old_count >= 100:
                        raise RuntimeError("XFCE workspace limit reached")
                    i = old_count
                    names.append(target)
            names[i] = target
            set_names(names + saved[len(names) :])
            if len(names) > old_count:
                xf("count", "-s", str(len(names)))
            for _ in range(25):
                if self.names() == names:
                    return i
                time.sleep(0.05)
            raise RuntimeError("Waiting for the XFCE workspace label")

    def win(self, xid):
        return self.x.create_resource_object("window", xid)

    def event(self, win, key, data):
        ev = protocol.event.ClientMessage(window=win, client_type=self.atom(key), data=(32, data))
        self.root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        self.x.flush()

    def place(self, xid, desktop, pre=False):
        w = self.win(xid)
        if pre:
            for k, v in [("_NET_WM_DESKTOP", desktop), ("_NET_WM_USER_TIME", 0)]:
                w.change_property(self.atom(k), Xatom.CARDINAL, 32, [v])
            self.x.flush()
        else:
            self.event(w, "_NET_WM_DESKTOP", [desktop, 2, 0, 0, 0])

    def hide_app_icon(self, xid):
        """Leave the phone emoji as the only icon in this XFWM title bar."""
        win = self.win(xid)
        key = "_MOTIF_WM_HINTS"
        hints = list(self.prop(key, win)) or [0] * 5
        if len(hints) < 5:
            return
        # Keep any client-specified restrictions. With ALL, other bits
        # describe exclusions, so expand the mask before removing MENU.
        decor = hints[2] if hints[0] & MWM_HINTS_DECORATIONS else MWM_DECOR_ALL
        hints[0] |= MWM_HINTS_DECORATIONS
        hints[2] = PHONE_DECORATIONS & ~decor if decor & MWM_DECOR_ALL else decor & ~MWM_DECOR_MENU
        atom = self.atom(key)
        win.change_property(atom, atom, 32, hints)
        self.x.flush()

    def go(self, index):
        self.event(self.root, "_NET_CURRENT_DESKTOP", [index, X.CurrentTime, 0, 0, 0])

    def clients(self):
        return list(self.prop("_NET_CLIENT_LIST"))

    def lookup(self, pid):
        from Xlib import error

        for wid in reversed(self.clients()):
            try:
                w = self.win(wid)
                p = self.prop("_NET_WM_PID", w)
                if len(p) and p[0] == pid and (w.get_wm_class() or ("", ""))[-1].lower() == "scrcpy":
                    return wid
            except error.XError:
                pass
        return None

    def desktop_of(self, wid):
        prop = self.prop("_NET_WM_DESKTOP", self.win(wid))
        return prop[0] if len(prop) else None

    def video_geometry(self, wid):
        """Return the outer frame and the orientation of the actual SDL client."""
        w = self.win(wid)
        state = self.prop("_NET_WM_STATE", w)
        if any(self.atom("_NET_WM_STATE_" + key) in state for key in
               ("FULLSCREEN","MAXIMIZED_VERT","MAXIMIZED_HORZ","HIDDEN")):
            return None
        ext = self.prop("_NET_FRAME_EXTENTS", w)
        l,r,t,b = ext if len(ext) == 4 else (5,5,31,5)
        pos = self.root.translate_coords(w,0,0)
        g = w.get_geometry()
        return (pos.x-l,pos.y-t,g.width+l+r,g.height+t+b), g.width, g.height

    def align(self, wid, box):
        win = self.win(wid)
        left, top, ow, oh = box
        ext = self.prop("_NET_FRAME_EXTENTS", win)
        l, r, t, b = ext if len(ext) == 4 else (5, 5, 31, 5)
        # A short landscape video can legitimately be under 100 px high.
        # Clamping it here causes the mirror to request a correction forever.
        width = max(1, ow - l - r)
        height = max(1, oh - t - b)
        # StaticGravity refers to the client origin regardless of its frame.
        flags = 10 | (15 << 8) | (2 << 12)
        self.event(win, "_NET_MOVERESIZE_WINDOW", [flags, left + l, top + t, width, height])
