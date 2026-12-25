"""Normalize trusted synthetic captures into a public, reviewable release gallery."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import contracts as c


SCENARIOS = {
    "grid": "A tiled overview of synthetic screen previews and their terminal areas.",
    "panes": "A terminal-focused view with selectable support panes.",
    "idle": "An empty workspace ready for a device to connect.",
    "single": "One synthetic screen beside its companion terminal.",
    "mixed": "Portrait and landscape synthetic screens arranged together.",
    "zoom": "An expanded screen view with its terminal tools.",
    "paused": "A paused mirror with the terminal using the available space.",
    "wireless": "A synthetic wireless connection state in the workspace toolbar.",
    "two-phones": "Two fictional device panels arranged with their terminal controls.",
    "all-disconnected": "The workspace returns to an empty state after disconnects.",
    "identity-order-restored": "Returning fictional devices keep their saved tile order.",
    "idle-waiting": "An unapproved device remains in a waiting state beside an empty workspace.",
    "one-phone": "One fictional device is shown with its terminal controls.",
    "paused-mirror": "A paused mirror leaves more room for its terminal pane.",
    "reordered-reconnect": "Reconnected fictional devices return in a different tile order.",
    "system-pane-selected": "A system pane is selected alongside the synthetic screen.",
    "three-phones-unauthorized": "Three fictional devices and one waiting state share the workspace.",
    "unauthorized-waiting": "A device waiting for approval is shown without a live screen.",
    "wifi-handoff": "A synthetic connection changes from USB to wireless.",
}

CAPTIONS = {
    "grid": "Tiled screen overview",
    "panes": "Terminal pane selection",
    "idle": "Waiting workspace",
    "single": "Single screen layout",
    "mixed": "Mixed orientation layout",
    "zoom": "Expanded screen view",
    "paused": "Paused mirror layout",
    "wireless": "Wireless connection state",
    "two-phones": "Two screen workspace",
    "all-disconnected": "Disconnected workspace",
    "identity-order-restored": "Saved tile order restored",
    "idle-waiting": "Waiting for device approval",
    "one-phone": "Single screen connected",
    "paused-mirror": "Paused screen and terminal",
    "reordered-reconnect": "Reconnected screen order",
    "system-pane-selected": "System pane selected",
    "three-phones-unauthorized": "Three screens and a waiting state",
    "unauthorized-waiting": "Unapproved device waiting state",
    "wifi-handoff": "USB to wireless handoff",
}

PLATFORM_LABELS = {
    "dashboard/1280x800": "Bazzite Desktop",
    "dashboard/1366x768": "Cross-platform",
    "dashboard/1920x1080": "Cross-platform",
    "xfce/1920x1080": "Linux XFCE",
    "xfce/3028x998": "Linux XFCE",
}


class GalleryError(ValueError):
    """Raised when synthetic capture input is incomplete or unsafe."""


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise GalleryError(message)


def _safe_root(path: Path, label: str) -> Path:
    _require(not path.is_symlink() and path.is_dir(), f"{label} must be a real directory")
    return path.resolve(strict=True)


def _scenario_order(names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(names, key=lambda name: name != "grid"))


def _expected_files(linux: Path, windows: Path) -> list[tuple[Path, str, str, str, int, int]]:
    expected: list[tuple[Path, str, str, str, int, int]] = []
    linux_root = _safe_root(linux, "Linux gallery")
    windows_root = _safe_root(windows, "Windows gallery")
    linux_profiles = {"dashboard": set(), "xfce": set()}
    for profile, scenarios in c.LINUX.items():
        kind, size = profile.split("/", 1)
        _require(kind in linux_profiles, "Unknown Linux screenshot profile")
        linux_profiles[kind].add(size)
        directory = linux_root / kind / size
        _require(not directory.is_symlink() and directory.is_dir(), f"Missing synthetic profile {profile}")
        required = {scenario + ".png" for scenario in scenarios}
        _require({child.name for child in directory.iterdir()} == required, f"Synthetic image inventory differs for {profile}")
        width, height = (int(part) for part in size.split("x"))
        platform = PLATFORM_LABELS[profile]
        for scenario in _scenario_order(scenarios):
            expected.append((directory / f"{scenario}.png", platform, scenario, size, width, height))
    _require({path.name for path in linux_root.iterdir()} == {"dashboard", "xfce"}, "Linux gallery root has unexpected profiles")
    _require(linux_profiles["dashboard"] == {"1280x800", "1366x768", "1920x1080"}
             and linux_profiles["xfce"] == {"1920x1080", "3028x998"}, "Linux profile contract is incomplete")

    _require({path.name for path in windows_root.iterdir()} == set(c.WINDOWS), "Windows gallery root has unexpected profiles")
    for profile in c.WINDOWS:
        directory = windows_root / profile
        _require(not directory.is_symlink() and directory.is_dir(), f"Missing Windows synthetic profile {profile}")
        required = {scenario + ".png" for scenario in c.DASHBOARD}
        _require({child.name for child in directory.iterdir()} == required, f"Synthetic image inventory differs for Windows {profile}")
        size = profile.split("-", 1)[0]
        width, height = (int(part) for part in size.split("x"))
        for scenario in _scenario_order(c.DASHBOARD):
            expected.append((directory / f"{scenario}.png", "Windows", scenario, profile, width, height))

    _require(len(expected) == 78, "The synthetic gallery matrix must contain exactly 78 images")
    return expected


def _public_name(platform: str, profile: str, scenario: str) -> str:
    if platform == "Bazzite Desktop":
        prefix = "bazzite"
    elif platform == "Linux XFCE":
        prefix = "linux-xfce"
    elif platform == "Windows":
        prefix = "windows"
    else:
        prefix = "desktop"
    return f"{prefix}-{profile}-{scenario}.png"


def _annotation(platform: str, profile: str, scenario: str, width: int, height: int) -> dict[str, str]:
    meaning = SCENARIOS[scenario]
    caption = f"{platform} · {width} × {height} · {CAPTIONS[scenario]}"
    alt = f"Synthetic {platform} capture at {width} by {height} pixels. {meaning}"
    if profile.endswith("-125"):
        caption += " · 125% scaling"
        alt += " The desktop scaling setting is 125 percent."
    elif profile.endswith("-150"):
        caption += " · 150% scaling"
        alt += " The desktop scaling setting is 150 percent."
    return {"caption": caption, "alt": alt}


def _normalized_png(source: Path, destination: Path, profile: str) -> tuple[int, int]:
    try:
        image = c.inspect_png(source, profile)
        # Re-open to preserve alpha when present, but never pass through EXIF,
        # ICC, text, timestamps, or other ancillary chunks.
        from PIL import Image
        with Image.open(source) as original:
            original.load()
            has_alpha = "A" in original.getbands() or "transparency" in original.info
            clean = original.convert("RGBA" if has_alpha else "RGB")
            clean.save(destination, format="PNG", optimize=True, compress_level=9)
        image.close()
        checked = c.inspect_png(destination, profile)
        checked.close()
        return tuple(int(part) for part in profile.split("-")[0].split("x"))
    except (OSError, ValueError) as exc:
        raise GalleryError(f"Cannot decode and normalize synthetic screenshot: {source.name}") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _previous_hashes(previous: Path | None, expected: list[tuple[Path, str, str, str, int, int]]) -> dict[str, str] | None:
    if previous is None:
        return None
    page = _safe_root(previous, "Previous release page")
    gallery = page / "gallery"
    _require(not gallery.is_symlink() and gallery.is_dir(), "Previous release has no normalized gallery")
    names = {_public_name(platform, profile, scenario) for _, platform, scenario, profile, _, _ in expected}
    _require({child.name for child in gallery.iterdir()} == names, "Previous gallery inventory differs from the 78-image matrix")
    result = {}
    profiles = {_public_name(platform, profile, scenario): profile
                for _, platform, scenario, profile, _, _ in expected}
    for name in sorted(names):
        path = gallery / name
        _require(not path.is_symlink() and path.is_file(), "Previous gallery contains an unsafe path")
        try:
            checked = c.inspect_png(path, profiles[name])
            checked.close()
        except (OSError, ValueError) as exc:
            raise GalleryError("Previous gallery contains an invalid normalized screenshot") from exc
        result[name] = _sha256(path)
    return result


def _review_digest(records: list[dict], index: dict[str, str]) -> str:
    payload = {"index": index, "screenshots": records}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def prepare(linux: Path, windows: Path, destination: Path, previous: Path | None = None) -> dict:
    """Re-encode all 78 contract screenshots and produce public annotations.

    `previous` is a version page directory (for example
    `previous/releases/1.0.0`) whose normalized files are in `gallery/`.
    The returned review hash covers a canonical JSON list of the public file
    names, SHA-256 of each normalized PNG's exact bytes, annotations, dimensions,
    and comparison flags. The image byte hashes bind the full normalized bytes.
    """
    linux_root = _safe_root(linux, "Linux gallery")
    windows_root = _safe_root(windows, "Windows gallery")
    output = Path(destination)
    _require(not output.is_symlink(), "Gallery destination must not be a symlink")
    if output.exists():
        _require(output.is_dir() and not any(output.iterdir()), "Gallery destination must be new or empty")
    else:
        output.mkdir(parents=True, mode=0o700)
    screenshot_dir = output / "screenshots"
    _require(not screenshot_dir.exists() and not screenshot_dir.is_symlink(), "Gallery screenshot destination already exists")
    screenshot_dir.mkdir(mode=0o755)

    expected = _expected_files(linux_root, windows_root)
    public_names = {_public_name(platform, profile, scenario) for _, platform, scenario, profile, _, _ in expected}
    _require(len(public_names) == 78, "Public screenshot names collide")
    previous_hashes = _previous_hashes(previous, expected)
    records: list[dict] = []
    index: dict[str, str] = {}
    for source, platform, scenario, profile, width, height in expected:
        filename = _public_name(platform, profile, scenario)
        relative = f"screenshots/{filename}"
        target = screenshot_dir / filename
        decoded_width, decoded_height = _normalized_png(source, target, profile)
        _require((decoded_width, decoded_height) == (width, height), "Normalized image dimensions changed")
        digest = _sha256(target)
        changed = None if previous_hashes is None else previous_hashes[filename] != digest
        annotation = _annotation(platform, profile, scenario, width, height)
        records.append({
            "path": relative,
            "platform": platform,
            "scenario": scenario,
            "caption": annotation["caption"],
            "alt": annotation["alt"],
            "width": width,
            "height": height,
            "changed": changed,
        })
        index[relative] = digest

    ordered_index = {name: index[name] for name in sorted(index)}
    review_sha256 = _review_digest(records, ordered_index)
    return {"screenshots": records, "sha256": review_sha256, "index": ordered_index}
