"""Exercise real pane resizing in a temporary tmux server without phones."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mux


class PaneTests(unittest.TestCase):
    def test_reflow_preserves_processes_focus_and_zoom(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(mux, "CMD", ["/usr/bin/tmux", "-S", str(Path(tmp) / "test.sock")]),
            patch.object(mux, "runtime", return_value=Path(tmp)),
            patch.object(mux, "pane_cmd", return_value=["/bin/cat"]),
        ):
            mux.run("-f", str(mux.ROOT / "tmux.conf"), "new-session", "-d", "-s", "base", "/bin/cat")
            try:
                mux.ensure("phone")
                target = "=phone:0"

                def read(fmt):
                    return mux.run("list-panes", "-t", target, "-F", fmt).stdout.splitlines()

                def resize(width, height):
                    mux.run("resize-window", "-t", target, "-x", str(width), "-y", str(height))
                    mux.balance("phone")
                    return [list(map(int, line.split())) for line in read(
                        "#{pane_left} #{pane_width} #{pane_height}"
                    )]

                ids = read("#{pane_id} #{pane_pid} #{@android_pane}")
                mux.run("select-pane", "-t", target + ".2")
                self.assertEqual(mux.pane_states()["phone"], ("logs", False))
                narrow = resize(63, 51)
                self.assertEqual([w for x, w, h in narrow], [63] * 3)
                self.assertGreaterEqual(min(h for x, w, h in narrow), 10)
                shell, stats, logs = resize(100, 25)
                self.assertEqual(shell[2], 24)
                self.assertEqual(stats[:2], logs[:2])
                self.assertEqual(stats[0], shell[1] + 1)
                self.assertGreaterEqual(stats[1], 44)
                self.assertEqual(read("#{pane_active}"), ["0", "0", "1"])
                mux.zoom("phone", "stats")
                self.assertEqual(mux.pane_states()["phone"], ("stats", True))
                resize(63, 51)
                self.assertEqual(read("#{window_zoomed_flag}"), ["1"] * 3)
                mux.zoom("phone", "logs")
                self.assertEqual(mux.pane_states()["phone"], ("logs", True))
                mux.zoom("phone", "logs")
                self.assertEqual(mux.pane_states()["phone"], ("shell", False))
                self.assertEqual(resize(63, 51), narrow)
                self.assertEqual(read("#{pane_id} #{pane_pid} #{@android_pane}"), ids)
            finally:
                mux.run("kill-server", check=False)
