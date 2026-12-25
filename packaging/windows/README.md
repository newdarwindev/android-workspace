# Windows packages

`package.py` creates an x86-64 NSIS installer and a portable ZIP from a built
runtime directory. The input directory must contain `AndroidWorkspace.exe` at
its root and all runtime dependencies. The packager does not build the desktop
application.

## Build

Install Python 3 and NSIS (`makensis`) on the build host, then run:

```sh
python3 packaging/windows/package.py \
  --payload /path/to/windows-payload \
  --version 1.0.0 \
  --output dist
```

The output files are:

- `android-workspace-1.0.0-windows-x86_64-setup.exe`
- `android-workspace-1.0.0-windows-x86_64.zip`

The ZIP has `AndroidWorkspace.exe` at its root and includes
`android-workspace-package.json` with the version, architecture, payload file
sizes and SHA-256 digests. ZIP entry order and timestamps are fixed for
repeatable archive output. The package step rejects symbolic links, unsafe
Windows paths, case-insensitive duplicate names, and common local key or
pairing paths. Review the payload contents before distribution.

The NSIS installer defaults to a current-user install under
`%LOCALAPPDATA%\Programs\Android Workspace`. The scope page also offers an
all-users install under `%ProgramFiles%`; Windows elevation is requested only
after that option is selected. The installer creates a Start menu shortcut by
default and leaves the desktop shortcut unchecked. Registry uninstall
metadata is written in the matching 64-bit per-user or machine hive. Before
writing, the installer checks that a destination already exists only when its
registered install location belongs to Android Workspace. It records the
payload paths it owns and refuses to overwrite any existing file that is not
in that ownership list. Upgrades are accepted only at the registered location.
Existing Start menu or desktop shortcuts are left untouched; a new shortcut is
created only if its path is free. Uninstall removes only shortcuts recorded as
installer-created and removes the Start menu directory only if it created that
directory and it is empty.

Installed settings live in the current Windows user's
`%LOCALAPPDATA%\Android Workspace\Profile` directory. ADB pairing stays local. They are outside
the installation directory. The portable package metadata reserves
`%LOCALAPPDATA%\AndroidWorkspace\Portable` for a separate portable settings
area; the runtime must use that path when launched in portable mode. Neither
settings directory is created from or stored in the ZIP.

Upgrade writes the new payload over the app-owned installation files and
updates the version metadata. Uninstall deletes only payload paths recorded by
the installer and the shortcuts/registry entry it created. It does not
recursively remove the installation directory or touch user Local AppData.
Files not owned by the payload can remain in the install directory. Keep
pairings and settings outside that directory.

The generated files are unsigned. If an approved Windows signing identity is
available, sign the final installer and ZIP through the established release
process and test those exact signed files. Do not treat this build as signed
evidence.

## Checks

Run the packaging unit tests on the build host:

```sh
python3 -m unittest tests/test_windows_packaging.py tests/test_windows_verification.py -v
```

On Windows, inspect both output names and the ZIP manifest, then smoke-test
the exact final installer and ZIP:

1. Install with the default current-user scope; confirm no UAC prompt, Start
   menu shortcut, and no desktop shortcut.
2. Install with the optional desktop shortcut and verify it points to the
   installed executable.
3. Select all-users scope from a standard account and verify Windows asks for
   elevation only at that point. Confirm app data remains in each signed-in
   user's own Local AppData.
4. Upgrade the same scope with a newer payload. Check the registered version,
   launch shortcut, and retained user settings and local pairing material.
5. Uninstall both scopes. Confirm app-owned binaries, shortcuts and the
   matching uninstall entry are removed, while Local AppData and any
   non-payload files in the install directory remain.
6. Extract the ZIP to a path containing spaces with no installed copy present.
   Launch the root `AndroidWorkspace.exe`, then verify portable settings stay
   separate from installed settings.

Native Windows checks must record the source revision and SHA-256 of the exact
installer and ZIP. A changed or re-signed file requires new evidence.

## Native verification harness

Run `verify.ps1` in 64-bit Windows PowerShell 5.1 on the Windows test machine from a local artifact directory.
The default is a portable-only check; it does not install the app or contact a
device or network service.

```powershell
powershell.exe -NoProfile -File packaging/windows/verify.ps1 `
  -ArtifactDirectory C:\release\android-workspace
```

The artifact directory must contain `SHA256SUMS`, `build.json`, and both
Windows downloads. `SHA256SUMS` uses the standard `sha256  filename` format
(it may also list the Linux packages). `build.json` supplies the release
version, source revision, and artifact basenames:

```json
{
  "version": "1.0.0",
  "revision": "0123456789abcdef0123456789abcdef01234567",
  "artifacts": {
    "windows-installer": "android-workspace-1.0.0-windows-x86_64-setup.exe",
    "windows-portable": "android-workspace-1.0.0-windows-x86_64.zip"
  }
}
```

The verifier checks both artifact digests and the build metadata digest. It
checks the portable archive inventory and embedded file hashes before safe
extraction into a new private temporary directory. It then invokes the
portable `AndroidWorkspace.exe` with `--version`, `--self-test`, and
`--capture-synthetic` at 1366 × 768 and 1920 × 1080. It checks the exit status
and the eight expected PNG names and dimensions at each size. It does not rely
on GUI process stdout. The app runs with separate temporary user-data paths
and synthetic/offline environment flags.

The machine-readable result defaults to `verification-status.json` next to the
downloads. It refuses to overwrite an existing report. The JSON records the
release version, revision, hashes, test outcomes, and screenshot names; it
contains no local paths or live-device claims. It explicitly reports the live
device and network checks as `not_run`. On a complete pass, the verifier
deletes only its marked temporary tree. On failure, it retains that disposable
tree for local diagnosis and writes a sanitized failure code when a new report
path is available.

To also exercise a per-user install and uninstall, use the explicit opt-in:

```powershell
powershell.exe -NoProfile -File packaging/windows/verify.ps1 `
  -ArtifactDirectory C:\release\android-workspace `
  -InstallPerUser
```

This path refuses to run if either per-user or all-users Android Workspace
uninstall metadata already exists. The installer receives its dedicated
`/VERIFY-FRESH` switch and a new temporary install directory; it refuses an
existing directory and does not offer the all-users scope for this check. The
harness verifies the installed executable, then silently uninstalls it and
checks that its install directory and uninstall registry entries are gone.
This option is still a real per-user installation test and changes the current
user's Start menu and uninstall registry entries temporarily. Use it only in
the intended Windows test account. If any stage fails, the temporary files are
kept and the failure report says only which check failed.

To export the synthetic screenshots in addition to recording their hashes,
add `-ExportScreenshots`:

```powershell
powershell.exe -NoProfile -File packaging/windows/verify.ps1 `
  -ArtifactDirectory C:\release\android-workspace `
  -ExportScreenshots
```

The default export folder is a new direct child of the artifact directory
named `synthetic-screenshots-<version>-<revision>`. You may supply a different
new direct child with `-ScreenshotExportDirectory`; an existing folder, file,
reparse point, network path or path outside the artifact directory is refused.
The base folders are `1366x768` and `1920x1080`. The export also captures
`1920x1080-125` with `--scale 125` and `1920x1080-150` with `--scale 150`; the
base captures do not receive a scale argument. Each of the four folders must
contain exactly `grid.png`, `mixed.png`, `zoom.png`, `paused.png`, `panes.png`,
`idle.png`, `wireless.png`, and `single.png` at 1920 × 1080 or the folder's
base dimensions.

Each capture uses a new private output directory. If the process, file
inventory, PNG signature, or dimensions fail, the harness retries once into a
second clean directory. The report records the successful attempt number and
each relative filename, byte length, and SHA-256. It also names and hashes
both Windows binaries, the `build.json` metadata, and binds all results to its
version and revision. Screenshot export and the report write only under the
artifact directory; neither contains a personal path. Exported synthetic PNGs
remain for review after a pass. Temporary unpack and app-data files are
removed only after all requested checks and report creation succeed.
