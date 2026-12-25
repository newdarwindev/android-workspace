"""Guard a disposable build worker without changing the host's memory settings."""
from __future__ import annotations

import math
from pathlib import Path
import subprocess
import sys


START_MIB = 3072
RESERVE_MIB = 1280


def check(*, starting=False, proc=Path("/proc")):
    fields = (proc / "meminfo").read_text(encoding="ascii").splitlines()
    available = next((line.split() for line in fields if line.startswith("MemAvailable:")), [])
    if len(available) != 3 or available[2] != "kB" or not available[1].isdigit():
        raise RuntimeError("Cannot measure available host memory")
    free_mib = int(available[1]) // 1024
    if free_mib < (START_MIB if starting else RESERVE_MIB):
        raise RuntimeError("Insufficient host memory for the isolated release worker")
    pressure = proc / "pressure/memory"
    if pressure.exists():
        rows = pressure.read_text(encoding="ascii").splitlines()
        full = next((row for row in rows if row.startswith("full ")), "")
        value = next((field[6:] for field in full.split() if field.startswith("avg10=")), "nan")
        blocked = float(value)
        if not math.isfinite(blocked) or not 0 <= blocked < (2 if starting else 8):
            raise RuntimeError("Host memory pressure is too high for a release worker")


def supervise(command):
    # The Docker client inherits the one-use input pipe. The host wrapper never
    # reads it. job.sh owns the container and removes it on every error path.
    check(starting=True)
    with subprocess.Popen(command) as child:
        try:
            while True:
                try:
                    return child.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    check()
        except BaseException:
            if child.poll() is None:
                child.kill()
            raise


if __name__ == "__main__":
    raise SystemExit(supervise(sys.argv[1:]))
