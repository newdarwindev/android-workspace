"""Validate private native Windows evidence before it enters a candidate."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import contracts as c


SCREENSHOT_EXPORT_PREFIX = "synthetic-screenshots-"
REPORT_NAME = "verification-status.json"
CHECKS = {
    "portable_archive": "passed",
    "version": "passed",
    "self_test": "passed",
    "synthetic_capture_1366x768": "passed",
    "synthetic_capture_1920x1080": "passed",
    "synthetic_capture_1920x1080_125": "passed",
    "synthetic_capture_1920x1080_150": "passed",
    "screenshot_export": "passed",
}
SCREENSHOT_PROFILES = {name: c.DASHBOARD for name in c.WINDOWS}


def _regular_directory(path: Path, message: str) -> None:
    c.require(path.is_dir() and not path.is_symlink(), message)


def _fresh_report(report: dict, candidate_created: dt.datetime) -> None:
    """Bind native evidence to a UTC timestamp emitted by the Windows host."""
    value = report.get("generated_utc")
    c.require(isinstance(value, str) and value.endswith("Z"),
              "Native report is missing a UTC generation timestamp")
    generated = c.timestamp(value)
    c.require(generated.utcoffset() == dt.timedelta(0), "Native report timestamp is not UTC")
    now = dt.datetime.now(dt.timezone.utc)
    c.require(generated >= candidate_created, "Native report predates this candidate")
    c.require(generated <= now + dt.timedelta(minutes=5), "Native report timestamp is in the future")


def _check_report_packages(report: dict, assets: Path, build: dict, version: str) -> None:
    expected_names = c.names(version)
    windows = {
        "windows-installer": expected_names["windows-installer"],
        "windows-portable": expected_names["windows-portable"],
    }
    packages = report.get("packages")
    c.require(isinstance(packages, dict), "Native package evidence is missing")
    required_fields = {
        "windows_installer_filename",
        "windows_portable_filename",
        "windows_installer_sha256",
        "windows_portable_sha256",
    }
    c.require(set(packages) == required_fields, "Unexpected native package evidence fields")
    installer = assets / windows["windows-installer"]
    portable = assets / windows["windows-portable"]
    for label, path, file_field, hash_field in (
        ("windows-installer", installer, "windows_installer_filename", "windows_installer_sha256"),
        ("windows-portable", portable, "windows_portable_filename", "windows_portable_sha256"),
    ):
        actual = c.digest(path)
        c.require(packages[file_field] == path.name, f"Native {label} filename differs")
        digest = packages[hash_field]
        c.require(isinstance(digest, str) and c.SHA256.fullmatch(digest), f"Invalid native {label} digest")
        c.require(digest == actual, f"Native {label} digest differs from candidate")
    c.require(build.get("artifacts") == expected_names, "Candidate artifact names differ")
    c.require(build.get("files") == [c.file_info(assets / name) for name in expected_names.values()],
              "Candidate package records differ")
    c.require(report.get("build_metadata_sha256") == c.digest(assets / "build.json"),
              "Native report refers to different build metadata")


def _check_screenshots(report: dict, screenshot_root: Path) -> None:
    _regular_directory(screenshot_root, "Native screenshot root is unsafe")
    expected_profiles = set(SCREENSHOT_PROFILES)
    c.require({path.name for path in screenshot_root.iterdir()} == expected_profiles,
              "Native screenshot profile inventory differs")
    actual = c.screenshot_index(screenshot_root, SCREENSHOT_PROFILES)
    reported = report.get("screenshots")
    c.require(isinstance(reported, dict) and set(reported) == expected_profiles,
              "Native screenshot report inventory differs")
    expected_names = set(actual)
    recorded = {}
    for profile in c.WINDOWS:
        result = reported[profile]
        c.require(isinstance(result, dict) and set(result) == {"attempts", "files"},
                  "Malformed native screenshot record")
        c.require(type(result["attempts"]) is int and result["attempts"] in (1, 2),
                  "Invalid native screenshot retry count")
        files = result["files"]
        c.require(isinstance(files, list) and len(files) == len(c.DASHBOARD),
                  "Native screenshot set is incomplete")
        for item in files:
            c.require(isinstance(item, dict) and set(item) == {"filename", "sha256", "size_bytes"},
                      "Malformed native screenshot digest record")
            name = item["filename"]
            c.require(isinstance(name, str) and name in expected_names and name.startswith(profile + "/"),
                      "Unsafe or unexpected native screenshot filename")
            c.require(name not in recorded, "Duplicate native screenshot filename")
            digest = item["sha256"]
            c.require(isinstance(digest, str) and c.SHA256.fullmatch(digest),
                      "Invalid native screenshot digest")
            file_path = screenshot_root / profile / Path(name).name
            c.safe_file(file_path, 24_000_000)
            c.require(type(item["size_bytes"]) is int and item["size_bytes"] == file_path.stat().st_size,
                      "Native screenshot size differs")
            c.require(digest == actual[name] == c.digest(file_path), "Native screenshot digest differs")
            recorded[name] = digest
    c.require(set(recorded) == expected_names, "Native screenshot report is incomplete")


def validate(folder: Path, assets: Path, build: dict) -> Path:
    """Return the verified screenshot root for an exact Windows candidate.

    The report's explicit UTC generation timestamp binds its age to the
    candidate build, so copying the evidence folder does not change freshness.
    """
    folder = Path(folder)
    assets = Path(assets)
    _regular_directory(folder, "Native evidence folder is unsafe")
    _regular_directory(assets, "Candidate asset folder is unsafe")
    c.require(isinstance(build, dict), "Expected parsed candidate metadata")
    version = build.get("version")
    revision = build.get("revision")
    c.check_ref(version, revision)
    c.require(build.get("schema") == 1 and build.get("repository") == c.REPOSITORY,
              "Candidate metadata is for another project or schema")
    created = c.timestamp(build.get("created"))

    asset_build = c.load(assets / "build.json")
    c.require(asset_build == build, "Parsed build metadata differs from candidate file")
    report_path = folder / REPORT_NAME
    report = c.load(report_path)

    expected_report_fields = {
        "schema_version", "status", "generated_utc", "version", "revision", "platform", "architecture",
        "build_metadata_sha256", "packages", "checks", "screenshots", "live_device_test",
        "network_test", "failure_code",
    }
    c.require(set(report) == expected_report_fields, "Unexpected native report fields")
    _fresh_report(report, created)

    screenshot_name = SCREENSHOT_EXPORT_PREFIX + version + "-" + revision
    screenshot_root = folder / screenshot_name
    c.require({path.name for path in folder.iterdir()} == {REPORT_NAME, screenshot_name},
              "Native evidence inventory differs")
    _regular_directory(screenshot_root, "Native screenshot root is unsafe")

    c.require(report.get("schema_version") == 1 and report.get("status") == "passed",
              "Native verification did not pass")
    c.require(report.get("version") == version and report.get("revision") == revision,
              "Native verification belongs to another candidate")
    c.require(report.get("platform") == "windows" and report.get("architecture") == "x86_64",
              "Native report is for another platform")
    c.require(report.get("failure_code") is None, "Native verification contains a failure")
    c.require(report.get("live_device_test") == "not_run" and report.get("network_test") == "not_run",
              "Synthetic native report must not claim live-device or network testing")
    checks = report.get("checks")
    c.require(isinstance(checks, dict), "Native test outcomes are missing")
    c.require(set(checks) == set(CHECKS) | {"per_user_install"},
              "Unexpected native test outcome fields")
    for key, expected in CHECKS.items():
        c.require(checks.get(key) == expected, f"Native check did not pass: {key}")
    c.require(checks.get("per_user_install") == "passed",
              "Native fresh per-user installation check did not pass")

    signature = build.get("windows_signature")
    c.require(signature in ("unsigned", "signed"), "Windows signing status is missing")
    _check_report_packages(report, assets, build, version)
    _check_screenshots(report, screenshot_root)
    return screenshot_root
