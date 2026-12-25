"""Read H.264 and send explicit input over a phone's local ADB transport."""
from __future__ import annotations

import contextlib
import hashlib
import queue
import secrets
import socket
import threading
import time

from .bridge import BridgeError, exact, stream
from .control import Keyboard, touch
from .shell import HELPERS, check_digest, staged
from .video import DECODER, Decoder, frames, read_header

SERVER = HELPERS / "scrcpy-server"
SERVER_VERSION = "3.3.4"
SERVER_HASH = "8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e"


def command(path, digest, scid, wifi):
    options = (
        f"scid={scid} tunnel_forward=true audio=false control=true video_codec=h264 "
        f"max_size={960 if wifi else 1024} max_fps=24 video_bit_rate={1100000 if wifi else 2400000} "
        "power_on=false power_off_on_close=false clipboard_autosync=false cleanup=false "
        "send_device_meta=false send_frame_meta=true send_dummy_byte=true send_codec_meta=true "
        "log_level=error"
    )
    return (check_digest(path, digest) + f"export CLASSPATH={path} && exec app_process / "
            f"com.genymobile.scrcpy.Server {SERVER_VERSION} {options}")


def video_socket(phone, target, stopped):
    deadline = time.monotonic() + (20 if phone.wifi else 12)
    while not stopped.is_set() and time.monotonic() < deadline:
        sock = None
        try:
            sock = stream(phone.tid, target, timeout=2)
            if exact(sock, 1) == b"\0":
                sock.settimeout(20)
                return sock
        except OSError:
            pass
        if sock:
            sock.close()
        stopped.wait(0.15)
    raise BridgeError("Mirror did not start")


def _drain(process):
    with contextlib.suppress(OSError):
        while process.recv(4096):
            pass


def _close(sock):
    if sock:
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
        sock.close()


class Mirror:
    """One generation of a mirror. An old queue is never replayed after reconnect."""

    def __init__(self, phone, keyboard="sdk", server=SERVER, decoder=DECODER):
        self.phone = phone
        self.keyboard = keyboard if phone.hid else "sdk"
        self.server = server
        self.decoder = decoder
        self.stopped = threading.Event()
        self.messages = queue.Queue(256)
        self.video = self.control = self.process = None
        self.size = None
        self.ready = False

    def close(self):
        self.stopped.set()
        self.ready = False
        for sock in (self.control, self.video, self.process):
            _close(sock)

    def send(self, operation, payload=None):
        if operation == "keyboard":
            self.keyboard = payload if self.phone.hid else "sdk"
        if not self.ready or self.stopped.is_set():
            return False
        try:
            self.messages.put_nowait((operation, payload, self.size))
            return True
        except queue.Full:
            # Closing a stalled stream also releases held touches and HID keys.
            self.close()
            return False

    def _sender(self):
        keys = Keyboard()
        try:
            if self.keyboard == "uhid":
                self.control.sendall(keys.switch("uhid"))
            while not self.stopped.is_set():
                try:
                    op, payload, size = self.messages.get(timeout=0.15)
                except queue.Empty:
                    continue
                if op == "touch" and size == self.size:
                    packet = touch(*payload, size)
                elif op == "key":
                    packet = keys.event(*payload)
                elif op == "keyboard":
                    packet = keys.switch(self.keyboard)
                elif op == "rotate":
                    packet = b"\x0b"
                elif op == "release":
                    packet = keys.release_all()
                else:
                    continue
                if packet:
                    self.control.sendall(packet)
        except (OSError, ValueError):
            self.close()

    def run(self, receive):
        if hashlib.sha256(self.server.read_bytes()).hexdigest() != SERVER_HASH:
            raise BridgeError("Unexpected scrcpy server")
        scid = f"{secrets.randbelow(0x7ffffffe) + 1:08x}"
        target = "localabstract:scrcpy_" + scid
        try:
            with staged(self.phone, self.server, "screen") as (path, digest):
                if self.stopped.is_set():
                    return
                if digest != SERVER_HASH:
                    raise BridgeError("Unexpected mirror component")
                cmd = command(path, digest, scid, self.phone.wifi)
                self.process = stream(self.phone.tid, "exec:" + cmd)
                self.process.settimeout(None)
                threading.Thread(target=_drain, args=(self.process,), daemon=True).start()
                self.video = video_socket(self.phone, target, self.stopped)
                self.control = stream(self.phone.tid, target, timeout=4)
                self.size = read_header(self.video)
            if self.stopped.is_set():
                return
            threading.Thread(target=self._sender, daemon=True).start()
            with Decoder(self.decoder) as decoder:
                for packet in frames(self.video):
                    if self.stopped.is_set():
                        break
                    frame = decoder.decode(packet)
                    if frame is not None:
                        self.size = frame[:2]
                        if not self.ready:
                            # Static screens may go a long time without a new frame.
                            self.video.settimeout(None)
                            self.ready = True
                        receive(frame)
                    if self.stopped.is_set():
                        break
        except OSError:
            if not self.stopped.is_set():
                raise
        finally:
            self.close()
