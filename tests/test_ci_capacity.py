import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ci.runner import capacity


class WorkerCapacity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.proc = Path(temp.name)
        (self.proc / "pressure").mkdir()

    def sample(self, mem=3072, pressure=0, *, starting=True):
        (self.proc / "meminfo").write_text(f"MemAvailable: {mem * 1024} kB\n")
        (self.proc / "pressure/memory").write_text(
            f"some avg10=25.00 avg60=15.00\nfull avg10={pressure} avg60=4.00\n")
        capacity.check(starting=starting, proc=self.proc)

    def test_thresholds(self):
        self.sample(3072, 1.99)
        self.sample(1280, 7.99, starting=False)
        for mem, pressure, starting in ((3071, 0, True), (1279, 0, False),
                                        (4000, 2, True), (4000, 8, False),
                                        (4000, "nan", False), (4000, -1, False)):
            with self.subTest(mem=mem, pressure=pressure), self.assertRaises(RuntimeError):
                self.sample(mem, pressure, starting=starting)

    def test_measurements(self):
        (self.proc / "meminfo").write_text("MemFree: 8192000 kB\n")
        with self.assertRaisesRegex(RuntimeError, "measure"):
            capacity.check(proc=self.proc)
        (self.proc / "meminfo").write_text("MemAvailable: 8192000 kB\n")
        capacity.check(proc=self.proc)
        (self.proc / "pressure/memory").write_text("some avg10=0.00\n")
        with self.assertRaisesRegex(RuntimeError, "pressure"):
            capacity.check(proc=self.proc)

    @patch.object(capacity, "check")
    @patch.object(capacity.subprocess, "Popen")
    def test_before_start(self, start, check):
        check.side_effect = RuntimeError("low")
        with self.assertRaisesRegex(RuntimeError, "low"):
            capacity.supervise(["worker"])
        start.assert_not_called()

    @patch.object(capacity, "check")
    @patch.object(capacity.subprocess, "Popen")
    def test_pressure_during_work(self, start, check):
        child = start.return_value.__enter__.return_value
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired(["worker"], 0.5)
        check.side_effect = [None, RuntimeError("low")]
        with self.assertRaisesRegex(RuntimeError, "low"):
            capacity.supervise(["worker"])
        start.assert_called_once_with(["worker"])
        child.kill.assert_called_once_with()

    @patch.object(capacity, "check")
    @patch.object(capacity.subprocess, "Popen")
    def test_worker_exit_is_preserved(self, start, check):
        child = start.return_value.__enter__.return_value
        child.wait.side_effect = [subprocess.TimeoutExpired(["worker"], 0.5), 17]
        self.assertEqual(capacity.supervise(["worker"]), 17)
        self.assertEqual(check.call_count, 2)
        child.kill.assert_not_called()
