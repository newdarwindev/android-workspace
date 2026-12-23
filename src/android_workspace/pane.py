#!/usr/bin/python3 -Bu
"""Long-lived tmux pane jobs, bound to one registered phone by its stable serial."""

import os
import shutil
import threading
import subprocess
import sys
import time

from diagnostics import (
    BASE,
    ESC,
    GOLD,
    MUTED,
    QUERY,
    FAST_QUERY,
    RESET,
    SKY,
    format_log,
    redraw,
    render,
    safe,
    sample,
    tint,
)
from hub import read_state
from phones import ADB, DeviceError, adb_env, choose, phones
from transport import ssh_args


def link(name):
    item = read_state().get(name)
    if not item:
        return None
    p = choose(phones(), tid=item["tid"], serial=item["serial"])
    if item["port"] != p.port:
        raise DeviceError("Android connection changed")
    p.verify()
    return p


def say(text, color=MUTED):
    print(tint(text, color), flush=True)


def shell(p, name):
    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    # A still-live SSH session can finish work over Wi-Fi when USB returns.
    # Stop a wireless session if no approved link remains on this network.
    child = subprocess.Popen(ssh_args(p), env=env)
    try:
        while child.poll() is None:
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                if p.wireless_target:
                    # Preserve an existing wireless shell after USB returns
                    # while it is still enrolled and on the authorized network.
                    if not any(q.tid == p.tid and q.serial == p.serial for q in phones(wifi_only=True)):
                        break
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    if child.returncode == 0:
        say("SSH session ended. Reopening…")


def stats(p, name):
    device = [safe(s, 72) for s in p.shell(BASE).stdout.strip().splitlines()]
    prev = None
    next_full = 0
    while True:
        start = time.monotonic()
        if read_state().get(name, {}).get("tid") != p.tid:
            break
        if p.call("get-serialno", timeout=4).stdout.strip() != p.selector:
            break
        query = FAST_QUERY
        if start >= next_full:
            query = QUERY
            next_full = start + 10
        now = sample(p.shell(query, timeout=14 if p.wireless_target else 8).stdout, prev)
        w, h = shutil.get_terminal_size((74, 16))
        print(redraw(render(now, device, w, h), h), end="", flush=True)
        prev = now
        time.sleep(max(0.4, 2.5 - time.monotonic() + start))


def logs(p, name):
    # Read Android's system and crash buffers. No disk export or buffer clearing.
    command = 'exec logcat -b system -b crash -v threadtime -T 30 "*:I"'
    child = subprocess.Popen(
        [ADB, "-t", p.tid, "shell", "-T", "-e", "none", command],
        stdin=subprocess.DEVNULL,
        env=adb_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        errors="replace",
    )
    # logcat can be quiet. Follow link changes even if no new messages arrive.
    done = threading.Event()

    def monitor():
        while not done.wait(1.0):
            if read_state().get(name, {}).get("tid") != p.tid:
                if child.poll() is None:
                    child.terminate()
                return

    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        for raw in child.stdout:
            if raw.strip():
                print(format_log(raw), flush=True)
        child.wait(timeout=3)
    finally:
        done.set()
        thread.join(timeout=1)
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main(name, role):
    proc = {"shell": shell, "stats": stats, "logs": logs}[role]
    state = ""
    delay = 1
    while True:
        started = time.monotonic()
        p = None
        try:
            p = link(name)
            if p is None:
                if state != "offline":
                    if role == "stats":
                        _, h = shutil.get_terminal_size((74, 16))
                        print(redraw([tint("Offline · Waiting for USB or Wi-Fi", GOLD)], h), end="", flush=True)
                    else:
                        say("Offline · Waiting for " + name + " over USB or Wi-Fi", GOLD)
                    state = "offline"
                time.sleep(1.5)
                delay = 1
                continue
            state = "online"
            if role == "logs":
                say(f"Android system + crash  ·  {p.via}  ·  " + time.strftime("%H:%M:%S"), SKY)
            if role == "shell":
                say("SSH  ·  " + p.link_label, SKY)
            proc(p, name)
        except KeyboardInterrupt:
            pass
        except (DeviceError, OSError, subprocess.SubprocessError, ValueError):
            if role != "stats" and state == "online":
                say("Waiting for the phone…", GOLD)
        if time.monotonic() - started >= 10:
            delay = 1
        if p is not None and read_state().get(name, {}).get("tid") != p.tid:
            delay = 1
            continue
        time.sleep(delay)
        delay = min(15, delay * 2)


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2])
    finally:
        print(ESC + "?25h" + RESET, end="", flush=True)
