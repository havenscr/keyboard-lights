"""The messages a Keychron V6 Ultra Hybrid understands, and the only ones this program may send.

check() refuses every message that is not on the list below, before it reaches the keyboard. Nothing on the list
writes to the keyboard's permanent memory: what this program changes is gone when the cable is pulled.
Two messages do save, 09 and A8 02. They are not here, and the tests make sure they stay out.

  python keyboard.py          check the list, no keyboard needed
  python keyboard.py read     ask the keyboard on the cable what it is. Changes nothing
"""
import sys

VENDOR = 0x3434           # Keychron
PRODUCT = 0x1860          # V6 Ultra Hybrid on the cable
USAGE_PAGE = 0xFF60
SIZE = 32
LIGHTS = 108
GROUP = 9                 # one message holds the colors of up to 9 neighboring keys
PER_KEY = 0x17            # the effect number of Keychron's "every key its own color"
FIXED = {bytes(m) for m in ([0x01], [0x08, 3, 1], [0x08, 3, 2], [0xA8, 1], [0xA8, 5], [0xA8, 7],
                            [0xC0])}  # battery question, only for firmware that knows it (docs/PROTOCOL.md)
seen_effects = set()      # effect numbers the keyboard itself reported: only these may be set again
seen_levels = set()       # and the brightness levels it reported


class Refused(Exception):
    pass


class BadReply(Exception):
    pass


class WrongKeyboard(Exception):
    pass


DARK = 0


def check(message):
    """Return the padded 32 byte message, or refuse it."""
    m = bytes(message)
    if m in FIXED:
        return m.ljust(SIZE, b"\0")
    # Whole-board brightness, not saved. 1 to 9 could look dead, so that needs an owner who had it that dark.
    # DARK is only for "Lights off when idle".
    if len(m) == 4 and m[:3] == bytes([0x07, 3, 1]) and (m[3] >= 10 or m[3] == DARK or m[3] in seen_levels):
        return m.ljust(SIZE, b"\0")
    # The per-key color effect, or the one the keyboard was on before. Not saved.
    if len(m) == 4 and m[:3] == bytes([0x07, 3, 2]) and (m[3] == PER_KEY or m[3] in seen_effects):
        return m.ljust(SIZE, b"\0")
    if len(m) >= 4 and m[0] == 0xA8 and 1 <= m[3] <= GROUP and m[2] + m[3] <= LIGHTS:
        if m[1] == 0x09 and len(m) == 4 or m[1] == 0x0A and len(m) == 4 + 3 * m[3]:
            return m.ljust(SIZE, b"\0")
    raise Refused("not on the allowed list: " + m.hex(" "))


def self_check():
    good = [[1], [0xC0], [8, 3, 1], [8, 3, 2], [0xA8, 1], [0xA8, 5], [0xA8, 7],
            [0xA8, 9, 0, 9], [0xA8, 9, 99, 9], [0xA8, 9, 107, 1],
            [7, 3, 1, DARK], [7, 3, 1, 10], [7, 3, 1, 255], [7, 3, 2, PER_KEY], [0xA8, 10, 0, 1, 1, 2, 3], [0xA8, 10, 99, 9] + [255] * 27]
    kept = set(seen_effects), set(seen_levels)
    seen_effects.clear()
    seen_levels.clear()
    for m in good:
        assert len(check(m)) == SIZE
    allowed = {bytes(m) for m in good}
    refused = 0
    # Every one and two byte message, plus near misses of the allowed ones.
    trial = [[a] for a in range(256)] + [[a, b] for a in range(256) for b in range(256)]
    trial += [[8, a, b] for a in range(256) for b in range(256)]
    trial += [[7, 3, a, b] for a in range(256) if a != 1 for b in (0, 10, 255)]
    trial += [[7, 3, 1, v] for v in range(1, 10)] + [[7, 3, 1, 50, 1], [7, 2, 1, 50], [7, 0, 1, 50]]
    trial += [[7, 3, 2, v] for v in range(256)] + [[a, 0, 0, 0] for a in range(256)]
    trial += [[5, 0, 0, 0, 0, 4], [6], [18, 0, 0, 28], [], [9, 3, 1], [9, 3], [9, 0, 0, 0], [0xA8, 2, 0, 0], [0xA8, 8, 1],
              [0xA8, 9, 0, 0], [0xA8, 9, 0, 10], [0xA8, 9, 100, 9], [0xA8, 9, 108, 1],
              [0xA8, 9, 0, 9, 0], [0xA8, 10, 0, 0], [0xA8, 10, 0, 1, 1, 2],
              [0xA8, 10, 0, 1, 1, 2, 3, 4], [0xA8, 10, 0, 10] + [0] * 30,
              [0xA8, 10, 100, 9] + [0] * 27, [1, 0], [0xC0, 1], [0xA8, 5, 1]]
    for m in trial:
        if bytes(m) in allowed:
            continue
        try:
            check(m)
        except Refused:
            refused += 1
        else:
            raise AssertionError("let through: " + bytes(m).hex(" "))
    seen_effects.add(5)
    seen_levels.add(4)
    assert check([7, 3, 2, 5]) and check([7, 3, 1, 4]), "what the keyboard reported must be allowed again"
    for m in ([7, 3, 2, 6], [7, 3, 1, 1]):
        try:
            check(m)
        except Refused:
            continue
        raise AssertionError("a value the keyboard never reported was let through")
    for seen, was in zip((seen_effects, seen_levels), kept):
        seen.clear()
        seen.update(was)
    print(f"messages OK: {len(good)} allowed, {refused} refused, none that saves")


def on_cable():
    """The V6 Ultra Hybrid keyboards that are plugged in."""
    import hid
    return [d for d in hid.enumerate(VENDOR, PRODUCT) if d["usage_page"] == USAGE_PAGE]


class Keyboard:
    """The keyboard on the USB cable."""

    def __init__(self):
        import hid
        found = on_cable()
        if len(found) != 1:
            raise WrongKeyboard("Two keyboards of this kind are plugged in. Unplug one of them.")
        self.info = found[0]
        self.dev = hid.device()
        self.dev.open_path(self.info["path"])
        try:
            self.hello()
        except Exception:
            self.dev.close()
            raise

    def hello(self):
        """Only questions. A keyboard that answers in another way is left alone."""
        self.drain()
        version, count = self.ask([0xA8, 1]), self.ask([0xA8, 5])
        if version[2:4] != bytes([0, 1]) or count[3] != LIGHTS:
            raise WrongKeyboard("This keyboard does not answer like a V6 Ultra Hybrid, so nothing was changed on it.")

    def close(self):
        self.dev.close()

    def drain(self):
        while self.dev.read(SIZE, 5):
            pass

    def ask(self, message):
        """Send one allowed message and return its checked 32 byte reply."""
        out = check(message)
        if self.dev.write(b"\0" + out) < 0:
            raise BadReply("write failed for " + bytes(message).hex(" "))
        reply = bytes(self.dev.read(SIZE, 500))
        same = 4 if out[0] == 0x07 else 3 if out[0] == 0x08 else 2 if out[0] == 0xA8 else 1
        if len(reply) != SIZE or reply[:same] != out[:same]:
            raise BadReply(f"sent {bytes(message).hex(' ')}, got {reply.hex(' ') or 'nothing'}")
        if out[0] == 0xA8 and out[1] in (0x05, 0x07, 0x09, 0x0A) and reply[2] != 0:
            raise BadReply(f"status not zero for {bytes(message).hex(' ')}: {reply.hex(' ')}")
        return reply

    def get_colors(self):
        colors = []
        for start in range(0, LIGHTS, GROUP):
            reply = self.ask([0xA8, 0x09, start, GROUP])
            colors += [tuple(reply[3 + 3 * i:6 + 3 * i]) for i in range(GROUP)]
        return colors

    def get_board(self):
        level = self.ask([0x08, 3, 1])[3]
        seen_levels.add(level)
        return level

    def set_board(self, value):
        self.ask([0x07, 3, 1, value])
        if self.get_board() != value:
            raise BadReply(f"whole-board brightness {value} was not taken")

    def get_effect(self):
        effect = self.ask([0x08, 3, 2])[3]
        seen_effects.add(effect)
        return effect

    def set_effect(self, effect=PER_KEY):
        self.ask([0x07, 3, 2, effect])

    def set_group(self, start, group):
        self.ask([0xA8, 0x0A, start, len(group)] + [v for hsv in group for v in hsv])


def read():
    kb = Keyboard()
    try:
        print(f"{kb.info['product_string']}  {VENDOR:04X}:{PRODUCT:04X}  release {kb.info['release_number']:04X}")
        for label, m in (("VIA version", [1]), ("brightness", [8, 3, 1]), ("effect", [8, 3, 2]), ("color version", [0xA8, 1]), ("lights", [0xA8, 5])):
            print(f"{label:14} {bytes(m).hex(' ').upper():9} -> {kb.ask(m)[:8].hex(' ').upper()}")
    finally:
        kb.close()


if __name__ == "__main__":
    self_check()
    if sys.argv[1:] == ["read"]:
        read()
