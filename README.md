# Android Workspace

[![Android Workspace release](https://github.com/newdarwindev/android-workspace/actions/workflows/release.yml/badge.svg)](https://github.com/newdarwindev/android-workspace/actions/workflows/release.yml)

Tile your Android screens side by side and keep an SSH shell, system monitor and Logcat next to each one. Zoom into one phone or pause its mirror to make space for the terminal. Each computer uses its own authorized USB devices and locally paired wireless connections.

**[Get the public preview](https://newdarwindev.github.io/android-workspace/) · [Changelog and synthetic screenshots](https://newdarwindev.github.io/android-workspace/latest/) · [GitHub releases](https://github.com/newdarwindev/android-workspace/releases)**

Version **1.0.0-preview.2** is for evaluation. Stable 1.0.0 and automatic updates are on hold while [live checks](docs/releases/1.0.0-preview.2.md) remain open on all three targets.

## Choose a package

| Target · x86-64 | Installation |
| --- | --- |
| Kali 2026.3 XFCE | Open the Debian package with your package manager. Review the [migration notes](packaging/linux/README.md) before replacing a manual installation. |
| Bazzite 45 Desktop Mode | Install the Flatpak bundle for your user. The preview uses the `beta` branch and the Freedesktop 25.08 runtime. Leave Gaming Mode unchanged. |
| Other Linux test environments | Extract the portable tar archive and run `bin/android-workspace`. |
| Windows 11 Pro build 26300 | Choose current user or all users in the [installer](packaging/windows/README.md), or extract the full portable ZIP and open `AndroidWorkspace.exe`. Windows packages are unsigned. |

Check the package hash against **SHA256SUMS**. Each release also provides a build record, a component list and the decoder source.

## Connect a phone

1. Install Android SDK Platform Tools on the computer and start the local server with `adb start-server`. For Flatpak, run this on the host.
2. Connect a phone using a data cable, enable USB debugging and approve this computer on the phone. The command `adb devices` should show it as `device`.
3. Open Android Workspace. Repeat for each phone. To allow wireless fallback, pair the phone with this computer through Android wireless debugging.
4. On XFCE, see [workspace controls and terminal shortcuts](docs/WORKSPACE.md). Keep pairing files and identity mappings private.

## Development and feedback

The XFCE implementation lives in `src/android_workspace/`, the cross-platform dashboard in `src/desktop/` and the Android SSH helper in `src/usbssh/`. See [tests](tests/README.md) and the [release process](docs/RELEASING.md).

[Report an issue](https://github.com/newdarwindev/android-workspace/issues) with the app version, OS, package format and steps to reproduce. Remove personal information, device identifiers, pairing details and terminal output. Use synthetic screenshots only.

Copyright © 2026 Android Workspace contributors. All rights reserved. Third-party components retain their respective licenses. See [third-party notices](THIRD_PARTY_NOTICES.md).
