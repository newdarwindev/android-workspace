"""Opt-in live functional probe. No screen, terminal text or log data leaves memory."""
from __future__ import annotations

import collections
import datetime as dt
import json
import secrets
import time
from pathlib import Path

from . import __version__
from .bridge import LocalDevices, ensure_server, select_devices
from .identity import save_json
from .session import Session
from .payload import installed


def publish(data, destination):
    if destination is not None:
        if destination.is_symlink() or destination.exists():
            raise ValueError("Select a new output filename")
        save_json(destination, data)
    if __import__("sys").stdout:
        print(json.dumps(data, sort_keys=True, separators=(",", ":")))


class Probe:
    """Check two real attached phones without injecting input into Android applications."""
    def __init__(self, phones):
        self.groups = []
        self.seen = set()
        self.crossed = False
        self.errors = collections.Counter()
        self.hidden_at = self.resumed_at = None
        self.time = time.monotonic()
        for phone in phones:
            self.groups.append(Session(phone))
        self.markers = [("AW-" + secrets.token_hex(12)).encode() for _ in self.groups]
        self.tails = [b"" for _ in self.groups]
        self.started = set()
        self.first = {}
        self.after = {}
        self.ready_since = None
        self.prior = {}
        self.drops = 0

    def start(self):
        for group in self.groups:
            group.start()
            group.set_view(visible=True)

    def stop(self):
        for group in self.groups:
            group.close()
        for group in self.groups:
            group.join(4)

    def tick(self):
        now = time.monotonic()
        for i, group in enumerate(self.groups):
            frame, system, log, terminal = group.mail.read()
            if group.ssh_queue is not None and i not in self.started:
                marker = self.markers[i]
                # The marker is split so that the terminal echo itself cannot pass.
                cmd = b"printf 'AW-%s\\n' " + marker[3:] + b"\r"
                if group.action("resize", (85 + i, 27)) and group.action("input", cmd):
                    self.started.add(i)
            if terminal:
                stream = self.tails[i] + terminal
                for j, marker in enumerate(self.markers):
                    if marker in stream:
                        if i != j:
                            self.crossed = True
                        else:
                            self.seen.add(i)
                self.tails[i] = stream[-64:]
            if frame:
                (self.after if self.resumed_at else self.first)[i] = True
            if self.ready_since is not None:
                for area, status in group.state.copy().items():
                    if (status in {"Retrying", "Disconnected", "Stopped"}
                            and self.prior.get((i, area)) != status):
                        self.drops += 1
                        self.errors[area] += 1
                    self.prior[i, area] = status
        ok = self.checks()
        if self.hidden_at is None and all(ok[k] for k in ("video", "ssh", "system", "logcat")):
            self.hidden_at = now
            for group in self.groups:
                group.set_view(visible=False)
        elif self.hidden_at and not self.resumed_at and now - self.hidden_at >= 3:
            if all(s.mirror is None and s.ssh_queue is not None for s in self.groups):
                self.resumed_at = now
                for group in self.groups:
                    group.set_view(visible=True)
        if self.ready_since is None and all(ok.values()):
            self.ready_since = now

    def checks(self):
        n = len(self.groups)
        return {
            "video": len(self.first) == n,
            "ssh": len(self.seen) == n and not self.crossed,
            "system": all(s.mail.counts["system"] >= 2 for s in self.groups),
            "logcat": all(s.mail.counts["log"] >= 1 for s in self.groups),
            "background_recovery": len(self.after) == n,
        }


def verify(destination: Path | None, seconds=10):
    if not 1 <= seconds <= 86400:
        raise ValueError("Invalid stability period")
    if destination is not None and (destination.exists() or destination.is_symlink()):
        raise ValueError("Refusing to overwrite a verification report")
    payload = installed()
    started = dt.datetime.now(dt.timezone.utc)
    ensure_server()
    local = LocalDevices()
    # Platform Tools can announce readiness before the first USB transport appears.
    for attempt in range(8):
        devices, _ = local.discover()
        selected = list(select_devices(devices).values())
        if len(selected) >= 2 or attempt == 7:
            break
        time.sleep(1)
    result = {"schema": 1, "version": __version__, "phones": min(2, len(selected)),
              "kind": "live-probe", "status": "pending", "seconds": 0,
              "started_utc": started.isoformat(), "payload": payload}
    if len(selected) < 2:
        publish(result, destination)
        return 2
    probe = Probe(selected[:2])
    probe.start()
    try:
        while True:
            probe.tick()
            if probe.crossed:
                break
            if probe.ready_since:
                elapsed = int(time.monotonic() - probe.ready_since)
                result["seconds"] = elapsed
                if elapsed >= seconds:
                    break
            elif time.monotonic() - probe.time > 100:
                break
            time.sleep(0.06)
        result["finished_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
        result["checks"] = probe.checks()
        result["unexpected_drops"] = probe.drops
        if not all(all(s.state.get(area) == "Live" for area in ("Screen", "SSH", "System", "Logcat"))
                   for s in probe.groups):
            result["unexpected_drops"] += 1
        result["connections"] = ["Wi-Fi" if s.phone.wifi else "USB" for s in probe.groups]
        result["status"] = ("passed" if all(result["checks"].values())
                            and result["seconds"] >= seconds and result["unexpected_drops"] == 0 else "failed")
    finally:
        probe.stop()
    publish(result, destination)
    return 0 if result["status"] == "passed" else 1
