"""Synthetic phone transitions and notification checks. Never touch real displays."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import hub
from phones import Phone


class Notices(unittest.TestCase):
    def test_adds_and_reconnects(self):
        one = Phone("device-a", "device", "7", "1-5", "Test Phone A")
        two = Phone("device-b", "device", "8", "1-6", "Test Phone B")
        again = Phone("device-b", "device", "9", "1-2", "Test Phone B")

        def live(p, e):
            return dict(serial=p.serial, tid=p.tid, port=p.port, model=p.model, emoji=e)

        a = {"first": live(one, "🦊")}
        b = {**a, "second": live(two, "🐼")}
        c = {**a, "second": live(again, "🐼")}
        with (
            patch.object(hub, "send_notification") as send,
            patch.object(hub, "info", return_value="Android 12"),
        ):
            hub.announce_changes(a, b, [one, two])
            self.assertEqual(send.call_count, 1)
            self.assertIn("Test Phone B connected", send.call_args.args[1])
            self.assertIn("📱 🦊 🐼", send.call_args.args[2])
            hub.announce_changes(b, b, [one, two])
            hub.announce_changes(b, a, [one])
            self.assertEqual(send.call_count, 1)
            hub.announce_changes(b, c, [one, again])
            self.assertEqual(send.call_count, 2)
            hub.announce_changes({}, b, [one, two])
            self.assertEqual(send.call_count, 4)

    def test_authorization(self):
        unknown = Phone("new", "unauthorized", "12", "2-1", "Android")
        pending = {}
        with patch.object(hub, "send_notification") as send:
            hub.pending_notices([unknown], pending, 1)
            hub.pending_notices([unknown], pending, 4)
            send.assert_not_called()
            hub.pending_notices([unknown], pending, 6)
            hub.pending_notices([unknown], pending, 15)
            send.assert_called_once()
            hub.pending_notices([], pending, 17)
            self.assertFalse(pending)

    def test_info_and_displays(self):
        p = Phone("private_id", "device", "42", "3-1", "Test phone")
        with patch.object(
            Phone, "shell", return_value=SimpleNamespace(stdout="12\n4194304\n20971520\n84\n")
        ):
            details = hub.info(p)
            for part in ["Android 12", "USB 3-1", "84%", "4.0 GiB RAM", "20.0 GiB storage free"]:
                self.assertIn(part, details)
            self.assertNotIn("private_id", details)
        env = [(":0", {"DISPLAY": ":0"}), (":10", {"DISPLAY": ":10"})]
        with (
            patch.object(hub, "displays", return_value=env),
            patch.object(
                hub.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="1")
            ) as run,
        ):
            hub.send_notification("🐼", "Test", details)
            self.assertEqual([r.kwargs["env"]["DISPLAY"] for r in run.call_args_list], [":0", ":10"])


if __name__ == "__main__":
    unittest.main()
