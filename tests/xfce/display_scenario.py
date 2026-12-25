"""Isolated XFWM integration test. All device endpoints are local stand-ins."""

import os
import subprocess
import time
from pathlib import Path

assert os.environ.get("AW_TEST_ROOT") and os.environ["HOME"] == os.environ["AW_TEST_ROOT"] + "/home"
assert os.environ["DISPLAY"] not in (":0", ":0.0", ":10", ":10.0")
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

import console
import dashboard
import registry
registry.ICONS = ['🌻', '🪐', '🎈', '🐬']
import screen
import workspaces
from dashboard import App
from phones import Phone
from screen import Profile
from test_xfce_harness import capture

tmp = Path(os.environ["AW_TEST_ROOT"])
assert Path.home().parent == tmp


def local_runtime():
    path = tmp / "runtime" / "test-android"
    path.mkdir(exist_ok=True, mode=0o700)
    return path


for m in (workspaces, registry, screen, console):
    m.runtime = local_runtime
console.attach_args = lambda session: [
    "/usr/bin/python3", "-Bu", str(Path(__file__).with_name("demo_terminal.py")), session
]
console.size_client = lambda pid, active: True
console.balance = lambda name: None
console.zoom = lambda *args, **kwargs: None
dashboard.pane_states = lambda: {}
fixture = []
dashboard.phones = lambda: list(fixture)
dashboard.profile = lambda p: Profile("Android test", 0.45, True, True)
original = subprocess.Popen


def sub(args, *a, **kw):
    if args[0] == "/usr/bin/scrcpy":
        args = ["/usr/bin/python3", "-B", str(Path(__file__).with_name("fake_window.py"))] + args[1:]
    assert args[0] not in ["/usr/bin/adb", "/usr/bin/ssh"]
    return original(args, *a, **kw)


subprocess.Popen = sub
console.css()
app = App()
d = app.desktop
assert d.names() == ["💻 Term", "📈 Stats", "➕ Spare", "🎮 Other"]


def pump(seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        assert app.update()
        time.sleep(0.04)


def check(phones, label, stage):
    fixture[:] = phones
    app.next_scan = 0
    app.last_check = 0
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and (
        not app.seen
        or app.found != phones
        or any((stage > 1 and not c.mirror.window) or not c.child for c in app.panels.values())
    ):
        pump(0.10)
    pump(0.68)
    names = d.names()
    assert names == ["💻 Term", "📈 Stats", "📱 " + label, "🎮 Other"], names
    assert len(app.panels) == len([p for p in phones if p.state == "device"])
    assert d.current() == (0 if stage in (0, 1) else 2)
    ids = []
    for c in app.panels.values():
        if stage==1:
            assert c.child and not c.mirror.window and c.mirror.process is None
            assert d.desktop_of(c.xid)==2
            continue
        assert c.child and c.mirror.window
        assert c.mirror.process.poll() is None
        for win in (c.xid, c.mirror.window):
            assert d.desktop_of(win) == 2, (win, d.desktop_of(win), stage)
            assert win not in ids
            ids.append(win)
    if app.panels and stage > 1:
        rects = []
        for wid in ids:
            w = d.win(wid)
            pos = d.root.translate_coords(w, 0, 0)
            g = w.get_geometry()
            l, r, t, b = d.prop("_NET_FRAME_EXTENTS", w)
            rect = (pos.x - l, pos.y - t, pos.x + g.width + r, pos.y + g.height + b)
            for other in rects:
                assert (
                    other[2] <= rect[0]
                    or other[0] >= rect[2]
                    or other[3] <= rect[1]
                    or other[1] >= rect[3]
                ), (stage, rect, other)
            rects.append(rect)
    if not app.panels:
        assert app.wait and d.desktop_of(app.wait.xid) == 2, (
            app.wait,
            d.desktop_of(app.wait.xid),
            stage,
        )
    print("TEST", stage, names[2], len(app.panels), "pair(s), placement OK", flush=True)
    if stage == 1:
        d.go(2)
        pump(1.1)
        assert all(cc.mirror.window for cc in app.panels.values())
    names = {
        2: "two-phones",
        3: "three-phones-unauthorized",
        4: "one-phone",
        5: "unauthorized-waiting",
        6: "reordered-reconnect",
        7: "all-disconnected",
        8: "wifi-handoff",
        9: "identity-order-restored",
    }
    if stage in names:
        capture(names[stage])


a = Phone("demo-pixel-3a", "device", "101", "9-1", "Pixel 3a")
b = Phone("demo-galaxy-s21", "device", "102", "9-2", "Galaxy S21")
c = Phone("demo-moto-g-5g", "device", "103", "9-3", "Moto g 5G")
u = Phone("demo-unknown", "unauthorized", "104", "9-4", "Android")
try:
    check([], "📴", 0)
    d.go(2)
    pump(.35)
    capture("idle-waiting")
    d.go(0)
    pump(.25)
    check([a], "🌻", 1)
    d.go(2)
    pump(1.0)
    capture("one-phone")
    first = (app.panels[a].child, app.panels[a].mirror.window)
    check([b, a], "🌻 🪐", 2)
    assert first == (app.panels[a].child, app.panels[a].mirror.window)
    # Exercise the real pause control and make its state visible in the gallery.
    panel = app.panels[a]
    panel.toggle()
    pump(.25)
    assert panel.mirror.pause
    capture("paused-mirror")
    panel.toggle()
    pump(.25)
    assert not panel.mirror.pause
    # Model tmux's selected-pane report without starting or attaching to a host session.
    import dashboard as dashboard_module
    dashboard_module.pane_states = lambda: {panel.session: ("stats", frozenset({"stats"}))}
    panel.select_pane("stats")
    panel.show_selection("stats", frozenset({"stats"}))
    assert panel.selectors["stats"][0].get_style_context().has_class("selected")
    panel.term.feed_child(b"pane stats\n")
    pump(.25)
    capture("system-pane-selected")
    dashboard_module.pane_states = lambda: {}
    second = (app.panels[b].child, app.panels[b].mirror.window)
    check([b, a, c, u], "🌻 🪐 🎈", 3)
    from arrange import cells
    # Emulate the SDL client swapping dimensions and losing pixels at
    # each step. Neither the next target nor the terminal depends on it.
    baseline=app.panels[a].mirror
    after=d.video_geometry(baseline.window)[0]
    for i in range(6):
        landscape=i%2==0
        d.align(baseline.window,(21,31,225,135) if landscape else (21,31,107,235))
        pump(.7)
        actual=d.video_geometry(baseline.window)[0]
        desired=cells(d.workarea(2),[1/.45 if landscape else .45,.45,.45])[0][0]
        assert all(abs(x-y)<=2 for x,y in zip(actual,desired)),(i,actual,desired)
        if not landscape:
            assert actual==after,(actual,after)
    print("PASS  six rotations without shrinkage")
    previous_processes=[cc.mirror.process for cc in app.panels.values()]
    previous_terms=[cc.child for cc in app.panels.values()]
    d.go(0)
    pump(1.0)
    assert all(q.poll() is not None for q in previous_processes)
    assert all(cc.mirror.process is None for cc in app.panels.values())
    assert previous_terms==[cc.child for cc in app.panels.values()]
    assert not app.active and not app.owner.file.read_text().strip()
    d.go(2)
    pump(1.1)
    assert all(cc.mirror.window for cc in app.panels.values())
    assert previous_terms==[cc.child for cc in app.panels.values()]
    print("PASS  video stops when hidden, resumes on return, terminal clients preserved")
    # Simulate a separate XFCE session taking ownership, then returning it.
    from arrange import cells
    before = {p:(cc.xid, cc.child) for p,cc in app.panels.items()}
    owner = app.owner.claim
    app.owner.claim = lambda requested=False: False
    app.repair = 0
    pump(1.1)
    assert not app.active
    expected = cells(d.workarea(2),[.45]*3,mirrors=False)
    for cc,(_,box) in zip(app.panels.values(),expected,strict=True):
        assert cc.mirror.process is None and cc.mirror.window is None
        assert (cc.xid, cc.child)==before[cc.phone]
        assert d.desktop_of(cc.xid)==2
        xwin=d.win(cc.xid)
        pos=d.root.translate_coords(xwin,0,0)
        geo=xwin.get_geometry()
        l,r,t,bottom=d.prop("_NET_FRAME_EXTENTS",xwin)
        actual=(pos.x-l,pos.y-t,geo.width+l+r,geo.height+t+bottom)
        assert all(abs(u-v)<=2 for u,v in zip(actual,box)),(actual,box)
    print("PASS  terminal-only layout fills mirror vacancies without reopening tmux")
    app.owner.claim=owner
    app.repair=0
    pump(1.12)
    assert app.active
    assert before=={p:(cc.xid,cc.child) for p,cc in app.panels.items()}
    assert all(cc.mirror.window for cc in app.panels.values())
    second=(app.panels[b].child, app.panels[b].mirror.window)
    wi = Phone("demo-pixel-3a", "device", "301", "192.0.2.7:45222", "Pixel 3a", "192.0.2.7:45222")
    original_window = app.panels[a].xid
    dashboard.enrolled = lambda: {"demo-pixel-3a"}
    fixture[:] = [b,c]
    app.next_scan=0
    pump(.55)
    assert app.panels[a].mirror.waiting
    assert app.panels[a].child == first[0]
    assert app.panels[a].xid == original_window
    check([b, wi, c], "🌻 🪐 🎈", 8)
    assert app.panels[wi].xid == original_window
    assert app.panels[wi].child == first[0]
    assert app.panels[wi].mirror.phone.selector == wi.wireless_target
    assert app.panels[b].child == second[0]
    check([a, c, b], "🌻 🪐 🎈", 9)
    assert app.panels[a].child == first[0] and app.panels[a].xid == original_window
    assert app.panels[a].mirror.phone.selector == "demo-pixel-3a"
    dashboard.enrolled = lambda: set()
    check([b], "🪐", 4)
    assert second == (app.panels[b].child, app.panels[b].mirror.window)
    check([u], "📴", 5)
    anew = Phone("demo-pixel-3a", "device", "241", "8-5", "Pixel 3a")
    check([b, anew], "🌻 🪐", 6)
    check([], "📴", 7)
    assert len(app.table) == 3
    print(
        "PASS  Live add, removal, USB port change, reverse reconnect order, isolation and unauthorized handling"
    )
finally:
    for cc in app.panels.values():
        cc.close()
    if app.wait:
        app.wait.close()
    app.pool.shutdown(wait=True)
