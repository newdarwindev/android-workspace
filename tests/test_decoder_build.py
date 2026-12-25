"""Contract checks for the offline, LGPL-only decoder build recipe."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DECODER = ROOT / "packaging" / "decoder"
BUILD = DECODER / "build.sh"
SOURCE = DECODER / "awdecode.c"


class DecoderBuildTests(unittest.TestCase):
    def test_source_is_pinned_to_official_stable_tarball(self) -> None:
        build = BUILD.read_text()
        self.assertIn("ffmpeg-9.1.tar.xz", build)
        self.assertIn("https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz", build)
        self.assertIn("1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433", build)
        self.assertIn("sha256sum --check", build)

    def test_build_is_offline_lgpl_and_has_linux_windows_outputs(self) -> None:
        build = BUILD.read_text()
        for item in (
            'linux)', 'windows)', 'output_name=awdecode.so', 'output_name=awdecode.dll',
            '--disable-gpl', '--disable-nonfree', '--disable-version3',
            '--disable-everything', '--enable-decoder=h264', '--enable-parser=h264',
            '--enable-static', '--disable-shared', '--enable-pic', '--disable-network',
            '--disable-asm', '--disable-x86asm', '--disable-pthreads',
            'COPYING.LGPLv2.1', 'FFMPEG-CREDITS', 'build-metadata.txt',
        ):
            with self.subTest(item=item):
                self.assertIn(item, build)
        self.assertNotIn("curl ", build)
        self.assertNotIn("wget ", build)

    def test_windows_dependency_guard_rejects_non_system_imports(self) -> None:
        build = BUILD.read_text()
        self.assertIn("-Wl,-Bstatic -lwinpthread -Wl,-Bdynamic", build)
        self.assertIn("NOTICE-MINGW-W64.txt", build)
        self.assertIn('"$objdump" -p "$output/$output_name"', build)
        guard = build.split("    awk '", 1)[1].split("' \"$work/imports.txt\"", 1)[0]
        for imports, valid in [
            (["KERNEL32.dll", "msvcrt.dll", "bcrypt.dll"], True),
            (["KERNEL32.dll", "libwinpthread-1.dll"], False),
            (["kernel32.dll", "unrecognized.dll"], False),
            ([], False),
        ]:
            with self.subTest(imports=imports):
                result = subprocess.run(
                    ["awk", guard],
                    input="".join(f"    DLL Name: {name}\n" for name in imports),
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode == 0, valid, result.stderr)

    def test_abi_bounds_and_exports(self) -> None:
        source = SOURCE.read_text()
        for item in (
            "aw_open(void)", "aw_decode(void *opaque", "aw_close(void *opaque)",
            "AW_MAX_DIMENSION 4096", "AW_MAX_PIXELS 4200000U",
            "AW_MAX_PACKET_BYTES (16U * 1024U * 1024U)",
            "av_new_packet(packet, len)", "AV_CODEC_FLAG_LOW_DELAY",
            "thread_count = 1", "max_pixels = AW_MAX_PIXELS",
            "AV_PIX_FMT_RGB24", "SIZE_MAX / 3U",
        ):
            with self.subTest(item=item):
                self.assertIn(item, source)
        exports = (DECODER / "exports.map").read_text()
        self.assertIn("aw_open;", exports)
        self.assertIn("aw_decode;", exports)
        self.assertIn("aw_close;", exports)
        self.assertIn("local: *;", exports)

    def test_missing_cache_fails_without_network_or_output_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache = root / "cache"
            output = root / "output"
            cache.mkdir()
            output.mkdir()
            result = subprocess.run(
                ["bash", str(BUILD), "linux", str(cache), str(output)],
                check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing offline source cache", result.stderr)
            self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
