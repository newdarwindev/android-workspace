from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image, PngImagePlugin

from ci import contracts as c
from ci.gallery import GalleryError, prepare


def _image(path: Path, size: tuple[int, int], metadata: bool = False) -> None:
    width, height = size
    rows = []
    for y in range(height):
        color = bytes(((y * 17) % 256, (y * 37 + 31) % 256, (y * 71 + 73) % 256))
        rows.append(color * width)
    image = Image.frombytes("RGB", size, b"".join(rows))
    info = PngImagePlugin.PngInfo()
    if metadata:
        info.add_text("fixture-private-marker", "must be stripped")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, pnginfo=info if metadata else None)


def _capture_roots(root: Path) -> tuple[Path, Path]:
    linux, windows = root / "linux", root / "windows"
    for profile, scenarios in c.LINUX.items():
        folder = linux / profile
        size = tuple(int(value) for value in profile.split("/")[-1].split("x"))
        for scenario in scenarios:
            _image(folder / f"{scenario}.png", size, metadata=scenario == "grid")
    for profile in c.WINDOWS:
        folder = windows / profile
        size = tuple(int(value) for value in profile.split("-")[0].split("x"))
        for scenario in c.DASHBOARD:
            _image(folder / f"{scenario}.png", size)
    return linux, windows


class GalleryTests(unittest.TestCase):
    def test_normalizes_all_78_in_stable_order_and_strips_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            linux, windows = _capture_roots(root)
            result = prepare(linux, windows, root / "public")
            self.assertEqual(len(result["screenshots"]), 78)
            self.assertEqual(result["screenshots"][0]["platform"], "Bazzite Desktop")
            self.assertEqual(result["screenshots"][0]["scenario"], "grid")
            self.assertEqual(result["screenshots"][0]["width"], 1280)
            self.assertIsNone(result["screenshots"][0]["changed"])
            self.assertEqual(len(result["index"]), 78)
            self.assertEqual(result["sha256"], prepare(linux, windows, root / "public-2")["sha256"])
            with Image.open(root / "public" / result["screenshots"][0]["path"]) as normalized:
                normalized.load()
                self.assertNotIn("fixture-private-marker", normalized.info)
            self.assertTrue((root / "public" / "screenshots").is_dir())

    def test_comparison_marks_only_pixel_changes_against_normalized_gallery(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            linux, windows = _capture_roots(root)
            first = prepare(linux, windows, root / "first")
            old_page = root / "previous" / "releases" / "1.0.0"
            shutil.copytree(root / "first" / "screenshots", old_page / "gallery")
            target = linux / "dashboard" / "1280x800" / "grid.png"
            _image(target, (1280, 800))
            with Image.open(target) as image:
                image.putpixel((0, 0), (255, 0, 0))
                image.save(target)
            second = prepare(linux, windows, root / "second", old_page)
            changed = [record for record in second["screenshots"] if record["changed"]]
            self.assertEqual([record["scenario"] for record in changed], ["grid"])
            self.assertEqual(sum(record["changed"] is False for record in second["screenshots"]), 77)
            self.assertNotEqual(first["sha256"], second["sha256"])

    def test_rejects_incomplete_extra_and_symlinked_capture_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            linux, windows = _capture_roots(root)
            missing = linux / "dashboard" / "1280x800" / "grid.png"
            missing.unlink()
            with self.assertRaises(GalleryError):
                prepare(linux, windows, root / "missing")
            _image(missing, (1280, 800))
            extra = windows / c.WINDOWS[0] / "extra.png"
            _image(extra, (1366, 768))
            with self.assertRaises(GalleryError):
                prepare(linux, windows, root / "extra")
            extra.unlink()
            link = linux / "dashboard" / "1280x800" / "grid.png"
            real = link.with_name("real.png")
            link.rename(real)
            link.symlink_to(real)
            with self.assertRaises((GalleryError, ValueError)):
                prepare(linux, windows, root / "linked")


if __name__ == "__main__":
    unittest.main()
