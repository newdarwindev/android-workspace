# Android Workspace

An XFCE workspace for monitoring and controlling multiple Android phones over authorized USB debugging, with paired wireless debugging as a fallback. Each phone gets a persistent SSH terminal, system dashboard and read only log view.

## Repository status

The XFCE workspace and device integration live under `src/android_workspace/`. Phone mirrors and terminals tile edge to edge, and the terminal panes adapt to the space available. See [Workspace controls](docs/WORKSPACE.md) and [Local tests](tests/README.md).

### Planned synthetic test work

- Exercise device add/remove, USB to wireless handoff and workspace changes with fake screen processes under XFCE.
- Capture XFCE test windows as screenshots, upload screenshots and logs as GitHub Actions artifacts, and publish the latest run link in this README.

The end-to-end device lifecycle suite and publishing workflow are still planned.

## Layout

- `src/android_workspace/` contains workspace and device modules.
- `src/usbssh/` contains the Android SSH helper and build inputs.
- `docs/` contains operator notes.
- `tests/` covers window placement, viewer settings and tmux pane resizing.
