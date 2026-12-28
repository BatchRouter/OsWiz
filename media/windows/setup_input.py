"""Fixed-size, guest-only SetupWiz controls. No host input or clipboard access."""
import struct

# USB HID keyboard page usages -> QEMU QCodes. Do not pass names from the wire.
KEYS = {i + 4: chr(i + ord("a")) for i in range(26)}
KEYS.update({i + 30: name for i, name in enumerate("1234567890")})
KEYS.update({i + 40: name for i, name in enumerate([
    "ret", "esc", "backspace", "tab", "spc", "minus", "equal", "bracket_left",
    "bracket_right", "backslash", None, "semicolon", "apostrophe", "grave_accent",
    "comma", "dot", "slash", "caps_lock",
]) if name})
KEYS.update({i + 58: f"f{i+1}" for i in range(12)})
KEYS.update({i + 73: name for i, name in enumerate(
    ["insert", "home", "pgup", "delete", "end", "pgdn", "right", "left", "down", "up"])})


def key_event(code, down):
    return {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": code}}}


def translate(packet):
    if packet[:1] == b"K" and len(packet) == 3:
        _, usage, mods = packet
        if usage not in KEYS or mods > 7:
            raise ValueError("Invalid keyboard packet")
        keys = [k for bit, k in enumerate(["shift", "ctrl", "alt"]) if mods & 1 << bit]
        keys.append(KEYS[usage])
        return ([key_event(k, True) for k in keys] +
                [key_event(k, False) for k in reversed(keys)])
    buttons = {b"L": "left", b"R": "right", b"U": "wheel-up", b"D": "wheel-down"}
    if packet[:1] in buttons and len(packet) == 5:
        kind, x, y = struct.unpack("<cHH", packet)
        if max(x, y) > 32767:
            raise ValueError("Pointer outside guest")
        return [{"type": "abs", "data": {"axis": "x", "value": x}},
                {"type": "abs", "data": {"axis": "y", "value": y}},
                {"type": "btn", "data": {"button": buttons[kind], "down": True}},
                {"type": "btn", "data": {"button": buttons[kind], "down": False}}]
    raise ValueError("Unknown input packet")


class Controls:
    """Parse partial or coalesced reads. Require opt-in from both ends of the cable."""
    sizes = {k: 1 for k in (b"F", b"a", b"X", b"C", b"Z", b"H")}
    sizes.update({k: 5 for k in (b"L", b"R", b"U", b"D")})
    sizes[b"K"] = 3

    def __init__(self, allowed=False, navigation_test=False):
        self.allowed = allowed
        self.navigation_test = navigation_test
        self.engaged = False
        self.pending = bytearray()

    def parse(self, data):
        if not data or len(data) > 1024:
            raise ValueError("Invalid input length")
        self.pending.extend(data)
        while self.pending:
            kind = bytes(self.pending[:1])
            size = self.sizes.get(kind)
            if not size:
                raise ValueError("Unknown console packet")
            if len(self.pending) < size:
                break
            packet = bytes(self.pending[:size])
            del self.pending[:size]
            if kind in (b"F", b"a", b"X", b"H"):
                yield kind
            elif not (self.allowed or self.navigation_test):
                raise ValueError("Input is disabled")
            elif kind in (b"C", b"Z"):
                self.engaged = kind == b"C"
            else:
                if not self.engaged:
                    raise ValueError("Windows controls are inactive")
                # Automated evidence can move focus with Tab only. No button presses or approvals.
                if self.navigation_test and packet != b"K\x2b\x00":
                    raise ValueError("Only Tab is permitted in the focus test")
                yield translate(packet)
