"""Bounded H.264 depacketization with a replaceable software decoder."""
import ctypes as ct
import os
import struct
from contextlib import AbstractContextManager

from .bridge import BridgeError, exact
from .shell import ROOT

DECODER = ROOT / "decoder" / ("awdecode.dll" if os.name == "nt" else "awdecode.so")
MAX_PIXELS = 4_200_000
MAX_PACKET = 16 * 1024 * 1024


def read_header(sock):
    codec, w, h = struct.unpack(">4sII", exact(sock, 12))
    if codec != b"h264" or not 0 < w <= 4096 or not 0 < h <= 4096 or w * h > MAX_PIXELS:
        raise BridgeError("Unsupported mirror format")
    return w, h


def frames(sock):
    config = b""
    while True:
        flags, size = struct.unpack(">QI", exact(sock, 12))
        if not 0 < size <= MAX_PACKET - len(config):
            raise BridgeError("Invalid video packet")
        data = exact(sock, size)
        if flags & (1 << 63):
            if len(config) + size > 1024 * 1024:
                raise BridgeError("Invalid video configuration")
            config += data
            continue
        yield config + data
        config = b""


class Decoder(AbstractContextManager):
    def __init__(self, path=DECODER):
        self.lib = ct.CDLL(str(path.resolve(strict=True)))
        self.lib.aw_open.argtypes = []
        self.lib.aw_open.restype = ct.c_void_p
        self.lib.aw_decode.argtypes = [
            ct.c_void_p, ct.c_char_p, ct.c_int, ct.c_void_p,
            ct.c_int, ct.POINTER(ct.c_int), ct.POINTER(ct.c_int),
        ]
        self.lib.aw_decode.restype = ct.c_int
        self.lib.aw_close.argtypes = [ct.c_void_p]
        self.lib.aw_close.restype = None
        self.rgb = ct.create_string_buffer(3 * MAX_PIXELS + 64)
        self.ctx = self.lib.aw_open()
        if not self.ctx:
            raise BridgeError("The video decoder is unavailable")

    def decode(self, data):
        if not self.ctx or not 0 < len(data) <= MAX_PACKET:
            raise BridgeError("Invalid decoder input")
        w, h = ct.c_int(), ct.c_int()
        result = self.lib.aw_decode(self.ctx, data, len(data), self.rgb, 3 * MAX_PIXELS,
                                    ct.byref(w), ct.byref(h))
        if result == 0:
            return None
        size = w.value * h.value
        if result != 1 or not 0 < size <= MAX_PIXELS or min(w.value, h.value) <= 0:
            raise BridgeError("Could not decode a mirror frame")
        return w.value, h.value, self.rgb[:3 * size]

    def __exit__(self, *_):
        if self.ctx:
            self.lib.aw_close(self.ctx)
            self.ctx = None
