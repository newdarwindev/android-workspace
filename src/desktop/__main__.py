"""Application entrypoint. The synthetic path never initializes the live controller."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

from . import __version__


def dimensions(text):
    match = re.fullmatch(r"([1-9]\d{2,3})x([1-9]\d{2,3})", text)
    if match:
        w, h = map(int, match.groups())
        if 650 <= w <= 4096 and 480 <= h <= 2160:
            return w, h
    raise argparse.ArgumentTypeError("Choose WIDTHxHEIGHT between 650x480 and 4096x2160")


def app_instance(*, offline=False, scale=1):
    if offline:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        if os.name == "nt" and "WINDIR" in os.environ:
            # Windows' offscreen plugin has no native font database of its own.
            fonts = Path(os.environ["WINDIR"]) / "Fonts"
            if fonts.is_dir():
                os.environ["QT_QPA_FONTDIR"] = str(fonts)
        os.environ["QT_SCALE_FACTOR"] = str(scale)
        os.environ["QT_SCREEN_SCALE_FACTORS"] = "1"
        os.environ.pop("QT_AUTO_SCREEN_SCALE_FACTOR", None)
    from PySide6.QtWidgets import QApplication
    application = QApplication.instance() or QApplication(["Android Workspace"])
    application.setApplicationName("Android Workspace")
    application.setApplicationVersion(__version__)
    application.setOrganizationName("newdarwindev")
    return application


def examples(app, output, size, scenarios=None, scale=1):
    from PySide6.QtCore import QCoreApplication, QEvent
    from . import synthetic
    from .terminal import Terminal
    from .ui import Dashboard

    if output is not None:
        if output.is_symlink() or (output.exists() and any(output.iterdir())):
            raise ValueError("Select an empty folder for synthetic captures")
        output.mkdir(parents=True, exist_ok=True)
    for scenario in scenarios or synthetic.SCENARIOS:
        window = Dashboard()
        window.set_terminal_factory(lambda _: Terminal())
        window.resize(*(round(px / scale) for px in size))
        window.show()
        app.processEvents()
        synthetic.populate(window, scenario)
        for _ in range(4):
            app.processEvents()
        if len(window.tiles) != len(synthetic.fixture_devices(scenario)):
            raise RuntimeError("Unexpected number of synthetic tiles")
        image = window.grab().toImage()
        if image.isNull() or (image.width(), image.height()) != size:
            raise RuntimeError(f"Unexpected synthetic capture dimensions for {scenario}")
        if output is not None and not image.save(str(output / (scenario + ".png")), "PNG"):
            raise OSError("Cannot save synthetic capture")
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def self_test(app):
    """Check installed components and a complete offscreen window without contacting ADB."""
    from . import app as controller
    from . import mirror, shell, video
    from .control import Keyboard, touch
    from .identity import validate
    from .session import Mailbox
    from android_workspace import diagnostics

    if hashlib.sha256(mirror.SERVER.read_bytes()).hexdigest() != mirror.SERVER_HASH:
        raise ValueError("Mirror component does not match this version")
    for arch in shell.ARCH.values():
        with (shell.HELPERS / ("usbssh-" + arch)).open("rb") as f:
            if f.read(4) != b"\x7fELF":
                raise ValueError("Missing Android SSH component")
    if shell.client_key().get_name() != "ssh-ed25519":
        raise RuntimeError("SSH runtime is unavailable")
    if len(touch("up", 0.5, 0.5, (320, 480))) != 32 or not Keyboard().switch("uhid"):
        raise RuntimeError("Input protocol is unavailable")
    if not (controller.Application and Mailbox and diagnostics.QUERY):
        raise RuntimeError("Missing desktop dependencies")
    validate({})
    with video.Decoder():
        examples(app, None, (1280, 800), ("idle", "mixed", "panes"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="android-workspace")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--version", action="store_true")
    mode.add_argument("--self-test", action="store_true", help="check installed files offline")
    mode.add_argument("--capture-synthetic", type=Path, metavar="FOLDER")
    mode.add_argument("--desktop-check", action="store_true", help="verify the current desktop without accessing phones")
    mode.add_argument("--verify-live", action="store_true", help="check two locally authorized devices without saving private output")
    parser.add_argument("--report", type=Path, help="new file for aggregate probe results")
    parser.add_argument("--seconds", type=int, default=10, help="stability period for --verify-live")
    mode.add_argument("--import-identities", type=Path, metavar="FILE")
    parser.add_argument("--scale", type=int, default=100, choices=(100, 125, 150), help="synthetic display scale in percent")
    parser.add_argument("--size", default=(1280, 800), type=dimensions, metavar="WIDTHxHEIGHT")
    args = parser.parse_args(argv)
    if args.version:
        if sys.stdout:
            print("Android Workspace " + __version__)
        return 0
    if args.self_test or args.capture_synthetic is not None:
        scale = args.scale / 100 if args.capture_synthetic else 1
        app = app_instance(offline=True, scale=scale)
        if args.self_test:
            self_test(app)
        else:
            examples(app, args.capture_synthetic, args.size, scale=scale)
        return 0
    if any(os.environ.get(k) == "1" for k in ("ANDROID_WORKSPACE_OFFLINE", "ANDROID_WORKSPACE_SYNTHETIC")):
        parser.error("Offline mode requires --self-test, --version or --capture-synthetic")

    if args.verify_live:
        from .live import verify
        return verify(args.report, args.seconds)
    from .identity import Profiles, read_json
    app = app_instance(offline=args.import_identities is not None)
    from . import platforms
    if args.desktop_check:
        return platforms.check_desktop(app, args.report)
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtCore import QLockFile
    from .identity import private_dir
    from .app import Application
    from .ui import Dashboard

    folder = private_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = QLockFile(str(folder / "dashboard.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if args.import_identities is None:
            QMessageBox.information(None, "Android Workspace", "A dashboard is already running in this profile.")
        return 1
    try:
        profiles = Profiles(folder)
        if args.import_identities is not None:
            profiles.import_map(read_json(args.import_identities.resolve(strict=True), None))
            lock.unlock()
            return 0
    except (OSError, ValueError, TypeError, KeyError):
        if args.import_identities is not None:
            lock.unlock()
            return 1
        QMessageBox.warning(None, "Android Workspace",
                            "Could not read local preferences. Check the private profile files before reopening.")
        return 1
    window = Dashboard()
    controller = Application(window, profiles)
    app.aboutToQuit.connect(controller.close)
    from .startup import startup_for
    controller.set_startup(startup_for(window, folder, controller.startup_result))
    platforms.restore(window, folder)
    watcher = platforms.observe_lock(window, controller.lock_changed)
    controller.start()
    try:
        return app.exec()
    finally:
        if watcher:
            watcher.close()
        platforms.remember(window, folder)
        controller.close()
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
