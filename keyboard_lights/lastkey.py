"""When was a key last pressed on the Keychron? And, only while the key glow is on, which light is under it?

Windows tells this program that a key message came in and from which device.
With the key glow and Typing heat off, only the message's header is read
(RID_HEADER), never which key it was. With the glow on, a press becomes a light
number and a time. That pair stays in memory until its light has faded, and goes
nowhere else: not to a file, not to the page, not to another program. Typing heat keeps
a count, and which keys are down right now, so a held key counts once. Media keys are read whole either way,
because the battery answers arrive the same way and are not key presses.

F17 steps to the next moving look. Put it on a key in Keychron Launcher, for example the light key. Windows hands
that one key to this program as a hotkey, so stepping needs no reading of any other key.

What you put on your keys comes from my-keys.json (personal.py): set_keys().
"""
import ctypes
import threading
import time
from ctypes import wintypes as w

WM_HOTKEY, VK_F17, NO_REPEAT = 0x0312, 0x80, 0x4000
WM_ENDSESSION = 0x0016
WM_INPUT, WM_TIMER, INPUTSINK, WHOLE, HEADER, NAME = 0x00FF, 0x0113, 0x100, 0x10000003, 0x10000005, 0x20000007
KEYBOARD, UP, E0, E1 = 1, 1, 2, 4

# The scan code of each key, in the order of the lights. x: sent with the E0 mark. -: this key sends no code of its own.
SCAN = """
01 3b 3c 3d 3e 3f 40 41 42 43 44 57 58 x37 - 68 64 65 66 67
29 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e x52 x47 x49 45 x35 37 4a
0f 10 11 12 13 14 15 16 17 18 19 1a 1b 2b x53 x4f x51 47 48 49 4e
3a 1e 1f 20 21 22 23 24 25 26 27 28 1c 4b 4c 4d
2a 2c 2d 2e 2f 30 31 32 33 34 35 36 x48 4f 50 51 x1c
1d x5b 38 39 x38 x5c - x1d x4b x50 x4d 52 53""".split()
LIGHT = {(int(c.lstrip("x"), 16), c[0] == "x"): n for n, c in enumerate(SCAN) if c != "-"}
CTRL, SHIFT, WIN, ALT = (LIGHT[k] for k in ((0x1D, False), (0x2A, False), (0x5B, True), (0x38, False)))
CHORDS = {}  # last key of a chord: (the others, the key that sends it all). All parts arrive at once, so the light goes to the key itself.
MEDIA = {}   # code of a media key: the light of the key that sends it
HOLD = {LIGHT[k] for k in ((0x1D, False), (0x1D, True), (0x2A, False), (0x36, False), (0x38, False), (0x38, True), (0x5B, True), (0x5C, True))}  # Ctrl, Shift, Alt, Win
AT_ONCE = 0.05
BATTERY = 0x300  # codes from here on are battery answers (battery.py)
u = ctypes.WinDLL("user32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
PROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class Class(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("proc", PROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("inst", w.HINSTANCE), ("icon", w.HANDLE),
                ("cursor", w.HANDLE), ("brush", w.HANDLE), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]


class Device(ctypes.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("target", w.HWND)]


class Header(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("wparam", w.WPARAM)]


u.DefWindowProcW.argtypes, u.DefWindowProcW.restype = (w.HWND, w.UINT, w.WPARAM, w.LPARAM), LRESULT
u.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
u.CreateWindowExW.restype = w.HWND
u.GetRawInputData.argtypes = (w.HANDLE, w.UINT, w.LPVOID, ctypes.POINTER(w.UINT), w.UINT)
u.GetRawInputDeviceInfoW.argtypes = (w.HANDLE, w.UINT, w.LPVOID, ctypes.POINTER(w.UINT))
u.RegisterRawInputDevices.argtypes = (ctypes.POINTER(Device), w.UINT, w.UINT)
u.GetMessageW.argtypes = (ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
u.RegisterHotKey.argtypes = (w.HWND, ctypes.c_int, w.UINT, w.UINT)
u.SetTimer.argtypes = (w.HWND, ctypes.c_size_t, w.UINT, w.LPVOID)


at_end = None  # called when Windows shuts down, restarts or signs out


def set_keys(sends, media):
    """sends: {key: [the keys it sends, in order]}, media: {code: key}, all as light numbers."""
    CHORDS.clear()
    CHORDS.update({parts[-1]: (set(parts[:-1]), key) for key, parts in sends.items()})
    MEDIA.clear()
    MEDIA.update(media)


def media_code(raw):
    """The code of a media key message, 0 for "let go"."""
    body = raw[ctypes.sizeof(Header):]
    return body[9] | body[10] << 8 if len(body) >= 11 else 0  # size, count, report number, code


def light_of(raw):
    """(light number, is it down) of one whole message. The number is None for an unknown key."""
    body = raw[ctypes.sizeof(Header):]
    if int.from_bytes(raw[:4], "little") == KEYBOARD:
        code, flags = body[0] | body[1] << 8, body[2] | body[3] << 8
        return None if flags & E1 else LIGHT.get((code, bool(flags & E0))), not flags & UP
    return MEDIA.get(media_code(raw)), True


class Glow:
    """The pressed keys whose light still shows. Used by two threads, so every step holds the lock."""

    def __init__(self):
        self.lock, self.on, self.lit, self.held = threading.Lock(), False, {}, None

    def switch(self, on):
        with self.lock:
            self.on = on
            if not on:
                self.lit, self.held = {}, None

    def press(self, light, now, down=True):
        with self.lock:
            if not self.on or light is None:
                return
            if self.held and self.held[0] == light:
                if not down or now - self.held[2] > 1.2:  # let go, or its "let go" was lost
                    self.held = None
                else:  # Windows repeats the last key of the chord while it is held
                    light, self.held = self.held[1], (light, self.held[1], now)
            if not down:
                return
            parts, real = CHORDS.get(light, (None, None))
            if parts and all(now - self.lit.get(p, -9) < AT_ONCE for p in parts):
                self.lit = {k: at for k, at in self.lit.items() if k not in parts}
                self.held = light, real, now
                light = real
            self.lit[light] = now

    def now(self, now, fade):
        """Forget what has faded, then give the rest."""
        with self.lock:
            self.lit = {k: at for k, at in self.lit.items() if now - at < fade}
            return dict(self.lit)


class LastKey:
    def __init__(self, vendor):
        self.at, self.count, self.working, self.mine, self.vendor = time.perf_counter(), 0, False, {}, f"VID_{vendor:04X}"
        self.glow, self.caps, self.num = Glow(), False, False
        self.steps, self.window = 0, None  # presses of the light key so far
        self.heat, self.typed, self.down = False, 0, set()  # is Typing heat on, real presses, and the keys that are down now
        self.ready = threading.Event()
        threading.Thread(target=self.listen, daemon=True).start()

    def is_mine(self, device):
        if device not in self.mine:
            text, size = ctypes.create_unicode_buffer(512), w.UINT(512)
            u.GetRawInputDeviceInfoW(device, NAME, text, size)
            self.mine[device] = self.vendor in text.value.upper()
        return self.mine[device]

    def whole(self, lparam):
        raw, size = (ctypes.c_ubyte * 128)(), w.UINT(128)
        got = u.GetRawInputData(lparam, WHOLE, raw, ctypes.byref(size), ctypes.sizeof(Header))
        return bytes(raw[:got]) if 0 < got <= 128 else b""

    def type(self, light, down):
        """For Typing heat. A held key repeats, and Ctrl+Win is held to dictate: neither is typing."""
        if not down:
            self.down.discard(light)
        elif light is not None and light not in self.down:
            self.down.add(light)
            self.typed += light not in HOLD

    def heard(self, window, message, wparam, lparam):
        if message == WM_INPUT:
            head, size = Header(), w.UINT(ctypes.sizeof(Header))
            if u.GetRawInputData(lparam, HEADER, ctypes.byref(head), size, ctypes.sizeof(Header)) == ctypes.sizeof(Header) and self.is_mine(head.device):
                raw = self.whole(lparam) if self.glow.on or self.heat or head.type != KEYBOARD else b""
                if head.type == KEYBOARD or BATTERY > media_code(raw) > 0:
                    self.at = time.perf_counter()
                    self.count += head.type == KEYBOARD  # not the knob or media keys
                    if not raw:
                        self.down.clear()
                    else:
                        light, down = light_of(raw)
                        if head.type == KEYBOARD:
                            self.type(light, down)
                        self.glow.press(light, self.at, down)
        elif message == WM_HOTKEY:
            self.steps += 1
        elif message == WM_ENDSESSION and wparam and at_end:
            at_end()  # Windows waits up to 5 seconds for this
        elif message == WM_TIMER:
            self.caps, self.num = bool(u.GetKeyState(0x14) & 1), bool(u.GetKeyState(0x90) & 1)
        return u.DefWindowProcW(window, message, wparam, lparam)

    def listen(self):
        proc = PROC(self.heard)
        kind = Class(proc=proc, name="KeyboardLightsLastKey")
        # Never shown. Not a message-only window: those are not told that Windows shuts down.
        window = u.RegisterClassW(ctypes.byref(kind)) and u.CreateWindowExW(0, kind.name, None, 0, 0, 0, 0, 0, None, None, None, None)
        if window:  # keys, then the knob and media keys
            both = (Device * 2)(Device(1, 6, INPUTSINK, window), Device(12, 1, INPUTSINK, window))
            self.working = bool(u.RegisterRawInputDevices(both, 2, ctypes.sizeof(Device)))
            self.window, self.has_key = window, bool(u.RegisterHotKey(window, 1, NO_REPEAT, VK_F17))
            u.SetTimer(window, 1, 200, None)  # Caps Lock and Num Lock, asked in the thread that reads messages
        self.ready.set()
        message = w.MSG()
        while self.working and u.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            u.DispatchMessageW(ctypes.byref(message))
        self.working = False


def check_end():
    """Windows tells every top-level window that it shuts down. Ours must be one, and must act on it."""
    global at_end
    told, at_end = [], lambda: told.append(True)
    k = LastKey(0)  # 0: no keyboard on this PC is looked at
    assert k.ready.wait(5) and k.window, "no window"
    u.GetAncestor.restype = u.GetDesktopWindow.restype = w.HWND
    u.GetAncestor.argtypes = (w.HWND, w.UINT)
    assert u.GetAncestor(k.window, 1) == u.GetDesktopWindow(), "this window is not told that Windows shuts down"
    u.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    u.SendMessageW(k.window, WM_ENDSESSION, 0, 0)
    assert not told, "the shutdown was called off"
    u.SendMessageW(k.window, WM_ENDSESSION, 1, 0)
    assert told, "the lights would not go back when Windows shuts down"
    at_end = None


def self_check():
    check_end()
    INSERT, PLAY, kept = 34, 18, (dict(CHORDS), dict(MEDIA))
    set_keys({INSERT: [CTRL, SHIFT, LIGHT[0x2F, False]]}, {0xCD: PLAY})
    assert len(SCAN) == 108 and len(LIGHT) == 108 - SCAN.count("-"), "two keys share a code"
    head = lambda kind: bytes([kind]) + bytes(ctypes.sizeof(Header) - 1)
    key = lambda code, flags=0: head(KEYBOARD) + bytes([code, 0, flags, 0]) + bytes(12)
    media = lambda code: head(2) + bytes([3, 0, 0, 0, 1, 0, 0, 0, 12, code & 255, code >> 8])
    assert light_of(key(0x1E)) == (63, True) and light_of(key(0x1E, UP)) == (63, False)  # A, and A let go
    assert light_of(key(0x1C)) != light_of(key(0x1C, E0))                 # Enter, and Enter on the numpad
    assert light_of(key(0x2A, E0))[0] is None and light_of(key(0x1D, E1))[0] is None  # marks that are not real keys
    assert light_of(media(0xCD))[0] == PLAY and light_of(media(0x357))[0] is None and light_of(media(0xE9))[0] is None
    assert media_code(media(0x357)) >= BATTERY and media_code(media(0)) == 0 and media_code(b"") == 0
    k = LastKey.__new__(LastKey)
    k.typed, k.down = 0, set()
    for light in [CTRL, WIN] + [WIN] * 200:  # held to dictate for some seconds
        k.type(light, True)
    assert k.typed == 0 and len(HOLD) == 8, "holding Ctrl+Win counts as typing"
    for light, down in ((CTRL, False), (WIN, False), (63, True), (63, True), (63, False), (63, True), (None, True)):
        k.type(light, down)
    assert k.typed == 2 and k.down == {63}, "a held key counts once"
    g = Glow()
    g.press(5, 1.0)
    assert g.now(1.0, 1) == {}, "kept a key while the glow is off"
    g.switch(True)
    for light in (CTRL, SHIFT, LIGHT[0x2F, False]):
        g.press(light, 2.0)
    assert g.now(2.0, 1) == {INSERT: 2.0}, "Insert must light itself, not Ctrl, Shift and V"
    v = LIGHT[0x2F, False]
    for at in (2.5, 2.53, 2.56):  # held down: Windows repeats V alone
        g.press(v, at)
    assert g.now(2.56, 0.5) == {INSERT: 2.56}, "holding Insert must not light V"
    g.press(v, 2.6, down=False)
    g.press(v, 2.7)
    assert v in g.now(2.7, 1), "a real V after Insert must light V"
    g.switch(False)
    g.switch(True)
    for light, at in ((CTRL, 3.0), (SHIFT, 3.2), (LIGHT[0x2F, False], 3.4)):  # the same chord typed by hand
        g.press(light, at)
    assert set(g.now(3.4, 1)) == {CTRL, SHIFT, LIGHT[0x2F, False]}
    assert g.now(4.5, 1) == {} and g.lit == {}, "a faded key was kept"
    g.press(7, 5.0)
    g.switch(False)
    assert g.lit == {}, "a key was kept after switching off"
    CHORDS.clear(), CHORDS.update(kept[0]), MEDIA.clear(), MEDIA.update(kept[1])
    print("key glow OK: right key for each code, chord keys light themselves, nothing kept after the fade")


if __name__ == "__main__":
    self_check()
