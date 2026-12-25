# Linux packages

`python3 packaging/linux/package.py --payload DIR --version 1.0.0 --output DIR`
creates the x86-64 Debian package, portable `.tar.gz` archive, and Flatpak
single-file bundle. Use `--only deb`, `--only portable`, or `--only flatpak` to
build one format. Debian and portable packaging use Python's standard library.
Flatpak packaging also needs the `flatpak` command on the build host; it exports
an already staged app directory and does not compile with an SDK in a sandbox.
The Flatpak uses `org.freedesktop.Platform//25.08`. Preview bundles use the `beta`
branch and stable bundles use `stable`. Install the verified file with
`flatpak install --user --bundle ./android-workspace-1.0.0-preview.1-linux-x86_64.flatpak`.
Run the preview with `flatpak run --user --branch=beta io.github.newdarwindev.AndroidWorkspace`.
To upgrade, download and verify the next bundle and install it in the same scope.
This single-file distribution has no remote update feed.

## Payload contract

The payload is a Linux x86-64 directory built before packaging. It must contain
an executable `bin/android-workspace` entry point and all of its runtime files
under the payload root. That entry point must run without host Python and must
locate its bundled libraries relative to its installation directory. Include
any additional runtime paths it needs (for example `lib/`, `share/`, and
`plugins/`) in the same tree. Symlinks and special files are rejected.

The Debian and Flatpak packages install this tree under `/usr/lib/android-workspace`
and `/app/lib/android-workspace`, respectively. The portable archive expands to
`android-workspace-1.0.0-linux-x86_64/`, with the same relative payload layout.
The Flatpak starts `/app/bin/android-workspace`, a small launcher for the
payload entry point. It grants network sharing so the app can contact the host
ADB server on localhost, plus Wayland/X11 display sockets and DRI for rendering.
It does not grant host filesystem access or arbitrary devices.

For Debian, place the five Android helpers at
`helpers/usbssh-{arm,arm64,386,amd64,riscv64}` inside the payload. Their CPU
architectures describe Android targets; the desktop package itself is x86-64.
The Debian package includes the current `src/android_workspace` and `src/usbssh`
source trees under `/usr/lib/android-workspace/legacy/src/`, installs the
helpers at `/usr/lib/android-workspace/usbssh-<android-arch>` as expected by the
legacy source, keeps every payload helper (including `helpers/scrcpy-server`)
under `/usr/lib/android-workspace/helpers/` for the Qt runtime, and adds
command launchers in `/usr/bin`. On XFCE, `android-workspace` starts the legacy
dashboard by default. On other desktops it starts the Qt runtime; `--dashboard`
selects the Qt runtime explicitly. Its XFCE autostart,
application menu entry and three systemd user unit templates are bundled under
`packaging/linux/templates/`; package builds do not read external staging files.
No service is enabled by package installation and the autostart entry is
XFCE-only.

The Debian package does not write to `/usr/local` or users' home directories.
The installed `backup-user-state.py` helper is opt-in and package-only. It
defaults to a dry-run and, with `--apply`, copies only the device map, enrolled
wireless settings, local SSH client key pair and saved sound snapshots into a
new backup directory with private permissions and SHA-256 records. It leaves
all source files in place, refuses an existing backup directory and does not
touch user services. Example:

```sh
python3 /usr/lib/android-workspace/backup-user-state.py \
  --backup-dir "$HOME/android-workspace-backup-2026-12-25"
python3 /usr/lib/android-workspace/backup-user-state.py \
  --backup-dir "$HOME/android-workspace-backup-2026-12-25" --apply
```

Review existing service paths and user unit overrides before switching; the
manual installation can coexist while the backup and rollback are checked.
Package removal removes package-owned files only. It does not remove user
configuration, backup copies or user services.
