"""Exercise the real tmux layout and reconnect behavior in a private test server."""

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import mux


class PhoneSessions(unittest.TestCase):
    def test_create_reuse_resize_and_zoom(self):
        with tempfile.TemporaryDirectory(prefix="aw-tty-") as temp:
            folder = Path(temp)
            cmd = ["/usr/bin/tmux", "-S", str(folder / "test-socket")]

            def standin(name, role):
                return ["/usr/bin/cat"]

            with (
                patch.object(mux, "runtime", return_value=folder),
                patch.object(mux, "CMD", cmd),
                patch.object(mux, "pane_cmd", standin),
            ):
                daemon = subprocess.Popen(
                    [*cmd, "-f", str(mux.ROOT / "tmux.conf"), "-D"], env=mux.env()
                )
                try:
                    for _ in range(80):
                        if mux.run("show-options", "-sg", "exit-empty", check=False).returncode == 0:
                            break
                        time.sleep(0.03)

                    def panes(name):
                        return mux.run(
                            "list-panes",
                            "-t",
                            "=" + name + ":0",
                            "-F",
                            "#{pane_id} #{pane_pid} #{@android_pane} #{pane_left} #{pane_top} #{pane_dead}",
                        ).stdout.splitlines()

                    for name in ["pixel-3a", "pixel-3a-2", "redmi-note-9-pro"]:
                        mux.ensure(name)
                        a = panes(name)
                        self.assertEqual(len(a), 3)
                        self.assertEqual([r.split()[2] for r in a], ["shell", "stats", "logs"])
                        self.assertEqual([r.split()[3] for r in a], ["0"] * 3)
                        self.assertEqual([r.split()[5] for r in a], ["0"] * 3)
                        self.assertEqual(
                            sorted(int(r.split()[4]) for r in a), [int(r.split()[4]) for r in a]
                        )
                        mux.ensure(name)
                        self.assertEqual(a, panes(name))
                    for role, idx in [("stats", "1"), ("logs", "2"), ("logs", "0")]:
                        mux.zoom("pixel-3a", role)
                        active = mux.run(
                            "display-message",
                            "-t",
                            "=pixel-3a:0",
                            "-p",
                            "#{pane_index} #{window_zoomed_flag}",
                        ).stdout.strip()
                        self.assertEqual(active, idx + " " + ("0" if idx == "0" else "1"))
                    win = "=pixel-3a:0"
                    mux.run("resize-pane","-t",win+".2","-y","1")
                    mux.balance("pixel-3a")
                    heights = [int(s) for s in mux.run("list-panes","-t",win,"-F","#{pane_height}").stdout.splitlines()]
                    self.assertGreaterEqual(min(heights),8)
                    self.assertEqual(sum(heights), 46)
                    original = panes("pixel-3a")
                    # Reattach a fresh terminal without restarting any pane process.
                    master, slave = os.openpty()
                    env = mux.env()
                    env["TERM"] = "xterm-256color"
                    client = subprocess.Popen(
                        [*cmd, "attach-session", "-t", "=pixel-3a"],
                        stdin=slave,
                        stdout=slave,
                        stderr=slave,
                        env=env,
                    )
                    try:
                        for _ in range(50):
                            if mux.size_client(client.pid, False):
                                break
                            time.sleep(0.04)
                        self.assertIn(
                            "ignore-size", mux.run("list-clients", "-F", "#{client_flags}").stdout
                        )
                        self.assertTrue(mux.size_client(client.pid, True))
                        self.assertNotIn(
                            "ignore-size", mux.run("list-clients", "-F", "#{client_flags}").stdout
                        )
                        mux.run("detach-client", "-s", "=pixel-3a")
                        self.assertEqual(client.wait(timeout=3), 0)
                    finally:
                        if client.poll() is None:
                            client.terminate()
                            client.wait(timeout=3)
                        os.close(master)
                        os.close(slave)
                    self.assertEqual(
                        [s.split()[1] for s in original], [s.split()[1] for s in panes("pixel-3a")]
                    )
                    self.assertEqual(
                        len(mux.run("list-sessions", "-F", "#{session_name}").stdout.splitlines()), 3
                    )
                finally:
                    daemon.terminate()
                    daemon.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
