"""Small, strict contracts shared by candidate, acceptance and promotion."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

REPOSITORY = "newdarwindev/android-workspace"
OWNER = 329000935
ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}(?:-preview\.[1-9][0-9]{0,4})?")
COMMIT = re.compile("[0-9a-f]{40}")
SHA256 = re.compile("[0-9a-f]{64}")
PACKAGES = {
    "linux-deb": "linux-x86_64.deb",
    "linux-flatpak": "linux-x86_64.flatpak",
    "linux-portable": "linux-x86_64.tar.gz",
    "windows-installer": "windows-x86_64-setup.exe",
    "windows-portable": "windows-x86_64.zip",
}
PLATFORMS = {
    "bazzite": ("Bazzite Desktop", "linux-flatpak", "Bazzite 45 Desktop Mode"),
    "windows": ("Windows", "windows-installer", "Windows 11 Pro build 26300"),
    "xfce": ("Linux XFCE", "linux-deb", "Kali 2026.3 XFCE"),
}
SUPPLEMENTAL = ("build.json", "components.json", "decoder-source.tar.gz")
DASHBOARD = ("grid", "panes", "idle", "single", "mixed", "zoom", "paused", "wireless")
XFCE = ("two-phones", "all-disconnected", "identity-order-restored", "idle-waiting",
        "one-phone", "paused-mirror", "reordered-reconnect", "system-pane-selected",
        "three-phones-unauthorized", "unauthorized-waiting", "wifi-handoff")
WINDOWS = ("1366x768", "1920x1080", "1920x1080-125", "1920x1080-150")
LINUX = {"dashboard/1280x800": DASHBOARD, "dashboard/1366x768": DASHBOARD,
         "dashboard/1920x1080": DASHBOARD,
         "xfce/1920x1080": XFCE, "xfce/3028x998": XFCE}
PROBE = {"video", "ssh", "system", "logcat", "background_recovery"}
ATTENDED = {"two_physical_devices", "usb", "paired_wifi", "unplug", "reconnect",
            "usb_return", "identity_continuity", "isolated_input", "touch_target",
            "disposable_text", "rotation", "terminal_continuity", "pane_selection",
            "pause_resume", "relaunch", "lock_recovery", "clean_install", "upgrade"}
EXTRA = {"bazzite": {"persistent_workspace", "touch_keyboard", "zoom", "gaming_mode_unchanged"},
         "windows": {"interactive_desktop", "portable_profile", "monitor_restore"},
         "xfce": {"display_handoff", "existing_commands", "shell_alias", "terminal_jobs_preserved"}}


def require(value, message):
    if not value:
        raise ValueError(message)


def check_ref(version, revision):
    require(isinstance(version, str) and VERSION.fullmatch(version), "Expected a stable or preview version without v")
    require(isinstance(revision, str) and COMMIT.fullmatch(revision), "Expected a full Git commit")
    require(all(int(i) <= 65535 for i in version.replace("-preview.", ".").split(".")), "Version does not fit Windows fields")


def is_preview(version):
    require(VERSION.fullmatch(version), "Invalid version")
    return "-preview." in version


def order(version):
    require(VERSION.fullmatch(version), "Invalid version")
    base, _, number = version.partition("-preview.")
    return (*map(int, base.split(".")), int(not number), int(number or 0))


def names(version):
    require(VERSION.fullmatch(version), "Invalid version")
    return {key: f"android-workspace-{version}-{suffix}" for key, suffix in PACKAGES.items()}


def safe_file(path, limit=1_000_000_000):
    require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= limit,
            "Expected a bounded regular file")
    return path


def digest(path):
    with safe_file(path).open("rb") as stream:
        h = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
        return h.hexdigest()


def file_info(path):
    return {"name": path.name, "sha256": digest(path), "size": path.stat().st_size}


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def save(path, value):
    with path.open("xb") as out:
        out.write(json_bytes(value))


def load(path, maximum=4_000_000):
    def unique(items):
        result = dict(items)
        require(len(result) == len(items), "Ambiguous JSON object")
        return result
    data = json.loads(safe_file(path, maximum).read_text("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(data, dict), "Expected an object")
    return data


def utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def timestamp(value):
    require(isinstance(value, str), "Missing timestamp")
    when = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(when.tzinfo is not None, "Timestamps must include an offset")
    return when


def checksum_text(folder, assets):
    return "".join(f"{digest(folder / name)}  {name}\n" for name in sorted(assets))


def verify_candidate(folder, version, revision, *, allow_local=False):
    check_ref(version, revision)
    build = load(folder / "build.json")
    packages = names(version)
    require(build.get("schema") == 1 and build.get("version") == version
            and build.get("revision") == revision and build.get("artifacts") == packages,
            "Candidate version, revision or artifact names differ")
    require(build.get("repository") == REPOSITORY, "Wrong project")
    if not allow_local:
        require(build.get("event") == "workflow_dispatch" and type(build.get("run_id")) is int
                and build["run_id"] > 0 and build.get("actor_id") == OWNER,
                "An owner-dispatched candidate is required")
    timestamp(build.get("created"))
    expected = set(packages.values()) | set(SUPPLEMENTAL)
    require(not folder.is_symlink() and {p.name for p in folder.iterdir()} == expected | {"SHA256SUMS"},
            "The release asset inventory must be exact")
    require(safe_file(folder / "SHA256SUMS", 8192).read_text("ascii") == checksum_text(folder, expected),
            "A candidate file changed")
    require(build.get("files") == [file_info(folder / p) for p in packages.values()],
            "The five package hashes or sizes changed")
    for extra in ("components.json", "decoder-source.tar.gz"):
        require(build["additional"].get(extra) == digest(folder / extra), "Changed component evidence")
    return build


def inspect_png(path, profile):
    """Decode the whole file, check dimensions and reject blank or animated captures."""
    from PIL import Image
    expected = tuple(int(n) for n in profile.split("-")[0].split("x"))
    with Image.open(safe_file(path, 24_000_000)) as png:
        require(png.format == "PNG" and png.size == expected and getattr(png, "n_frames", 1) == 1,
                "Incorrect image format or dimensions")
        png.verify()
    with Image.open(path) as png:
        png.load()
        im = png.convert("RGB")
        low, high = im.convert("L").getextrema()
        require(high - low >= 32 and im.getcolors(25) is None, "Empty or unreadable screenshot")
        return im


def screenshot_index(folder, profiles):
    result = {}
    for name, scenarios in profiles.items():
        sub = folder / name
        require(not sub.is_symlink() and not sub.parent.is_symlink(), "Unsafe screenshot folder")
        require({p.name for p in sub.iterdir()} == {s + ".png" for s in scenarios},
                "Synthetic screenshot set incomplete or unexpected")
        for scenario in scenarios:
            path = sub / (scenario + ".png")
            inspect_png(path, sub.name)
            result[path.relative_to(folder).as_posix()] = digest(path)
    return result
