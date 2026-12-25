# Replaceable H.264 decoder

`build.sh linux CACHE OUTPUT` creates `awdecode.so`; `build.sh windows CACHE
OUTPUT` cross-builds `awdecode.dll` for x86-64 MinGW. The script is offline: put
the official `ffmpeg-9.1.tar.xz` release archive in `CACHE`. It checks the pinned
SHA-256 before extraction and refuses a non-empty output directory. Required
tools are a C compiler, GNU make, tar, xz and binutils; Windows additionally
needs MinGW-w64's x86-64 POSIX compiler, binutils, static winpthreads library
and copyright notices. On Ubuntu these are provided with
`gcc-mingw-w64-x86-64-posix` and `mingw-w64-x86-64-dev`. Set
`MINGW_COPYRIGHT` if the toolchain's notices are installed elsewhere.
The Windows build links the clock helpers statically and checks the DLL
imports with `objdump`. Only bcrypt, kernel32 and msvcrt may be imported.
NASM is not used.

The build selects only FFmpeg's H.264 decoder/parser, `libavcodec`, `libavutil`
and `libswscale`; GPL, version 3, nonfree, programs, networking, automatic
feature detection, assembly and threaded decode are disabled. FFmpeg's static
archives are linked into one replaceable shared library. Its exported ABI is
limited to `aw_open`, `aw_decode` and `aw_close`.

`aw_decode` accepts one Annex-B H.264 access unit at a time. The caller prefixes
SPS/PPS to keyframes and supplies at least `width * height * 3` bytes of output
capacity. Success returns 1 and writes contiguous RGB24 pixels and dimensions;
0 means no frame is ready, and a negative value means invalid input, resource
failure or decode/conversion error. Dimensions are bounded to 4096 each and
4,200,000 pixels total. Input packets are limited to 16 MiB.

Each output directory contains the library, complete LGPLv2.1 text, FFmpeg's
license and credits files, a notice, and build metadata including source and
binary hashes. Because FFmpeg is statically linked into the separately
replaceable library, a release should provide the exact source tarball,
`awdecode.c`, build script and build instructions as a separate corresponding-
source asset, together with any modifications. Keep the library replaceable and
follow the included LGPL terms.
