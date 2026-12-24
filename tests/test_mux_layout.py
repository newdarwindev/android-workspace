"""Exercise real pane resizing and selection in a private tmux server."""

from itertools import combinations
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mux


class PaneTests(unittest.TestCase):
    target = "=phone:0"

    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(mux, "CMD", ["/usr/bin/tmux", "-S", str(tmp / "test.sock")]))
        self.enterContext(patch.object(mux, "runtime", return_value=tmp))
        self.enterContext(patch.object(mux, "pane_cmd", return_value=["/bin/cat"]))
        mux.run("-f", str(mux.ROOT / "tmux.conf"), "new-session", "-d", "-s", "base", "/bin/cat")
        self.addCleanup(mux.run, "kill-server", check=False)
        mux.ensure("phone")

    def read(self, fmt):
        return mux.run("list-panes", "-t", self.target, "-F", fmt).stdout.splitlines()

    def jobs(self):
        fmt = "#{session_name} #{pane_id} #{pane_pid} #{@android_pane} #{pane_dead}"
        return sorted(mux.run("list-panes", "-a", "-F", fmt).stdout.splitlines())

    def resize(self, width, height):
        mux.run("resize-window", "-t", self.target, "-x", str(width), "-y", str(height))
        mux.balance("phone")
        return [list(map(int, line.split())) for line in self.read(
            "#{pane_left} #{pane_width} #{pane_height}"
        )]

    def test_reflow_preserves_processes_focus_and_zoom(self):
        jobs = self.jobs()
        mux.run("select-pane", "-t", self.target + ".2")
        self.assertEqual(mux.pane_states()["phone"], ("logs", set()))
        narrow = self.resize(63, 51)
        self.assertEqual([w for x, w, h in narrow], [63] * 3)
        self.assertGreaterEqual(min(h for x, w, h in narrow), 10)
        shell, stats, logs = self.resize(100, 25)
        self.assertEqual(shell[2], 24)
        self.assertEqual(stats[:2], logs[:2])
        self.assertEqual(stats[0], shell[1] + 1)
        self.assertGreaterEqual(stats[1], 44)
        self.assertEqual(self.read("#{pane_active}"), ["0", "0", "1"])
        mux.zoom("phone", "stats")
        self.assertEqual(mux.pane_states()["phone"], ("stats", {"stats"}))
        self.resize(63, 51)
        self.assertEqual(self.read("#{window_zoomed_flag}"), ["1"] * 3)
        mux.zoom("phone", "logs")
        self.assertEqual(mux.pane_states()["phone"], ("logs", {"logs"}))
        mux.zoom("phone", "logs")
        self.assertEqual(mux.pane_states()["phone"], ("shell", set()))
        self.assertEqual(self.resize(63, 51), narrow)
        self.assertEqual(self.jobs(), jobs)

    def test_shift_click_adds_and_removes_each_pair_without_restarting_jobs(self):
        mux.ensure("other")
        mux.run("new-window", "-d", "-t", "=phone:", "-n", "unrelated", "/bin/cat")
        jobs = self.jobs()
        for first, second in combinations(mux.ORDER, 2):
            with self.subTest(first=first, second=second):
                pair = {first, second}
                third, = set(mux.ORDER) - pair
                mux.zoom("phone", first)
                mux.zoom("phone", second, shift=True)
                mux.ensure("phone")  # The hub also runs this periodically and on reconnect.
                self.assertEqual(mux.pane_states()["phone"], (first, pair))
                self.assertEqual(self.read("#{@android_pane}"), [first, second])
                self.assertEqual(self.jobs(), jobs)
                self.assertEqual([w for x, w, h in self.resize(63, 51)], [63, 63])
                left, right = self.resize(125, 28)
                self.assertEqual(right[0], left[1] + 1)
                self.assertEqual(left[1:], right[1:])
                mux.zoom("phone", third, shift=True)
                self.assertEqual(mux.pane_states()["phone"], (first, set(mux.ORDER)))
                self.assertEqual(self.read("#{@android_pane}"), list(mux.ORDER))
                mux.zoom("phone", first, shift=True)
                self.assertEqual(mux.pane_states()["phone"][1], {second, third})
                mux.zoom("phone", third, shift=True)
                self.assertEqual(mux.pane_states()["phone"], (second, {second}))
                mux.zoom("phone", second, shift=True)
                self.assertEqual(mux.pane_states()["phone"], ("shell", set()))
                self.assertEqual(self.read("#{@android_pane}"), list(mux.ORDER))
                self.assertEqual(mux.pane_states()["other"], ("shell", set()))
                self.assertEqual(self.jobs(), jobs)

    def test_keyboard_zoom_and_plain_click_from_a_pair(self):
        jobs = self.jobs()
        mux.zoom("phone", "logs", shift=True)
        mux.zoom("phone", "stats", shift=True)
        for picked in [{"logs"}, {"stats", "logs"}]:
            mux.run("resize-pane", "-Z", "-t", self.target)
            self.assertEqual(mux.pane_states()["phone"], ("logs", picked))
        mux.zoom("phone", "shell")
        self.assertEqual(mux.pane_states()["phone"], ("shell", {"shell"}))
        mux.zoom("phone", "shell")
        self.assertEqual(mux.pane_states()["phone"], ("shell", set()))
        self.assertEqual(self.read("#{@android_pane}"), list(mux.ORDER))
        self.assertEqual(self.jobs(), jobs)
