"""Device-independent checks for the desktop protocol, input and identity boundaries."""
import io
import json
import socket
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desktop import bridge, control, identity, mirror, session, shell, video


class Stream:
    def __init__(self, data=b""):
        self.data = io.BytesIO(data)
        self.sent = bytearray()

    def recv(self, n):
        return self.data.read(min(3, n))

    def sendall(self, raw):
        self.sent.extend(raw)


def phone(serial="TEST01", tid="1", wifi=False):
    link = bridge.Link(tid, serial if not wifi else "adb-" + serial + "-DEMO", wifi)
    return bridge.Device(link, bridge.identity(serial), "Sample", "15", "arm64-v8a", True)


class TransportTests(unittest.TestCase):
    def test_only_local_and_authorized(self):
        table = """TEST01 device usb:1-2 transport_id:20
TEST02 unauthorized usb:1-4 transport_id:21
TEST03 offline usb:1-5 transport_id:22
emulator-5554 device transport_id:23
192.0.2.1:5555 device transport_id:24
adb-TEST01-DEMO._adb-tls-connect._tcp device transport_id:25
TEST04 device transport_id:26
TEST05 device transport_id:bad
192.0.2.2:33000 device transport_id:27
"""
        found, count = bridge.parse_transports(table)
        self.assertEqual([p.tid for p in found], ["20", "25", "26"])
        self.assertEqual(count, 1)
        self.assertEqual(bridge.ENDPOINT, ("127.0.0.1", 5037))
        self.assertTrue(found[1].wifi)
        self.assertNotIn("TEST01", repr(found))

    def test_tls_service_must_be_unique(self):
        ad = "adb-TEST01-DEMO _adb-tls-connect._tcp. 192.0.2.2:33000\n"
        self.assertEqual(bridge.tls_services(ad), {"192.0.2.2:33000": "adb-TEST01-DEMO"})
        self.assertFalse(bridge.tls_services(ad + ad.replace("TEST01", "TEST02")))
        self.assertFalse(bridge.tls_services(ad.replace("33000", "5555")))
        self.assertFalse(bridge.tls_services(ad.replace("connect", "pairing")))

    @patch("desktop.bridge.read_command")
    def test_matching_wifi_and_usb_priority(self, call):
        call.return_value = "TEST01\n14\narm64-v8a\nPixel_3a\n1\n1\n2000\nyes\n"
        candidate = bridge.Link("2", "192.0.2.2:34500", True, "adb-TEST01-DEMO")
        wifi = bridge.inspect_phone(candidate)
        cable = bridge.inspect_phone(bridge.Link("4", "TEST01"))
        self.assertEqual(wifi.id, cable.id)
        self.assertEqual(bridge.select_devices([wifi, cable]), {cable.id: cable})
        self.assertEqual(bridge.select_devices([cable, wifi]), {cable.id: cable})
        self.assertEqual(bridge.select_devices([wifi]), {wifi.id: wifi})
        self.assertTrue(wifi.hid)
        self.assertEqual(wifi.name, "Pixel 3a")
        with self.assertRaises(bridge.BridgeError):
            bridge.inspect_phone(bridge.Link("7", "OTHER"))
        call.return_value = call.return_value.replace("TEST01", "OTHER")
        with self.assertRaises(bridge.BridgeError):
            bridge.inspect_phone(candidate)
        call.return_value = "TEST01\n14\narm64-v8a\nPixel_3a\n0\n1\n2000\nyes\n"
        with self.assertRaises(bridge.BridgeError):
            bridge.inspect_phone(candidate)

    def test_wire_framing_handles_short_reads_and_errors(self):
        sock = Stream(b"OKAY0005hello")
        bridge._request(sock, "host:version")
        self.assertEqual(sock.sent, b"000chost:version")
        self.assertEqual(bridge._reply(sock), b"hello")
        with self.assertRaises(bridge.BridgeError) as error:
            bridge._request(Stream(b"FAIL0007PRIVATE"), "host:test")
        self.assertNotIn("PRIVATE", str(error.exception))
        for body in [b"qqqq", b"0004abc"]:
            with self.assertRaises(bridge.BridgeError):
                bridge._reply(Stream(body))

    @patch("desktop.bridge.socket.create_connection")
    def test_invalid_transport_never_contacts_device(self, connect):
        with self.assertRaises(bridge.BridgeError):
            bridge.stream("1:other", "test")
        connect.assert_not_called()
        with self.assertRaises(bridge.BridgeError):
            bridge.stage_file(phone(), Path("invalid"), "/data/local/tmp/other")
        connect.assert_not_called()

    def test_local_pin_read_leaves_ssh_banner(self):
        peer = Stream(b"ssh-ed25519 " + b"A" * 68 + b"\nSSH-2.0-Android")
        self.assertEqual(shell.host_pin(peer), "A" * 68)
        self.assertEqual(peer.recv(3), b"SSH")
        with self.assertRaises(bridge.BridgeError):
            shell.host_pin(Stream(b"unexpected\n"))
        with self.assertRaises(bridge.BridgeError):
            with shell.open_shell(bridge.Device(bridge.Link("1", "TEST01"), "id", "A", "14",
                                                 "arm64-v8a", False, "0")):
                self.fail("A root shell must be rejected")


class InputTests(unittest.TestCase):
    def test_touch_is_bounded_and_frame_relative(self):
        packet = control.touch("up", 1, 1, (320, 640))
        self.assertEqual(len(packet), 32)
        self.assertEqual(struct.unpack(">BBQiiHHHII", packet),
                         (2, 1, (1 << 64) - 2, 319, 639, 320, 640, 0, 0, 0))
        for x in (-0.1, 1.2, float("nan")):
            with self.assertRaises(ValueError):
                control.touch("move", x, 0, (100, 100))

    def test_sdk_and_hid_have_separate_state(self):
        k = control.Keyboard()
        self.assertEqual(struct.unpack(">BBIII", k.event(65, "A", True, 0x02000000)), (0, 0, 29, 0, 1))
        self.assertEqual(k.release_all(), struct.pack(">BBIII", 0, 1, 29, 0, 0))
        self.assertEqual(k.event(0x01000000, "", True, 0)[2:6], b"\0\0\0\4")
        k.release_all()
        self.assertEqual(k.switch("uhid")[0], 12)
        self.assertEqual(k.event(65, "a", True, 0), struct.pack(">BHHBB6s", 13, 1, 8, 0, 0, b"\x04"))
        self.assertEqual(k.event(65, "a", False, 0)[-8:], bytes(8))
        self.assertEqual(k.switch("sdk")[-3:], b"\x0e\0\1")
        self.assertEqual(k.switch("sdk"), b"")

    def test_rotations_and_configuration(self):
        head = struct.pack(">4sII", b"h264", 320, 640)
        data = head + struct.pack(">QI", 1 << 63, 3) + b"sps" + struct.pack(">QI", 1 << 62, 4) + b"data"
        s = Stream(data)
        self.assertEqual(video.read_header(s), (320, 640))
        self.assertEqual(next(video.frames(s)), b"spsdata")
        with self.assertRaises(bridge.BridgeError):
            video.read_header(Stream(struct.pack(">4sII", b"h264", 10000, 640)))
        with self.assertRaises(bridge.BridgeError):
            next(video.frames(Stream(struct.pack(">QI", 7, video.MAX_PACKET + 1))))

    def test_no_device_audio_or_automatic_clipboard(self):
        options = mirror.command("test", "abc", "00000011", True)
        for item in ["audio=false", "clipboard_autosync=false", "power_on=false",
                     "video_bit_rate=1100000", "max_size=960"]:
            self.assertIn(item, options)
        self.assertIn("max_size=1024", mirror.command("test", "abc", "00000011", False))

    def test_reconnect_never_replays_pending_input(self):
        m = mirror.Mirror(phone())
        self.assertFalse(m.send("touch", ("down", 0, 0)))
        m.ready = True
        self.assertTrue(m.send("key", (65, "a", True, 0)))
        m.close()
        self.assertFalse(m.send("key", (66, "b", True, 0)))
        replacement = mirror.Mirror(phone(tid="3"))
        self.assertTrue(replacement.messages.empty())
        s = session.Session(phone())
        self.assertFalse(s.action("input", b"x"))
        self.assertTrue(s.action("pause", True))
        self.assertTrue(s.paused)
        s.close()
        self.assertFalse(s.action("restart"))

    def test_usb_return_keeps_only_same_phone_ssh_channel(self):
        import queue
        s = session.Session(phone(tid="7", wifi=True))
        inbox = s.ssh_queue = queue.Queue()
        self.assertFalse(s.prefer_usb(phone("OTHER")))
        self.assertTrue(s.prefer_usb(phone()))
        self.assertFalse(s.phone.wifi)
        self.assertIs(s.ssh_queue, inbox)
        s.close()

    def test_mailbox_discards_stale_screen_frames(self):
        box = session.Mailbox()
        for i in range(280):
            box.write("frame", i)
            box.write("log", str(i))
        box.write("terminal", b"one")
        box.write("terminal", b"two")
        frame, _, log, terminal = box.read()
        self.assertEqual(terminal, b"onetwo")
        self.assertEqual(frame, 279)
        self.assertEqual(len(log.splitlines()), 250)
        self.assertEqual(box.read(), (None, None, "", b""))


class ProfileTests(unittest.TestCase):
    def test_migration_never_copies_pairing_and_avoids_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            old = {"TEST01": {"emoji": "🌻", "model": "Pixel 3a", "session": "private-demo"}}
            identity.save_json(path / "devices.json", old)
            prefs = identity.Profiles(path)
            prefs.assign([phone(), phone("TEST02", "2")])
            exported = prefs.path.read_text()
            for prohibited in ["TEST01", "private-demo", "session", "wireless"]:
                self.assertNotIn(prohibited, exported)
            self.assertEqual(prefs.table[phone().id], {"emoji": "🌻", "name": "Pixel 3a"})
            self.assertEqual(len(prefs.table), 2)
            self.assertEqual(prefs.table, identity.Profiles(path).table)
            self.assertEqual(json.loads((path / "devices.json").read_text()), old)
            with self.assertRaises(ValueError):
                prefs.merge({phone().id: {"emoji": "🎈", "name": "Conflicting"}})
            with self.assertRaises(ValueError):
                prefs.merge({phone().id: {"emoji": "🌻", "name": "Pixel 3a", "secret": "invalid"}})
            if sys.platform != "win32":
                self.assertEqual(prefs.path.stat().st_mode & 0o077, 0)

    def test_choices_survive_a_missing_phone(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = identity.Profiles(Path(tmp))
            prefs.remember({"devices": {phone().id: {"keyboard": "uhid"}}})
            prefs.remember({"devices": {}})
            self.assertEqual(identity.Profiles(Path(tmp)).ui["devices"][phone().id]["keyboard"], "uhid")


if __name__ == "__main__":
    unittest.main()
