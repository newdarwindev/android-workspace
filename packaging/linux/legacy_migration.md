# Legacy XFCE migration preflight

The Debian package installs new files under `/usr/lib/android-workspace` and
`/usr/bin`. It does not replace the manual tree in `/usr/local/lib`, change a
user's systemd units, rewrite SSH configuration, or remove command links. Keep
the previous manual installation available until the packaged version has been
verified and an idle rollback window has been confirmed.

## Check before switching

Run the packaged helper as the existing desktop user:

```sh
python3 /usr/lib/android-workspace/backup-user-state.py --preflight
```

This read-only check reports metadata for the manual install directory, the
three app unit names in `~/.config/systemd/user`, the installed command and
unit paths, known app command or desktop-entry links, and app unit links in
the standard user target directories. It does not traverse
the manual tree, print unit contents, read SSH keys, inspect device identity
files, or change any file or service. It checks only the dedicated Android
Workspace tmux socket and matching user units. If it reports `"defer": true`,
leave the installation and current sessions alone until the service and tmux
state can be checked while idle. An unavailable probe also means defer.

## Back up and verify

Choose a new destination on the approved private data volume. The dry run lists
the allowlisted user state and app-owned unit files without copying them:

```sh
python3 /usr/lib/android-workspace/backup-user-state.py \
  --backup-dir /path/on/private-volume/android-workspace-before-deb \
  --revision <known-revision-or-unknown>
```

Review the destination and the planned file list, then create the additive
backup and verify every copied file against its SHA-256 manifest:

```sh
python3 /usr/lib/android-workspace/backup-user-state.py \
  --backup-dir /path/on/private-volume/android-workspace-before-deb \
  --revision <known-revision-or-unknown> --apply
python3 /usr/lib/android-workspace/backup-user-state.py \
  --verify-backup /path/on/private-volume/android-workspace-before-deb
```

The backup contains the device map, wireless enrollment settings, the existing
local SSH client key pair, saved sound snapshots, regular Android Workspace
user unit files, and unit drop-ins. App-named symlinks are recorded by path and
literal target in the private manifest; they are never followed. Unrelated
files and settings are excluded. An existing backup destination is never
overwritten. The private manifest records the supplied revision label, backup
time, source UID and mode, backup mode, byte size, SHA-256 and an empty review
date field. Record the human review date in the approved private process after
checking the copy. A copy or verification mismatch stops the operation.

## Recovery dry run

Before any later rollback, inspect the no-write plan:

```sh
python3 /usr/lib/android-workspace/backup-user-state.py \
  --recovery-dry-run /path/on/private-volume/android-workspace-before-deb
```

The plan marks existing destinations as conflicts and will not overwrite them.
It does not restore files, change links, stop services, or uninstall the
package. Resolve each conflict manually during an idle maintenance window.
Package removal leaves user configuration and services in place, so the prior
manual tree and its unit files can remain available while the packaged version
is evaluated. Do not delete that rollback state until the new installation,
identity continuity, and recovery have all been checked.

## App-owned integration paths

The manual installation uses `/usr/local/lib/android-workspace`. The packaged
legacy Python modules live under
`/usr/lib/android-workspace/legacy/src/android_workspace`; command wrappers
live in `/usr/bin`; system service templates live in `/usr/lib/systemd/user`.
The preflight recognizes the five established commands and the hub, tmux, and
per-display units. It does not modify SSH config, desktop-wide XFCE settings,
custom workspace names, unrelated systemd units, or files outside these
allowlisted app paths.

Only perform a later service switch when the preflight is clear and terminal
jobs and control sessions are idle. A running dashboard, active Android
Workspace unit, attached tmux client, existing Android tmux session, or
unverifiable state means defer. There is no automatic stop, service reload,
symlink replacement, user creation, or rollback in this helper.
