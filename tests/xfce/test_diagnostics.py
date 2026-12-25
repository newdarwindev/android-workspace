import re
import unittest

from diagnostics import format_log, render, sample
from phones import Phone
from registry import assign

RAW = """@cpu
cpu  110 0 110 760 20 0 0 0
cpu0 110 0 110 760 20 0 0 0
procs_running 3
procs_blocked 1
@up
86520 30155
@load
1.00 2.00 3.00 3/810 3301
@memory
MemTotal: 4194304 kB
MemAvailable: 1048576 kB
SwapTotal: 2097152 kB
SwapFree: 1048576 kB
@disk
/dev/block/dm-5 52428800 41943040 10485760 80% /data
@battery
USB powered: true
level: 84
scale: 100
status: 2
voltage: 4200
temperature: 312
@thermal
Thermal Status: 0
Temperature{mValue=37.5, mType=0, mName=cpu0}
Temperature{mValue=44.6, mType=0, mName=cpu1}
@freq
1200000
@net
lo: 100 0 0 0 0 0 0 0 10 0
wlan0: 4096 0 0 0 0 0 0 0 1024 0
@io
@end
"""


class DiagnosticTests(unittest.TestCase):
    def test_live(self):
        a = sample(RAW, stamp=11.0)
        b = sample(
            RAW.replace("110 0 110 760 20", "125 0 115 830 30").replace("4096 0", "6144 0"),
            prev=a,
            stamp=13.0,
        )
        self.assertEqual(b.cpu["cpu"], 20)
        self.assertEqual(b.io_wait, 10)
        self.assertEqual(b.rx, 1024)
        self.assertEqual(b.tx, 0)
        self.assertEqual(b.temps[0], 44.6)
        self.assertEqual((b.running, b.blocked, b.threads), (3, 1, 810))
        for width, height in [(42, 16), (52, 18), (135, 14), (96, 10)]:
            rows = render(b, ["12", "2022-05-05", "arm64-v8a", "4.9-test", "test"], width, height)
            text = re.sub(r"\x1b\[[0-9;]*[mG]", "", "\n".join(rows))
            self.assertLessEqual(len(rows), height)
            for field in (
                "20%",
                "75%",
                "80%",
                "10.0 GiB free",
                "84%",
                "31.2°C",
                "1d 00:02:00",
                "1.0K/s",
            ):
                self.assertIn(field, text)
        with self.assertRaises(ValueError):
            sample("unexpected")

    def test_log_untrusted_content(self):
        line = "09-13 07:00:11.000  123   333 W system: Hello\x1b]52;c;test\x07\n"
        clean = re.sub(r"\x1b\[[0-9;]*m", "", format_log(line))
        self.assertTrue(clean.startswith("07:00:11 W system Hello"))
        self.assertNotIn("\x1b", clean)
        self.assertNotIn("\x07", clean)

    def test_same_model(self):
        b = [Phone(str(i), "device", str(i), "3-" + str(i), "Pixel 3a") for i in range(1, 4)]
        t = assign({}, b)
        self.assertEqual(
            [item["session"] for item in t.values()], ["pixel-3a", "pixel-3a-2", "pixel-3a-3"]
        )
        self.assertEqual(assign(t, b[::-1]), t)



class Cost(unittest.TestCase):
    def test_light_sample_retains_slow_fields(self):
        from diagnostics import FAST_QUERY, sample
        self.assertNotIn("dumpsys",FAST_QUERY)
        a=sample("@up\n120 30\n@disk\n/data 80 65 15 84% /data\n@battery\nlevel: 75\n@thermal\nThermal Status: 1\n@end\n")
        b=sample("@up\n123 30\n@end\n",a)
        self.assertEqual((b.battery,b.data,b.thermal),({"level":"75"},(80,65,15),"light"))
        self.assertEqual(b.up,123)

if __name__ == "__main__":
    unittest.main()
