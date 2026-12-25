"""Private acceptance records. Only the four approved summary fields reach Pages."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
from pathlib import Path

from . import contracts as c
from .contracts import require

SKEW = dt.timedelta(minutes=5)
BACKENDS = {"bazzite": {"wayland", "wayland-egl"}, "windows": {"windows"}, "xfce": {"xcb"}}
SCENARIO = "USB, paired Wi-Fi, reconnect, isolated input, terminal and display recovery"


def clock():
    return dt.datetime.now(dt.timezone.utc)


def required(platform):
    return c.ATTENDED | c.EXTRA[platform]


def platform_id(platform):
    return "windows" if platform == "windows" else "linux"


def verify_payload(data, build, platform):
    target = platform_id(platform)
    payload = data.get("payload")
    require(isinstance(payload, dict)
            and set(payload) == {"revision", "manifest_sha256", "target", "files_checked"}
            and payload["target"] == target
            and payload["revision"] == build["revision"]
            and payload["manifest_sha256"] == build["payload_manifests"][target]
            and type(payload["files_checked"]) is int and payload["files_checked"] >= 1,
            "The installed files do not match this build")


def verify_measurements(folder, build, platform):
    require(folder.is_dir() and not folder.is_symlink(), "Missing platform evidence")
    probe = c.load(folder / "stability.json", 8192)
    ui = c.load(folder / "desktop.json", 8192)
    common = {"schema", "version", "kind", "status", "payload", "started_utc"}
    require(set(probe) == common | {"phones", "seconds", "finished_utc", "checks",
                                    "connections", "unexpected_drops"}
            and set(ui) == common | {"backend", "lock_monitor"}, "Unexpected test evidence fields")
    now = clock()
    created = c.timestamp(build["created"])
    for item, kind in ((probe, "live-probe"), (ui, "desktop")):
        require(item["schema"] == 1 and item["version"] == build["version"]
                and item["kind"] == kind and item["status"] == "passed",
                "A live or native desktop check has not passed")
        require(created <= c.timestamp(item["started_utc"]) <= now + SKEW,
                "Test began outside this candidate's validation window")
        verify_payload(item, build, platform)
    start, end = c.timestamp(probe["started_utc"]), c.timestamp(probe["finished_utc"])
    require(type(probe["seconds"]) is int and 1800 <= probe["seconds"] <= 86400
            and end <= now + SKEW and (end - start).total_seconds() >= probe["seconds"] - 1,
            "Incomplete stability period")
    require(type(probe["phones"]) is int and probe["phones"] >= 2
            and probe["connections"] == ["USB"] * probe["phones"], "Two USB phones are required")
    require(type(probe["unexpected_drops"]) is int and probe["unexpected_drops"] == 0,
            "Unexpected connection losses")
    require(isinstance(probe["checks"], dict) and set(probe["checks"]) == c.PROBE
            and all(v is True for v in probe["checks"].values()), "Not all live checks passed")
    require(ui["backend"] in BACKENDS[platform]
            and type(ui["lock_monitor"]) is bool and (platform == "xfce" or ui["lock_monitor"]),
            "Native desktop backend or lock observer unavailable")
    return probe, ui


def record(folder, assets, build, platform, passed, package_hash, os_version):
    """Called only after the named attended observations have actually passed."""
    require(platform in c.PLATFORMS, "Unknown platform")
    _, fmt, expected_os = c.PLATFORMS[platform]
    require(os_version == expected_os, "OS differs from this version's tested target")
    require(set(passed) == required(platform) and len(passed) == len(set(passed)),
            "Attended checklist is incomplete or contains unknown checks")
    require(package_hash == c.digest(assets / build["artifacts"][fmt]), "Installed package digest differs")
    verify_measurements(folder, build, platform)
    record = {"schema": 1, "version": build["version"], "revision": build["revision"],
              "run_id": build["run_id"], "build_sha256": c.digest(assets / "build.json"),
              "platform": platform, "os": os_version, "package_sha256": package_hash,
              "verified_utc": c.utc(), "passed": sorted(passed),
              "reports": {name: c.digest(folder / name) for name in ("stability.json", "desktop.json")}}
    c.save(folder / "attended.json", record)
    return record


def validate(folder, assets, build):
    require(not folder.is_symlink() and folder.is_dir()
            and {p.name for p in folder.iterdir()} == set(c.PLATFORMS),
            "Expected live evidence from all three operating systems")
    last = c.timestamp(build["created"])
    summaries = []
    evidence = {}
    for platform, (label, fmt, version) in c.PLATFORMS.items():
        root = folder / platform
        probe, ui = verify_measurements(root, build, platform)
        require({p.name for p in root.iterdir()} == {"stability.json", "desktop.json", "attended.json"},
                "Unexpected live evidence file")
        proof = c.load(root / "attended.json", 16384)
        completed = c.timestamp(proof.get("verified_utc"))
        require(c.timestamp(probe["started_utc"]) >= last - SKEW
                and completed >= max(c.timestamp(probe["finished_utc"]), c.timestamp(ui["started_utc"])) - SKEW
                and last <= completed <= clock() + SKEW, "Live acceptance is stale or out of pilot order")
        last = completed
        expected = {"schema": 1, "version": build["version"], "revision": build["revision"],
                    "run_id": build["run_id"], "platform": platform, "os": version,
                    "build_sha256": c.digest(assets / "build.json"), "verified_utc": proof["verified_utc"],
                    "package_sha256": c.digest(assets / build["artifacts"][fmt]),
                    "passed": sorted(required(platform)),
                    "reports": {name: c.digest(root / name) for name in ("stability.json", "desktop.json")}}
        require(proof == expected, "Missing, changed or incomplete attended evidence")
        evidence[platform] = c.digest(root / "attended.json")
        summaries.append({"platform": label, "phones": probe["phones"], "scenario": SCENARIO, "passed": True})
    return summaries, hashlib.sha256(c.json_bytes(evidence)).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=c.PLATFORMS)
    parser.add_argument("--list", action="store_true", help="show this platform's required observations")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--version")
    parser.add_argument("--revision")
    parser.add_argument("--os-version")
    parser.add_argument("--package-sha256")
    parser.add_argument("--passed", action="append", default=[], help="repeat once per observed check")
    options = parser.parse_args()
    if options.list:
        print(c.PLATFORMS[options.platform][2])
        print("\n".join(sorted(required(options.platform))))
        return
    if not all((options.root, options.version, options.revision, options.os_version, options.package_sha256)):
        parser.error("The private root, version, revision, tested OS and measured package hash are required")
    assets = options.root / "candidate/assets"
    build = c.verify_candidate(assets, options.version, options.revision)
    record(options.root / "live" / options.platform, assets, build, options.platform,
           options.passed, options.package_sha256, options.os_version)


if __name__ == "__main__":
    main()
