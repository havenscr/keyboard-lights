"""A pretend V6 Ultra Hybrid behind the USB library, and the real program running on it.

The program gets its own port and its own settings folder, so a light program that already runs on this PC, its
settings and a real keyboard are never touched."""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

sys.dont_write_bytecode = True
FOLDER = Path(os.environ.get("PRETEND_FOLDER") or tempfile.mkdtemp(prefix="keyboard-lights-"))
os.environ["LOCALAPPDATA"] = str(FOLDER)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "keyboard_lights"))


class Board:
    """What the keyboard holds in its working memory, and what it has saved."""

    def __init__(self, effect=5, lights=108):
        self.garble = 0  # so many answers are not what was asked for, as when Launcher talks to it too
        self.saved = [((n * 7) % 256, 200, 255) for n in range(108)], effect, 180
        self.lights, self.plugged, self.messages, self.bad = lights, True, [], []
        self.power()

    def power(self):
        """Out and in again: only what was saved is left."""
        self.colors, self.effect, self.bright = list(self.saved[0]), self.saved[1], self.saved[2]

    def own(self):
        return (self.colors, self.effect, self.bright) == (list(self.saved[0]), self.saved[1], self.saved[2])

    def answer(self, m):
        r = bytearray(m)
        self.messages.append(bytes(m))
        if m[0] == 0x09 or m[:2] == b"\xa8\x02" or m[0] not in (1, 7, 8, 0xA8):
            self.bad.append(m[:6].hex(" "))
        if m[0] == 7:
            if m[2] == 1:
                self.bright = m[3]
            elif m[2] == 2:
                self.effect = m[3]
        elif m[0] == 8:
            r[3] = {1: self.bright, 2: self.effect}[m[2]]
        elif m[0] == 0xA8:
            if m[1] == 1:
                r[2:4] = b"\0\1"
            elif m[1] == 5:
                r[2:4] = bytes([0, self.lights])
            elif m[1] == 9:
                r[2] = 0
                for i in range(m[3]):
                    r[3 + 3 * i:6 + 3 * i] = bytes(self.colors[m[2] + i])
            elif m[1] == 0x0A:
                r[2] = 0
                for i in range(m[3]):
                    self.colors[m[2] + i] = tuple(m[4 + 3 * i:7 + 3 * i])
        return bytes(r)


board = Board()


class Device:
    def __init__(self):
        self.replies = []

    def open_path(self, _):
        pass

    def write(self, m):
        if not board.plugged:
            return -1
        if len(m) != 33:
            board.bad.append(f"{len(m)} bytes")
        answer = board.answer(bytes(m[1:]))
        board.garble, wrong = max(0, board.garble - 1), board.garble > 0
        self.replies.append(bytes(32) if wrong else answer)
        return 33

    def read(self, _, __=0):
        return self.replies.pop(0) if self.replies else b""

    def close(self):
        pass


hid = types.ModuleType("hid")
hid.device = Device
hid.enumerate = lambda vendor=0, product=0: [{"vendor_id": 0x3434, "product_id": 0x1860, "usage_page": 0xFF60, "usage": 0x61, "path": b"pretend",
                                              "product_string": "Pretend", "release_number": 0x102}] if board.plugged and product == 0x1860 else []
sys.modules["hid"] = hid

import lastkey  # noqa: E402
import lights  # noqa: E402
import sound  # noqa: E402


class Keys:
    """No key of this PC is looked at."""

    def __init__(self, _):
        self.at, self.count, self.steps, self.typed, self.working, self.caps, self.num = time.perf_counter(), 0, 0, 0, True, False, True
        self.glow = lastkey.Glow()


class Mic:
    on = False

    def __init__(self, _):
        pass


class Ear:
    """In place of the PC's sound: bands is what plays now."""
    bands, open = None, False

    def __init__(self, stop, wanted, hear):
        def run():
            while not stop.is_set():
                self.open = bool(wanted() and Ear.bands)
                if self.open:
                    hear(Ear.bands)
                time.sleep(1 / 30)
        threading.Thread(target=run, daemon=True).start()


lights.LastKey, lights.Mic, sound.Ear = Keys, Mic, Ear


class Program:
    """The real program: its web server, its drawing loop and its message list."""

    def __init__(self, port):
        self.port = lights.PORT = port
        sys.argv = ["lights.py"]
        self.thread = threading.Thread(target=lights.main, daemon=True)
        self.thread.start()
        self.until(lambda: self.ask("/state"), "it does not start")

    def ask(self, path, body=None):
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            c.request("POST" if body is not None else "GET", path, None if body is None else json.dumps(body),
                      {"Content-Type": "application/json"} if body is not None else {})
            r = c.getresponse()
            text = r.read()
            return json.loads(text) if r.status == 200 and "json" in r.headers["Content-Type"] else r.status
        except OSError:
            return None

    def state(self):
        return self.ask("/state")

    def until(self, what, text, seconds=8):
        end = time.perf_counter() + seconds
        while not what():
            assert time.perf_counter() < end, f"{text}. State: { {k: v for k, v in (self.state() or {}).items() if k in ('look', 'problem', 'playing', 'paused', 'listening', 'unsaved', 'note')} }"
            time.sleep(0.03)

    def moves(self):
        """Do the keys change by themselves?"""
        was = list(board.colors)
        time.sleep(0.5)
        return sum(a != b for a, b in zip(was, board.colors)) > 20

    def quit(self):
        assert self.ask("/quit", {}) == {}
        self.thread.join(5)
        assert not self.thread.is_alive(), "it does not stop"
