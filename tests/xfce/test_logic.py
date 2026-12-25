"""No real phones, daemons or XFCE configuration are touched by these tests."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import registry
from arrange import cells, fitted
from phones import DeviceError, Phone, choose, parse_list
from workspaces import label, slot

LIST = """List of devices attached
test1     device usb:3-6 product:a model:Test_Phone device:a transport_id:1
test2     device usb:1-2.3 product:b model:Second_Phone device:b transport_id:5
10.0.0.4:5555 device product:s model:Wireless transport_id:9
adb-wlan._adb-tls-connect._tcp device product:s model:Wireless transport_id:10
emulator-5554 device product:s model:Emulator transport_id:6
badserial device usb:4-1 product:some transport_id:23x
bad-7 device usb:2-2/3 transport_id:2
locked unauthorized usb:2-3 transport_id:3
offline offline usb:2-4 transport_id:7
"""


class Logic(unittest.TestCase):
    def setUp(self):
        self.phones = parse_list(LIST)
        self.a, self.b, self.locked, self.offline = self.phones

    def test_only_wired(self):
        self.assertEqual([p.serial for p in self.phones], ["test1", "test2", "locked", "offline"])
        self.assertEqual([p.tid for p in self.phones], ["1", "5", "3", "7"])
        self.assertEqual(self.a.model, "Test Phone")

    def test_choice(self):
        with self.assertRaises(DeviceError):
            choose(self.phones)
        self.assertEqual(choose([self.a, self.locked]), self.a)
        self.assertEqual(choose(self.phones, tid="5"), self.b)
        self.assertEqual(choose(self.phones, serial="test1"), self.a)
        with self.assertRaises(DeviceError):
            choose(self.phones, tid="3")
        with self.assertRaises(DeviceError):
            choose([])

    def test_associations(self):
        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(registry, "runtime", return_value=Path(td)),
        ):
            path = Path(td) / "devices.json"
            table = registry.associations(self.phones, path)
            self.assertEqual(table, json.loads(path.read_text()))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(table), 2)
            self.assertEqual(label(registry.icons(table, self.phones)), "📱 🦊 🐼")
            original = path.stat().st_mtime_ns
            back = Phone("test1", "device", "44", "4-1", "Test Phone")
            again = registry.associations([self.b, back], path)
            self.assertEqual(again, table)
            self.assertEqual(path.stat().st_mtime_ns, original)
            self.assertEqual(label(registry.icons(table, [self.b, back])), "📱 🦊 🐼")
            self.assertEqual(label(registry.icons(table, [self.b])), "📱 🐼")
            self.assertEqual(label(registry.icons(table, [self.locked])), "📱 📴")
            table["test1"]["emoji"] = "🐈"
            path.write_text(json.dumps(table))
            self.assertEqual(
                registry.icons(registry.associations(self.phones, path), self.phones), "🐈 🐼"
            )
            path.write_text("broken-user-edit")
            with self.assertRaises(ValueError):
                registry.associations(self.phones, path)
            self.assertEqual(path.read_text(), "broken-user-edit")

    def test_names(self):
        self.assertEqual(slot(["Term", "Test", "📱 🐼", "Other"]), 2)
        self.assertEqual(slot(["📱 📴", "Next"]), 0)
        self.assertIsNone(slot(["a", "b"]))
        self.assertIsNone(slot(["📱 Call notes", "📱 Development"]))
        self.assertEqual(slot(["📱 Call notes", "📱 🌻 🪐"]), 1)
        from workspaces import available_spare
        self.assertEqual(available_spare(["➕ Spare", "Files", "➕ Spare"], {0, 1}), 2)
        self.assertIsNone(available_spare(["➕ Spare", "Files"], {0}))
        self.assertFalse(registry.icon_ok("bad\ntext"))
        self.assertFalse(registry.icon_ok("📴"))
        self.assertTrue(registry.icon_ok("🐿️"))
        with self.assertRaises(ValueError):
            registry.validate({"a": {"emoji": "🐼"}, "b": {"emoji": "🐼"}})

    def test_large_table(self):
        many = [Phone("dev" + str(i), "device", str(i), "3-1", "Android") for i in range(160)]
        table = registry.assign({}, many)
        registry.validate(table)
        self.assertEqual(len({x["emoji"] for x in table.values()}), len(many))

    def test_terminal_only_tiles(self):
        area=(0,35,1920,1045)
        self.assertEqual(cells(area,[.46]*3,mirrors=False),
            [(None,(0,35,640,1045)),(None,(640,35,640,1045)),(None,(1280,35,640,1045))])
        for width,h in ((1920,1045),(3028,934),(1366,730)):
            for count in range(1,7):
                out=cells((0,0,width,h),[.46]*count,mirrors=False)
                self.assertEqual(len(out),count)
                for i,(screen,(x,y,w,hh)) in enumerate(out):
                    self.assertIsNone(screen)
                    self.assertGreater(w,380)
                    self.assertTrue(0<=x<x+w<=width and 0<=y<y+hh<=h)
                    for _,(x2,y2,w2,h2) in out[:i]:
                        self.assertTrue(x+w<=x2 or x2+w2<=x or y+hh<=y2 or y2+h2<=y)
    def test_original_geometry_after_rotation(self):
        for area in [(0,0,3028,934),(0,35,1920,1045),(0,0,1366,768)]:
            base = [.45,.486,.45,.446]
            original = cells(area,base)
            for n in range(30):
                ratios=[1/r if i == (n%4) else r for i,r in enumerate(base)]
                rotated=cells(area, ratios)
                for i,(screen,terminal) in enumerate(rotated):
                    x,y,w,h=screen
                    xx,yy,ww,hh=terminal
                    self.assertTrue(x+w <= xx or y+h <= yy)
                    self.assertTrue(ww>=380 and hh>=285)
                    # The client fits native video inside a contiguous frame.
                    fw, fh = fitted(w, h, ratios[i])
                    self.assertTrue(fw <= w and fh <= h)
                    self.assertLess(abs((fw-10)/(fh-36)-ratios[i]),.035)
                    self.assertTrue(x+w == xx or y+h == yy)
                self.assertEqual(sum(w*h for pair in rotated for _,_,w,h in pair),area[2]*area[3])
                self.assertEqual(cells(area,base),original)
        wide=cells((0,0,3028,934),[.46]*4)
        self.assertEqual({t[1] for s,t in wide},{0})
        self.assertEqual({t[3] for s,t in wide},{934})

    def test_layout(self):
        for width, height in ((1920, 1045), (3028, 934), (1366, 728), (2560, 1400)):
            for n in range(1, 7):
                windows = sum(
                    [
                        list(pair)
                        for pair in cells(
                            (0, 35, width, height), [0.45, 0.5, 0.75, 0.42, 0.55, 0.49][:n]
                        )
                    ],
                    [],
                )
                self.assertEqual(len(windows), n * 2)
                for i, (x, y, w, h) in enumerate(windows):
                    self.assertGreaterEqual(x, 0)
                    self.assertGreaterEqual(y, 35)
                    self.assertLessEqual(x + w, width)
                    self.assertLessEqual(y + h, height + 35)
                    for x2, y2, w2, h2 in windows[:i]:
                        self.assertTrue(x + w <= x2 or y + h <= y2 or x2 + w2 <= x or y2 + h2 <= y)


if __name__ == "__main__":
    unittest.main()
