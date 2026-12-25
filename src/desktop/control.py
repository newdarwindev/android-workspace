"""Control messages for a single scrcpy 3.3.4 mirror."""
import math
import struct

# Special Qt keys are numbered relative to Qt.Key_Escape.
KEYS = {0x01000000 + k: v for k, v in {
    0: (4, 41), 1: (61, 43), 3: (67, 42), 4: (66, 40), 5: (66, 40),
    6: (124, 73), 7: (112, 76), 16: (122, 74), 17: (123, 77),
    18: (21, 80), 19: (19, 82), 20: (22, 79), 21: (20, 81),
    22: (92, 75), 23: (93, 78), 32: (59, 225), 33: (113, 224),
    34: (117, 227), 35: (57, 226), 36: (115, 57), 97: (4, 41), 144: (3, 0)
}.items()}
KEYS.update({
    32: (62, 44), 45: (69, 45), 61: (70, 46), 91: (71, 47),
    93: (72, 48), 92: (73, 49), 59: (74, 51), 39: (75, 52),
    96: (68, 53), 44: (55, 54), 46: (56, 55), 47: (76, 56),
    **{65 + i: (29 + i, 4 + i) for i in range(26)},
    **{48 + i: (7 + i, 30 + (i - 1) % 10) for i in range(10)},
    **{0x01000030 + i: (131 + i, 58 + i) for i in range(12)},
})
SHIFTED = dict(zip("!@#$%^&*()_+{}|:\"~<>?", "1234567890-=[]\\;'" + chr(96) + ",./", strict=True))
MODS = ((0x02000000, 1, 2), (0x04000000, 4096, 1),
        (0x08000000, 2, 4), (0x10000000, 65536, 8))
DESCRIPTOR = bytes.fromhex(
    "05 01 09 06 a1 01 05 07 19 e0 29 e7 15 00 25 01 75 01 95 08 81 02 "
    "95 01 75 08 81 01 95 06 75 08 15 00 25 65 05 07 19 00 29 65 81 00 c0"
)


def touch(phase, x, y, size):
    w, h = size
    if (phase not in ("down", "move", "up") or not 0 < w <= 4096 or not 0 < h <= 4096
            or not math.isfinite(x) or not math.isfinite(y) or not 0 <= x <= 1 or not 0 <= y <= 1):
        raise ValueError("Invalid frame-relative pointer event")
    action = {"down": 0, "move": 2, "up": 1}[phase]
    return struct.pack(">BBQiiHHHII", 2, action, (1 << 64) - 2,
                       min(w - 1, int(x * w)), min(h - 1, int(y * h)),
                       w, h, 0 if phase == "up" else 65535, 0, 0)


class Keyboard:
    def __init__(self):
        self.hid = False
        self.pressed = set()
        self.modifiers = 0

    def switch(self, mode):
        if mode not in ("sdk", "uhid"):
            raise ValueError("Unknown keyboard mode")
        if (mode == "uhid") == self.hid:
            return b""
        release = self.release_all()
        self.hid = not self.hid
        if not self.hid:
            return release + struct.pack(">BH", 14, 1)
        name = b"Android Workspace"
        return (release + struct.pack(">BHHHB", 12, 1, 0, 0, len(name)) + name
                + struct.pack(">H", len(DESCRIPTOR)) + DESCRIPTOR)

    def _report(self):
        keys = sorted(self.pressed) if len(self.pressed) <= 6 else [1] * 6
        return struct.pack(">BHHBB6s", 13, 1, 8, self.modifiers, 0, bytes(keys))

    def release_all(self):
        if self.hid:
            self.pressed.clear()
            self.modifiers = 0
            return self._report()
        result = b"".join(struct.pack(">BBIII", 0, 1, code, 0, 0) for code in sorted(self.pressed))
        self.pressed.clear()
        return result

    def event(self, key, text, down, mods):
        if 0 <= key < 128 and chr(key) in SHIFTED:
            key = ord(SHIFTED[chr(key)])
            mods |= 0x02000000
        android, usage = KEYS.get(key, (0, 0))
        if self.hid:
            if not usage:
                return b""
            self.modifiers = sum(hid for mask, _, hid in MODS if mods & mask)
            if usage >= 224:
                bit = 1 << (usage - 224)
                if down:
                    self.modifiers |= bit
                else:
                    self.modifiers &= ~bit
            elif down:
                self.pressed.add(usage)
            else:
                self.pressed.discard(usage)
            return self._report()
        if android:
            meta = sum(flag for mask, flag, _ in MODS if mods & mask)
            repeat = int(down and android in self.pressed)
            if down:
                self.pressed.add(android)
            else:
                self.pressed.discard(android)
            return struct.pack(">BBIII", 0, int(not down), android, repeat, meta)
        if down and text and text.isprintable() and len(text) <= 80 and not mods & 0x1C000000:
            raw = text.encode("utf-8")
            return struct.pack(">BI", 1, len(raw)) + raw
        return b""
