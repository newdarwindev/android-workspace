#!/usr/bin/env bash
set -euo pipefail

readonly VERSION=9.1
readonly ARCHIVE=ffmpeg-9.1.tar.xz
readonly URL=https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz
readonly SHA256=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
readonly RELEASE_EPOCH=1795132800
readonly HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

usage() {
    echo "usage: $0 linux|windows CACHE OUTPUT" >&2
    exit 2
}

[[ $# -eq 3 ]] || usage
target=$1
cache=$2
output=$3
case "$target" in
    linux)
        output_name=awdecode.so
        target_os=linux
        cc=${CC:-cc}
        ar=${AR:-ar}
        ranlib=${RANLIB:-ranlib}
        nm=${NM:-nm}
        ;;
    windows)
        output_name=awdecode.dll
        target_os=mingw32
        cc=${MINGW_CC:-x86_64-w64-mingw32-gcc}
        ar=${MINGW_AR:-x86_64-w64-mingw32-ar}
        ranlib=${MINGW_RANLIB:-x86_64-w64-mingw32-ranlib}
        nm=${MINGW_NM:-x86_64-w64-mingw32-nm}
        objdump=${MINGW_OBJDUMP:-x86_64-w64-mingw32-objdump}
        notices=${MINGW_COPYRIGHT:-/usr/share/doc/mingw-w64-x86-64-dev/copyright}
        command -v "$objdump" >/dev/null || { echo "missing Windows objdump" >&2; exit 1; }
        test -s "$notices" || { echo "missing MinGW-w64 notices" >&2; exit 1; }
        ;;
    *) usage ;;
esac

cache=$(cd -- "$cache" && pwd -P)
mkdir -p -- "$output"
output=$(cd -- "$output" && pwd -P)
if [[ -n "$(find "$output" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
    echo "output directory must be empty: $output" >&2
    exit 2
fi
archive="$cache/$ARCHIVE"
if [[ ! -f "$archive" ]]; then
    echo "missing offline source cache: $archive" >&2
    exit 1
fi
if ! command -v sha256sum >/dev/null 2>&1; then
    echo "sha256sum is required to verify the cached source" >&2
    exit 1
fi
printf '%s  %s\n' "$SHA256" "$archive" | sha256sum --check --status || {
    echo "FFmpeg source checksum mismatch: $archive" >&2
    exit 1
}

for tool in "$cc" "$ar" "$ranlib" "$nm" make tar xz; do
    command -v "$tool" >/dev/null 2>&1 || { echo "missing build tool: $tool" >&2; exit 1; }
done

work=$(mktemp -d "${TMPDIR:-/tmp}/awdecode.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT HUP INT TERM
tar -xJf "$archive" -C "$work"
src="$work/ffmpeg-${VERSION}"
[[ -x "$src/configure" ]] || { echo "unexpected source archive layout" >&2; exit 1; }

export SOURCE_DATE_EPOCH=$RELEASE_EPOCH
export LC_ALL=C
export TZ=UTC
export ARFLAGS=crD
export ZERO_AR_DATE=1
configure=(
    "$src/configure"
    --prefix=/usr
    --arch=x86_64
    --target-os="$target_os"
    --cc="$cc" --ar="$ar" --ranlib="$ranlib" --nm="$nm"
    --disable-everything --disable-avdevice --disable-avfilter --disable-avformat --disable-swresample
    --enable-avcodec --enable-avutil --enable-swscale
    --enable-decoder=h264 --enable-parser=h264
    --enable-static --disable-shared --enable-pic
    --disable-programs --disable-doc --disable-debug
    --disable-autodetect --disable-network
    --disable-gpl --disable-nonfree --disable-version3
    --disable-asm --disable-x86asm
    --disable-pthreads --disable-w32threads
)
if [[ "$target" == windows ]]; then
    configure+=(--enable-cross-compile --cross-prefix=x86_64-w64-mingw32-)
fi

configure[0]=./configure
(cd "$src" && "${configure[@]}")
for forbidden in GPL VERSION3 NONFREE; do
    if grep -Eq "^#define CONFIG_${forbidden} 1$" "$src/config.h"; then
        echo "FFmpeg configuration unexpectedly enables ${forbidden}" >&2
        exit 1
    fi
done
grep -Fx '#define CONFIG_H264_DECODER 1' "$src/config_components.h" >/dev/null || {
    echo "FFmpeg H.264 decoder was not enabled" >&2
    exit 1
}
make -C "$src" -j"${JOBS:-2}"

include_flags=(-I"$src")
source_flags=(-std=c11 -O2 -fPIC -fvisibility=hidden -ffile-prefix-map="$src"=/usr/src/ffmpeg)
archives=("$src/libavcodec/libavcodec.a" "$src/libswscale/libswscale.a" "$src/libavutil/libavutil.a")
for built_archive in "${archives[@]}"; do
    [[ -f "$built_archive" ]] || { echo "missing selected FFmpeg archive: $built_archive" >&2; exit 1; }
done

extra_archives=""
if [[ "$target" == linux ]]; then
    "$cc" "${source_flags[@]}" "${include_flags[@]}" -shared \
        -Wl,--version-script="$HERE/exports.map" -Wl,--exclude-libs,ALL -Wl,--build-id=none \
        -o "$output/$output_name" "$HERE/awdecode.c" \
        "${archives[@]}" -lm
else
    "$cc" "${source_flags[@]}" "${include_flags[@]}" -shared \
        -Wl,--exclude-all-symbols -Wl,--build-id=none \
        -o "$output/$output_name" "$HERE/awdecode.c" \
        "${archives[@]}" -lm -lbcrypt -static-libgcc -Wl,-Bstatic -lwinpthread -Wl,-Bdynamic
    extra_archives=",libwinpthread.a"
    # MinGW's POSIX compiler can pull in clock_gettime and nanosleep even
    # with all threaded decoding disabled. Keep the DLL self-contained.
    "$objdump" -p "$output/$output_name" > "$work/imports.txt"
    awk '
        /DLL Name:/ {
            name = tolower($NF)
            if (name !~ /^(bcrypt|kernel32|msvcrt)\.dll$/) {
                print "Unexpected Windows decoder dependency: " name > "/dev/stderr"
                bad = 1
            }
            if (name == "kernel32.dll") kernel = 1
        }
        END { exit (bad || !kernel) }
    ' "$work/imports.txt"
    install -m 0644 "$notices" "$output/NOTICE-MINGW-W64.txt"
fi

install -m 0644 "$src/COPYING.LGPLv2.1" "$output/COPYING.LGPLv2.1"
install -m 0644 "$src/LICENSE.md" "$output/FFMPEG-LICENSE.md"
install -m 0644 "$src/CREDITS" "$output/FFMPEG-CREDITS"
cat >"$output/NOTICE.txt" <<'NOTICE'
This decoder contains FFmpeg 9.1 components from the FFmpeg project
(https://ffmpeg.org/), Copyright (c) the FFmpeg developers and other
copyright holders listed in FFMPEG-CREDITS. It is configured with LGPL
components only. See COPYING.LGPLv2.1 and FFMPEG-LICENSE.md.

The FFmpeg components are statically linked into the separately replaceable
awdecode shared library. Provide the exact corresponding FFmpeg source archive,
this wrapper source, configure/build instructions, and changes (if any) as a
separate corresponding-source release asset. A recipient may replace or relink
the library; see the LGPL text for the applicable terms.
NOTICE

wrapper_sha=$(sha256sum "$HERE/awdecode.c" | cut -d ' ' -f 1)
library_sha=$(sha256sum "$output/$output_name" | cut -d ' ' -f 1)
compiler_version=$("$cc" --version | sed -n '1p')
archiver_version=$("$ar" --version | sed -n '1p')
cat >"$output/build-metadata.txt" <<METADATA
component=awdecode
ffmpeg_version=$VERSION
source_url=$URL
source_archive=$ARCHIVE
source_sha256=$SHA256
target=$target
architecture=x86_64
compiler=$cc
compiler_version=$compiler_version
archiver=$ar
archiver_version=$archiver_version
configure_arguments=${configure[*]}
compile_flags=-std=c11 -O2 -fPIC -fvisibility=hidden -ffile-prefix-map=SOURCE=/usr/src/ffmpeg
link_archives=libavcodec.a,libswscale.a,libavutil.a$extra_archives
wrapper_source_sha256=$wrapper_sha
library_sha256=$library_sha
source_date_epoch=$RELEASE_EPOCH
METADATA
