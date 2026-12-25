"""Small safety and capture helpers for the isolated XFCE gallery run."""

import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def scenario_path(name):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("Scenario names must be lowercase words separated by hyphens")
    output = Path(os.environ["AW_TEST_OUTPUT"])
    profile = os.environ["AW_TEST_PROFILE"]
    if not re.fullmatch(r"[0-9]+x[0-9]+", profile):
        raise ValueError("Invalid screenshot profile")
    return output / profile / f"{name}.png"


def capture(name):
    """Capture only the current Xvfb root and validate the expected PNG size."""
    target = scenario_path(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.environ.get("AW_TEST_ISOLATED") != "1":
        raise RuntimeError("Screenshot capture requires the isolated XFCE harness")
    subprocess.run(["import", "-silent", "-window", "root", str(target)], check=True, timeout=8)
    data = target.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 24:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"Invalid screenshot: {target.name}")
    width, height = struct.unpack(">II", data[16:24])
    expected = tuple(map(int, os.environ["AW_TEST_PROFILE"].split("x")))
    if (width, height) != expected:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"Screenshot has size {width}x{height}, expected {expected[0]}x{expected[1]}")
    print(f"SCREENSHOT {target.name} {width}x{height}", flush=True)
    return target


class HarnessHelpers(unittest.TestCase):
    def test_scenario_rejects_path_components(self):
        with self.assertRaises(ValueError):
            scenario_path("../host-data")

    def test_offline_terminal_has_canned_pane_content(self):
        script = Path(__file__).parent / "xfce" / "demo_terminal.py"
        result = subprocess.run(
            [sys.executable, "-B", str(script), "pixel-3a"],
            input="pane stats\npane logs\n",
            capture_output=True,
            text=True,
            check=True,
            timeout=3,
        )
        self.assertIn("Synthetic session: pixel-3a · Pixel 3a", result.stdout)
        self.assertIn("SYSTEM  ·  SYNTHETIC SAMPLE", result.stdout)
        self.assertIn("LOGCAT  ·  SYNTHETIC SAMPLE", result.stdout)
        self.assertIn("no device connected", result.stdout)

    def test_session_teardown_is_bounded_and_targets_only_owned_jobs(self):
        session = Path(__file__).parent / "xfce" / "session.sh"
        source = session.read_text(encoding="utf-8")
        begin = source.index("  children=()")
        end_marker = "  trap cleanup_children EXIT"
        end = source.index(end_marker, begin) + len(end_marker)
        cleanup = source[begin:end]
        probe = f"""set -eu
{cleanup}
python3 -c 'import os,signal,time; from pathlib import Path; signal.signal(signal.SIGTERM, signal.SIG_IGN); Path(os.environ[\"AW_CLEANUP_READY\"]).touch(); time.sleep(5)' &
target=$!
for ((attempt = 0; attempt < 100; attempt++)); do
  test -f \"$AW_CLEANUP_READY\" && break
  sleep 0.01
done
test -f \"$AW_CLEANUP_READY\"
sleep 20 &
unrelated=$!
children+=(\"$target\")
cleanup_children
kill -0 \"$unrelated\"
exit_code=0
wait \"$target\" 2>/dev/null || exit_code=$?
kill -TERM \"$unrelated\" 2>/dev/null || true
wait \"$unrelated\" 2>/dev/null || true
test \"$exit_code\" = 137
"""
        with tempfile.TemporaryDirectory() as runtime:
            environment = os.environ.copy()
            environment["XDG_RUNTIME_DIR"] = runtime
            environment["AW_CLEANUP_READY"] = str(Path(runtime) / "ready")
            result = subprocess.run(
                ["bash", "-c", probe],
                capture_output=True,
                text=True,
                timeout=8,
                env=environment,
            )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
