#!/usr/bin/env bash
set -euo pipefail
/usr/sbin/ldconfig
ln -sf /usr/bin/gcc /usr/bin/cc
ln -sf /usr/bin/x86_64-w64-mingw32-gcc-posix /usr/bin/x86_64-w64-mingw32-gcc
ln -sf /usr/bin/import-im6.q16 /usr/bin/import
ln -sf /usr/bin/convert-im6.q16 /usr/bin/convert
glib-compile-schemas /usr/share/glib-2.0/schemas
update-mime-database /usr/share/mime
fc-cache -f
mkdir -p /tmp/.X11-unix
chmod 1777 /tmp/.X11-unix
dbus-uuidgen --ensure=/etc/machine-id
test -e /usr/bin/python3
test -e /usr/bin/gcc
test -x /usr/bin/import
test -x /usr/bin/x86_64-w64-mingw32-gcc
