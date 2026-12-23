# Android Workspace

An XFCE workspace for monitoring and controlling multiple Android phones over authorized USB debugging, with paired wireless debugging as a fallback. Each phone gets a persistent SSH terminal, system dashboard and read only log view.

## Repository status

This repository scaffolds the original XFCE installation. Device integration and XFCE workspace modules are included under `src/android_workspace/`. Installation and test automation are planned.

### Planned synthetic test work

- Add synthetic Android device fixtures and fake screen processes that never connect to physical phones.
- Exercise add/remove, USB to wireless handoff, persistent terminals, workspace changes, and portrait/landscape rotations under Xvfb.
- Capture XFCE test windows as screenshots, upload screenshots and logs as GitHub Actions artifacts, and publish the latest run link in this README.

These tests and the publishing workflow are not implemented yet.

## Layout

- `src/android_workspace/` contains workspace and device modules.
- `src/usbssh/` contains the Android SSH helper and build inputs.
- `docs/` contains operator notes.
- `tests/` contains the current synthetic test scaffolding.
