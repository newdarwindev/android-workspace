#!/usr/bin/env bash
set -euo pipefail
(
    cd /var/cache/apt/archives
    sha256sum *.deb > /opt/aw/ubuntu-packages.sha256
    for deb in *.deb; do
        dpkg-deb --fsys-tarfile "$deb" | tar --keep-directory-symlink -x -C / \
            --exclude='./etc/passwd*' --exclude='./etc/group*' \
            --exclude='./etc/shadow*' --exclude='./etc/gshadow*' \
            --exclude='./etc/sudoers*' --exclude='./home' --exclude='./root'
    done
)
sha256sum -c /opt/aw/accounts.sha256
rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb
