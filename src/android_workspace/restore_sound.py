#!/usr/bin/python3 -B
"""Restore an enrolled phone's saved pre-mute settings on explicit request."""
import argparse
import subprocess
import sys
from pathlib import Path

from phones import DeviceError, phones
from registry import associations
from wireless import private_json

SAVED = Path.home() / ".local/share/android-workspace"
ALLOWED = {
    "secure": {"charging_vibration_enabled", "charging_sounds_enabled"},
    "system": set("""
        vibrate_when_ringing haptic_feedback_enabled haptic_feedback_intensity
        notification_vibration_intensity ring_vibration_intensity sound_effects_enabled
        lockscreen_sounds_enabled dtmf_tone media_vibration_intensity alarm_vibration_intensity
        hardware_haptic_feedback_intensity vibrate_on SEM_VIBRATION_FORCE_TOUCH_INTENSITY
        SEM_VIBRATION_NOTIFICATION_INTENSITY VIB_RECVCALL_MAGNITUDE VIB_FEEDBACK_MAGNITUDE
        camera_feedback_vibrate dialing_keypad_vibrate navigation_gestures_vibrate
        sip_key_feedback_vibration keyboard_vibration_enabled
        """.split()),
}
DND = {0:"off", 1:"priority", 2:"none", 3:"alarms"}


def plan(settings):
    commands = ["set -e"]
    for group, names in ALLOWED.items():
        for key, val in settings[group].items():
            if key not in names or (val is not None and (type(val) is not int or not 0 <= val <= 100)):
                raise ValueError("Unexpected sound preference")
            if val is None:
                commands.append(f"settings delete {group} {key}")
            else:
                commands.append(f"settings put {group} {key} {val}")
    volume = settings["media"]
    mode = settings["global"]["zen_mode"]
    if type(volume) is not int or not 0 <= volume <= 100 or type(mode) is not int or mode not in DND:
        raise ValueError("Unexpected sound setting")
    commands.append(f"cmd notification set_dnd {DND[mode]}")
    commands.append(f"cmd media_session volume --stream 3 --set {volume}")
    commands.extend(["settings get global zen_mode","settings get global mode_ringer"])
    return "\n".join(commands)


def main():
    parser = argparse.ArgumentParser(description="Restore the sound and vibration settings saved before muting.")
    parser.add_argument("phone", nargs="?", help="Saved phone emoji or session name")
    parser.add_argument("--all", action="store_true", help="All connected phones with a saved snapshot")
    parser.add_argument("--dry-run", action="store_true", help="Validate settings without changing any phone")
    args = parser.parse_args()
    if bool(args.phone) == args.all:
        parser.error("Choose a phone by emoji or use --all.")
    table = associations([])
    found = 0
    for phone in phones():
        if phone.state != "device" or phone.serial not in table:
            continue
        row = table[phone.serial]
        name, icon = row["session"], row["emoji"]
        if not args.all and args.phone not in (name, icon):
            continue
        src = SAVED / ("sound-before-" + name + ".json")
        if not src.is_file():
            print(icon, "No saved sound settings.")
            continue
        snapshot = private_json(src)
        if snapshot["device"] != name:
            raise ValueError("Sound settings belong to a different phone.")
        st = snapshot["settings"]
        command = plan(st)
        phone.verify()
        if phone.shell("getprop ro.serialno").stdout.strip() != phone.serial:
            raise DeviceError("Device identity changed.")
        found += 1
        if args.dry_run:
            print(icon, name, "verified saved settings from",snapshot["time"])
            continue
        reply = phone.shell(command, timeout=40)
        if reply.stderr.strip():
            raise DeviceError("Android reported a problem applying sound settings.")
        print(icon, name, "applied saved sound and vibration settings.")
        expected = [str(st["global"]["zen_mode"]), str(st["global"]["mode_ringer"])]
        if reply.stdout.strip().splitlines()[-2:] != expected:
            print(icon, "Check the ring/vibrate switch on the phone. Android reports a different ringer mode.")
    if not found:
        raise DeviceError("No connected phone has matching saved settings.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, TypeError, DeviceError, subprocess.SubprocessError) as e:
        print("Sound restore:", e, file=sys.stderr)
        sys.exit(1)
