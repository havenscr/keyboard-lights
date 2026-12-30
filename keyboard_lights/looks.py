"""Where every key sits, what is printed on it, and the still looks that need no colors of yours.

KEYS holds [row, column, x, y, width] for every light, in the order the keyboard counts them."""
import colorsys
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYS = json.loads((HERE / "key-positions.json").read_text(encoding="utf-8"))
NAMES = (
    "Esc F1 F2 F3 F4 F5 F6 F7 F8 F9 F10 F11 F12 PrtSc Voice Light ○ △ □ ✕ "
    "` 1 2 3 4 5 6 7 8 9 0 - = Backspace Ins Home PgUp Num / * - "
    "Tab Q W E R T Y U I O P [ ] \\ Del End PgDn 7 8 9 + "
    "Caps A S D F G H J K L ; ' Enter 4 5 6 "
    "Shift Z X C V B N M , . / Shift ↑ 1 2 3 Enter "
    "Ctrl Win Alt Space Alt Win Fn Ctrl ← ↓ → 0 .").split()
SPECIAL = {(0, 0), (1, 13), (3, 0), (3, 12)}  # Esc, Backspace, Caps Lock, Enter
# The keys a hand looks for: F, J, numpad 5, the arrows and Del
LANDMARKS = {(3, 4), (3, 7), (4, 15), (5, 14), (5, 15), (5, 16), (3, 18), (2, 14)}
PINK, CYAN = (233, 194, 255), (129, 197, 234)


def look(letter):
    out = []
    for row, col, x, _, width in KEYS:
        spot = (row, col)
        if letter == "B":
            out.append(PINK if spot in SPECIAL else (24, 110, 190))
        elif letter == "C":
            out.append(PINK if spot in SPECIAL else CYAN if spot in LANDMARKS else (170, 255, 70))
        else:
            out.append((round(129 + 104 * (x + width / 2) / 22.65), 200, 255))
    return out


def light_named(name):
    """The light number of a key, by its number or by what is printed on it. "Num 7" is the 7 of the number pad."""
    if type(name) is int and 0 <= name < len(KEYS):
        return name
    text, pad = str(name).strip().lower(), False
    if text.startswith("num ") and len(text) > 4:
        text, pad = text[4:].strip(), True
    for n, (printed, key) in enumerate(zip(NAMES, KEYS)):
        if printed.lower() == text and (key[1] > 16 and key[0] > 0) == pad:
            return n
    if not pad:
        return next((n for n, printed in enumerate(NAMES) if printed.lower() == text), None)
    return None


def self_check():
    assert len(KEYS) == len(NAMES) == 108
    for letter in "BCD":
        colors = look(letter)
        assert len(colors) == 108 and all(len(c) == 3 and all(0 <= v <= 255 for v in c) for c in colors)
    assert NAMES[62] == "Caps" and NAMES[37] == "Num" and NAMES[14] == "Voice" and light_named("ins") == 34 == light_named(34)
    assert KEYS[light_named("Num 7")][1] > 16 > KEYS[light_named("7")][1] and light_named("nope") is None and light_named("Space") is not None
    assert all(0 <= v < 1.01 for v in colorsys.hsv_to_rgb(PINK[0] / 256, PINK[1] / 255, 1))
    print("keys OK: 108 lights, every key has a place and a name")


if __name__ == "__main__":
    self_check()
