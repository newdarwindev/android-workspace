"""Offline VTE child with canned, clearly synthetic pane content."""

import sys


MODELS = {
    "pixel-3a": "Pixel 3a",
    "galaxy-s21": "Galaxy S21",
    "moto-g-5g": "Moto g 5G",
}
session = sys.argv[1] if len(sys.argv) > 1 else "demo-phone"
model = MODELS.get(session, "Demo phone")


def show(role):
    print("\x1b[2J\x1b[H", end="")
    print("ANDROID WORKSPACE  /  OFFLINE DEMO")
    print(f"Synthetic session: {session} · {model}")
    print("No device, network, or host command is used by this fixture.\n")
    if role == "stats":
        print("SYSTEM  ·  SYNTHETIC SAMPLE")
        print("CPU       18%   8 virtual cores")
        print("MEMORY    5.2 / 12.0 GiB")
        print("STORAGE   42 / 128 GiB   ·   33%")
        print("BATTERY   84%   ·   31.2°C")
        print("NETWORK   1.0 KiB/s down   256 B/s up")
    elif role == "logs":
        print("LOGCAT  ·  SYNTHETIC SAMPLE")
        print("09:41:02.011 I DemoSensor: sample temperature 31.2 C")
        print("09:41:02.128 D PaneRouter: sample event: stats")
        print("09:41:02.450 I LayoutDemo: static sample record")
        print("09:41:03.001 W DemoSensor: synthetic sample warning")
        print("09:41:03.204 I WorkspaceDemo: no device connected")
    else:
        print("SHELL  ·  LOCAL DEMO COMMANDS")
        print("demo@workspace:~$ workspace status")
        print("Demo mode is active. Device commands are disabled.")
        print("Available panes: shell, stats, logs")
        print("demo@workspace:~$ ")
    sys.stdout.flush()


show("shell")
for line in sys.stdin:
    words = line.strip().lower().split()
    if len(words) == 2 and words[0] == "pane" and words[1] in {"shell", "stats", "logs"}:
        show(words[1])
    elif line.strip():
        print("Demo mode: input is local fixture text; no command was run.")
        sys.stdout.flush()
