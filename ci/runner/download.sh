#!/usr/bin/env bash
# Extract signed Ubuntu packages into a disposable image. Never run maintainer scripts.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
sha256sum /etc/passwd /etc/group > /opt/aw/accounts.sha256
rm -f /etc/apt/sources.list.d/git-core-*.sources
sed -i -e 's|http://|https://|g' -e 's/main universe restricted multiverse/main universe/' \
       -e 's/noble noble-updates noble-backports/noble noble-updates/' /etc/apt/sources.list.d/ubuntu.sources
printf 'Acquire::Retries "6";\nAcquire::Languages "none";\nAcquire::ForceIPv4 "true";\n' >/etc/apt/apt.conf.d/99aw
apt-get update -o APT::Update::Error-Mode=any
# Keep dependencies in the build layer even when a subsequent image layer needs a fix.
apt-get install -y --download-only --no-install-recommends \
    build-essential xz-utils bzip2 zstd file zip unzip openssh-client \
    gcc-mingw-w64-x86-64-posix nsis flatpak gh \
    python3-xlib python3-gi python3-gi-cairo python3-pil \
    gir1.2-vte-2.91 gir1.2-gtk-3.0 gir1.2-notify-0.7 \
    libgl1 libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 \
    libxcb-keysyms1 libxcb-image0 libxcb-render-util0 libxcb-xinerama0 \
    xvfb xauth dbus-daemon dbus-x11 xfwm4 xfconf xfce4-settings wmctrl tmux \
    imagemagick-6.q16 fonts-dejavu-core fonts-noto-color-emoji \
    libglib2.0-bin fontconfig x11-xkb-utils adwaita-icon-theme \
    gsettings-desktop-schemas hicolor-icon-theme shared-mime-info
