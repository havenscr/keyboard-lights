"""Lights for the Keychron V6 Ultra Hybrid, drawn on this PC and picked on a page.

  python lights.py         start, then open http://127.0.0.1:8766/
  python lights.py open    start if it is not running, and open the page
  python lights.py quit    stop the running one; your own colors go back first
  python lights.py check   check everything, no keyboard needed

The moving looks are drawn here, so they stop when this program stops. Nothing is saved to the keyboard: every
message goes through the list in keyboard.py. The colors and the effect the keyboard had before go back on pause
and on exit.

It uses the USB cable. The 2.4 GHz receiver works only with firmware that takes lights over the radio, which
Keychron does not offer and this project does not hand out; my-keys.json switches it on for those who have it. The
keyboard's answers do not come back that way, so nothing is read there. To save the battery and let the keyboard
sleep, nothing is sent through the receiver from 9 minutes after the last key until the next one (lastkey.py).

Key effects: to notice them, this program asks Windows "is this key down?" for the trigger keys only (Backspace,
Escape, Ctrl, Delete, Print Screen, the arrows, B and A). It keeps no record of any key, and it does not ask about
the keys of an effect that is switched off.

Key glow is the one effect that sees every key. A pressed key is kept as a light number until its light has faded
(lastkey.py). It is painted after the picture for the page was taken, so it never leaves this program except as
light on the keyboard. Typing heat only counts key messages.
"""
import bisect
import collections
import colorsys
import ctypes
import functools
import http.client
import itertools
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import types
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import battery
import keyboard
import lastkey
import looks
import personal
import sound
from keyboard import GROUP, LIGHTS, PER_KEY, USAGE_PAGE, VENDOR, Keyboard, WrongKeyboard, check
from lastkey import LastKey
from looks import HERE, KEYS, look
from mic import Mic
from version import VERSION

PORT = 8766
FPS = 30
AIR_FPS = 20      # over the receiver; measured limit is about 33 full frames a second
SAVER_FPS = 10    # the battery saver "Moving lights"
QUIET = 9 * 60    # seconds without a key before the receiver goes silent; the keyboard turns its lights off at 10 minutes
MID = [(x + w / 2, y, w) for _, _, x, y, w in KEYS]
WIDTH = max(x + w / 2 for x, _, w in MID)
ROW_Y = sorted({y for _, y, _ in MID})


def blend(a, b, p):
    return a + (b - a) * min(1, max(0, p))


def noise(n):
    """Same number in, same 0 to 1 number out."""
    v = math.sin(n * 12.9898) * 43758.5453
    return v - math.floor(v)


def mix(a, b, p):
    """Fade color a into color b. p is 0 to 1."""
    p = min(1, max(0, p))
    x, y = (colorsys.hsv_to_rgb(h / 256, s / 255, v / 255) for h, s, v in (a, b))
    h, s, v = colorsys.rgb_to_hsv(*(i + (j - i) * p for i, j in zip(x, y)))
    return h * 256, s * 255, v * 255


# Each palette: three colors for the motion, a warm ground, a soft resting
# color so no key goes black, and the dots for the arcade.
PALETTES = {
    "synthwave": ("Synthwave", (129, 215, 255), (182, 225, 255), (233, 215, 255), (12, 230, 230), (180, 135, 95), (22, 165, 175)),
    "lava": ("Lava", (30, 235, 255), (248, 235, 255), (12, 245, 255), (4, 245, 230), (250, 170, 95), (24, 190, 185)),
    "ocean": ("Ocean", (126, 170, 255), (160, 235, 255), (108, 190, 255), (142, 235, 230), (158, 170, 95), (112, 150, 185)),
    "forest": ("Forest", (60, 190, 255), (100, 230, 255), (84, 215, 255), (44, 220, 220), (100, 175, 95), (44, 185, 185)),
    "candy": ("Candy", (140, 125, 255), (190, 115, 255), (236, 125, 255), (14, 130, 245), (190, 95, 115), (236, 120, 200)),
    "moonlight": ("Moonlight", (148, 50, 255), (165, 130, 255), (28, 35, 255), (24, 130, 235), (165, 75, 100), (24, 75, 185)),
    "cyberpunk": ("Cyberpunk", (40, 255, 255), (237, 245, 255), (132, 255, 255), (20, 255, 255), (167, 197, 95), (32, 206, 201)),
    "polar": ("Polar", (107, 210, 255), (141, 230, 255), (191, 194, 255), (110, 218, 214), (171, 187, 95), (104, 97, 224)),
    "blossom": ("Blossom", (240, 208, 255), (236, 133, 255), (238, 21, 255), (240, 163, 255), (236, 106, 95), (240, 65, 247)),
    "royal": ("Royal", (31, 229, 255), (198, 226, 255), (176, 226, 255), (26, 255, 255), (169, 184, 95), (28, 179, 217)),
    "halloween": ("Halloween", (18, 255, 255), (194, 226, 255), (6, 255, 255), (23, 255, 255), (189, 190, 95), (69, 206, 220)),
    "ae": ("AE", (17, 189, 255), (183, 163, 255), (128, 255, 200), (149, 224, 255), (128, 255, 95), (18, 150, 224)),
}
BUILT = dict(PALETTES)  # PALETTES also holds your own themes, and "mix": the theme you are changing now


def own_palette(name, colors):
    """A whole palette from four picked colors: three for the motion and one for the ground."""
    a, b, c, ground = [(h, s, max(v, 170)) for h, s, v in map(from_hex, colors)]
    return name, a, b, c, ground, (b[0], b[1] * 0.8, 95), (ground[0], ground[1] * 0.75, 205)


def dim(color, v):
    return color[0], color[1], v


def across(p, at):
    """The three palette colors as one blend, at 0 to 1."""
    return mix(p[1], p[2], at * 2) if at < 0.5 else mix(p[2], p[3], at * 2 - 1)


def sunset(t, p, o):
    """Dark sky to bright ground, with grid lines rolling toward you."""
    out = []
    for _, y, _ in MID:
        down = y / ROW_Y[-1]
        near = max(0, 1 - abs(down - (t * 0.35) % 1 * 1.5 + 0.2) / 0.16)
        sky = mix(dim(p[2], 110), dim(p[3], 175), down / 0.6) if down < 0.6 else mix(dim(p[3], 175), p[4], (down - 0.6) / 0.4)
        out.append(dim(o["line"], blend(90, 255, near)) if near > 0.35 else sky)
    return out


def aurora(t, p, o):
    """Slow clouds of the three palette colors."""
    out = []
    for x, y, _ in MID:
        x, y = x / o["size"], y / o["size"]
        a = math.sin(x * 0.33 + t * 0.50) + math.sin(y * 0.70 - t * 0.37 + x * 0.12)
        b = math.sin(x * 0.21 - t * 0.31 + y * 0.45)
        out.append(across(p, (a + b * 0.6 + 2.6) / 5.2))
    return out


def arcade(t, p, o):
    """A yellow muncher eats the dots, row by row, with three ghosts behind."""
    lane = WIDTH + 9
    pos = (t * 8) % (lane * len(ROW_Y))
    row, along = int(pos // lane), pos % lane
    ghosts = [(2.6, (0, 255, 255)), (4.6, (233, 200, 255)), (6.6, (129, 215, 255))]
    cast = [(0, o["muncher"])] + ghosts[:round(o["ghosts"])]
    out = []
    for x, y, w in MID:
        r = ROW_Y.index(y)
        go = x if r % 2 == 0 else WIDTH - x
        eaten = r < row or (r == row and go < along)
        color = o["rest"] if eaten else o["dots"]
        if r == row:
            for back, paint in cast:
                if abs(go - (along - back)) <= max(0.6, w / 2):
                    color = paint
                    break
        out.append(color)
    return out


def rain(t, p, o):
    """Bright pixels fall over the soft resting color and leave a fading trail."""
    out = []
    for x, y, _ in MID:
        col = int(x)
        speed, wait = 3.2 + 2.6 * noise(col + 1), (9 + 5 * noise(col + 40)) / o["amount"]
        fall = t * speed + wait * noise(col + 80)
        behind = (fall - ROW_Y.index(y)) % wait
        head = p[1] if noise(col * 7 + (fall - ROW_Y.index(y)) // wait) < 0.5 else p[3]
        if 0 <= behind < 1:
            out.append((head[0], head[1] * 0.88, 255))
        elif behind < 1 + o["trail"]:
            out.append(mix(dim(head, 215), o["rest"], (behind - 0.5) / (o["trail"] + 0.5)))
        else:
            out.append(o["rest"])
    return out


def ripple(t, p, o):
    """Rings spread, each from a new spot."""
    out = []
    for x, y, _ in MID:
        best, ring = 0, p[2]
        newest = int(t // o["every"])
        for n in range(newest - math.ceil(5.5 / o["every"]), newest + 1):
            age = t - n * o["every"]
            far = math.hypot(x - WIDTH * noise(n + 3), (y - 5.25 * noise(n + 17)) * 1.3)
            glow = max(0, 1 - abs(far - age * 4.5) / o["width"]) * max(0, 1 - age / 5.5)
            if glow > best:
                best, ring = glow, p[1 + n % 3]
        out.append(mix(o["rest"], ring, best * 1.2))
    return out


MINE = look("D")   # the keyboard's own colors, once read (use_own); they go back there on pause and exit
painted = MINE     # the same with the keys painted on the page; never sent to the keyboard's memory


def smooth(n, t):
    """noise() that glides from one number to the next as t grows."""
    i, f = math.floor(t), t - math.floor(t)
    f = f * f * (3 - 2 * f)
    return noise(n + i * 7.3) * (1 - f) + noise(n + (i + 1) * 7.3) * f


def campfire(t, p, o):
    """Flames of different heights lick up from the space bar row."""
    out = []
    for x, y, _ in MID:
        n, f = math.floor(x / 1.6), x / 1.6 - math.floor(x / 1.6)
        tall = (smooth(n * 3.1, t * 2.6) * (1 - f) + smooth((n + 1) * 3.1, t * 2.6) * f) * 5.2 * o["height"] + 1.1 + 0.5 * math.sin(t * 5 + x)
        heat = min(1, max(0, (tall - (ROW_Y[-1] - y)) / 2.6))
        out.append(mix(o["rest"], mix(p[3], p[4], heat * 1.3 - 0.3), heat * 1.8))
    return out


def waves(t, p, o):
    """Swells roll to the right, with pale foam on top."""
    out = []
    for x, y, _ in MID:
        a, b = x / o["size"], y / o["size"]
        s = math.sin(a * 0.62 - t * 1.7 + b * 0.55) * 0.6 + math.sin(a * 0.27 - t * 0.9 - b * 0.35) * 0.4
        c = mix(p[2], p[1], (s + 0.6) / 1.2)
        out.append(mix(c, WHITE, (s - 0.6) * 5))  # pure white: shade() turns almost white back into a deep color
    return out


def wheel(t, p, o):
    """The three colors turn around the middle of the keyboard."""
    out = []
    for x, y, _ in MID:
        dx, dy = x - WIDTH / 2, (y - ROW_Y[-1] / 2) * 1.9
        turn = (math.atan2(dy, dx) / math.tau * o["arms"] + math.hypot(dx, dy) * 0.05 - t * 0.16) % 1 * 3
        n = int(turn) % 3
        out.append(mix(p[1 + n], p[1 + (n + 1) % 3], turn - int(turn)))
    return out


def lamp(t, p, o):
    """Five slow blobs rise, sink and melt together."""
    blobs = [(WIDTH * (0.08 + 0.21 * n) + 1.2 * math.sin(t * 0.31 + n * 2), ROW_Y[-1] / 2 + 3.4 * math.sin(t * (0.33 + 0.07 * n) + n * 1.9),
              ((2.5 + 0.5 * math.sin(n * 5)) * o["size"]) ** 2) for n in range(5)]
    out = []
    for x, y, _ in MID:
        f = sum(r / ((x - bx) ** 2 + (y - by) ** 2 * 1.2 + 0.3) for bx, by, r in blobs)
        out.append(mix(o["rest"], across(p, min(1, max(0, f - 1.1) / 3)), (f - 0.85) * 2.6))
    return out


def storm(t, p, o):
    """Dark clouds drift. Now and then a bolt strikes, with a weaker one right after."""
    out, n = [], math.floor(t / o["every"])
    age, x0 = t - n * o["every"], 2 + (WIDTH - 5) * noise(n + 4)
    for x, y, _ in MID:
        c = mix(o["rest"], p[1], 0.3 + 0.3 * math.sin(x * 0.35 - t * 0.5 + math.sin(y + t * 0.3)))
        path = x0 + 1.5 * (noise(n * 9 + round(y * 2)) - 0.5) + 0.45 * y
        for a, strong in ((age, 1), (age - 0.35, 0.6)):
            if 0 <= a < 0.7 and y <= a * 60:
                c = mix(c, WHITE, (1 - a / 0.7) * strong * (1.9 - abs(x - path) * 0.9))
        out.append(c)
    return out


SPOTS = [(row, col) for row, col, *_ in KEYS]
CAPS = dict(zip(SPOTS, looks.NAMES))
ARROWS = ("↑", "←", "↓", "→")


def zones(t, p, o):
    """Each part of the keyboard has its own color."""
    def one(row, col):
        cap = CAPS[row, col]
        if col > 16:
            return p[4]
        if row and (col > 13 or cap in ARROWS):
            return p[3]
        if cap == "Space" or len(cap) == 1 and cap.isalpha():
            return p[2]
        return mix(p[1], p[2], 0.45) if row == 1 else p[1]
    return [one(*spot) for spot in SPOTS]


def games(t, p, o):
    """WASD and the arrows stand out, the keys around them a little, the rest is calm."""
    def one(row, col):
        cap = CAPS[row, col]
        if cap in ("W", "A", "S", "D", *ARROWS):
            return p[3]
        near = col < 14 and cap in {*"12345QERFGCXZ", "Space"} or (row, col) in ((2, 0), (4, 0), (5, 0))  # Tab, Shift, Ctrl
        return p[1] if near else o["rest"]
    return [one(*spot) for spot in SPOTS]


def wave(look_now, t, o):
    """Only Soft breathing moves the board's brightness. 1 is full."""
    return blend(o["low"], 1, (math.sin(t * 0.9) + 1) / 2) if look_now == "breathe" else 1


ROUTINES = {
    "sunset": ("Sunset grid", "Dark sky, bright ground, grid lines rolling toward you.", sunset),
    "aurora": ("Aurora", "Slow drifting clouds of color.", aurora),
    "arcade": ("Arcade chase", "Yellow muncher eats dots, three ghosts behind.", arcade),
    "rain": ("Pixel rain", "Bright pixels fall over a soft glow.", rain),
    "ripple": ("Neon ripple", "Rings spread out from a new spot.", ripple),
    "campfire": ("Campfire", "Flames rise from the bottom row. Best in Lava or Halloween.", campfire),
    "waves": ("Ocean waves", "Swells roll to the right with pale foam on top.", waves),
    "wheel": ("Color wheel", "The colors turn around the middle.", wheel),
    "lamp": ("Lava lamp", "Slow blobs rise, sink and melt together.", lamp),
    "storm": ("Thunderstorm", "Dark drifting clouds and a bolt now and then.", storm),
    "breathe": ("Soft breathing", "Your own colors. The whole board slowly dims and brightens.", lambda t, p, o: painted),
    "a": ("My colors", "What is stored in your keyboard. Any key can be painted over.", lambda t, p, o: painted),
    "b": ("Quiet", "Warm white, with Esc, Backspace, Caps Lock and Enter in pink.", lambda t, p, o, c=look("B"): c),
    "c": ("Landmarks", "Deep blue, the keys you hunt for in cyan and pink.", lambda t, p, o, c=look("C"): c),
    "d": ("Blend", "Cyan on the left to pink on the right.", lambda t, p, o, c=look("D"): c),
    "zones": ("Color zones", "Letters, numbers, arrows and number pad each get a color.", zones),
    "games": ("Game keys", "WASD and arrows stand out, the keys around them a little.", games),
}


HITS = ("kick", "snare", "highs")
WHITE = (0, 0, 255)


class Hits:
    """Finds kick, snare and highs in the 32 loudness numbers.

    A beat that came with the numbers is a kick, and so is a sudden rise of the bass; the beat alone
    misses kicks that come fast. Below the middle of the slider only strong ones count. A snare is a wide burst of noise that
    is still there one message later, which the click of a kick is not. Highs are
    short bursts at the top that fade at once; most sung "s" sounds hold on. Both are known one
    message late and dated back.
    """
    GAP = {"kick": 0.2, "snare": 0.13, "highs": 0.09}

    def __init__(self):
        self.past, self.at, self.wait = [], dict.fromkeys(HITS, -9.0), None
        self.show = dict.fromkeys(HITS, 0.0)  # how strong each part is now, 0 to 1, for the bar under the slider

    def take(self, name, at, gap):
        """True when this is a new hit."""
        if at - self.at[name] < gap:
            return False
        self.at[name] = at
        return True

    def find(self, now, bands, beat, sens):
        """The new hits as (name, time)."""
        db = [b / 4.25 for b in bands]
        old = self.past[-29:]
        self.past = old + [db]
        if len(old) < 8:
            return [("kick", now - beat / 1000)] if beat is not None and self.take("kick", now - beat / 1000, 0.2) else []
        usual = [sorted(col)[len(old) // 2] for col in zip(*old)]
        rise = [n - min(a, b) for n, a, b in zip(db, old[-1], old[-2])]
        over = [n - u for n, u in zip(db, usual)]
        middle = lambda v: sorted(v)[len(v) // 2]
        low = max(over[:8])
        parts = {"kick": max(rise[:8]), "snare": middle(rise[21:28]), "highs": middle(rise[28:])}
        for name, v in parts.items():
            self.show[name] = max(self.show[name] * 0.86, min(1, max(0, v) / 24))
        # Left of the middle a hit must stand out more and leave more room after the last one.
        calm = {n: max(0, 50 - sens[n]) / 50 for n in HITS}
        soft = max(0, sens["kick"] - 50) / 50
        need = {n: 1 + 2 * calm[n] if calm[n] else 2 ** ((50 - sens[n]) / 50) for n in HITS}
        gap = {n: self.GAP[n] + calm[n] for n in HITS}
        found = []

        if beat is not None:
            at = now - beat / 1000
            strong = max(max(n - u for n, u in zip(row[:8], usual)) for row in self.past[-5:])
            if strong >= 16 * calm["kick"] and self.take("kick", at, gap["kick"]):
                found.append(("kick", at))
        elif parts["kick"] > 14 - 8 * soft + 30 * calm["kick"] and low > 6 - 3 * soft + 14 * calm["kick"] and self.take("kick", now, gap["kick"]):
            found.append(("kick", now))

        if self.wait:
            name, at, was = self.wait
            self.wait = None
            left = middle(over[21:28]) if name == "snare" else middle(db[28:])
            if name == "snare" and left < was * 0.35:  # gone at once: a click, not a snare
                name = "highs" if parts["highs"] < 0 and parts["kick"] < 6 else None
            elif name == "highs" and left > was - 2:  # not fading: an "s", not a hit
                name = None
            if name and self.take(name, at, gap[name]):
                found.append((name, at))
        if now - self.at["snare"] < 0.1:  # its own tail
            return found
        noise_now = sorted(rise[21:28])
        if noise_now[3] > 7 * need["snare"] and noise_now[1] > 4 * need["snare"] and middle(over[21:28]) > 8 * need["snare"]:
            self.wait = ("snare", now, middle(over[21:28]))
        elif (parts["highs"] > 6 * need["highs"] and parts["highs"] > noise_now[3] + 1 and middle(over[28:]) > 3 * need["highs"]):
            self.wait = ("highs", now, middle(db[28:]))
        return found


class Music:
    """What is heard: the hits, and how loud each part of the sound is.

    It comes about 30 times a second, from sound.py or from Ridgeline (POST /music).
    When it stops, or the music does, the normal look comes back.
    """
    COLUMNS = 14

    def __init__(self):
        self.hits = {name: [] for name in HITS}  # (time, number) of the newest of each
        self.count, self.find = dict.fromkeys(HITS, 0), Hits()
        self.floods, self.levels, self.last = [], [0.0] * self.COLUMNS, 0.0
        self.top, self.want, self.heard, self.sounded = 60.0, [0.0] * self.COLUMNS, -9.0, -9.0
        self.flashes = []  # the snares that may flash white over a big area
        self.trail, self.bright = [], 0.0  # (time, loudness, share of highs) of the last seconds, and that share now
        self.moved = -9.0  # the last hit that shows
        self.loud, self.walked, self.stepped = 0.0, 0.0, 0.0  # how loud now, and how far the muncher and the water went

    def hear(self, now, bands, beat, o={}):
        """bands: 32 numbers, 0 to 255, low to high. beat: milliseconds since a beat, or None.
        o: the options of the effect that plays. True when there is a new hit it shows."""
        self.heard = now
        if max(bands) >= 8:
            self.sounded = now
        self.top = max(60, self.top * 0.998, max(bands))
        edge = [round(i * 32 / self.COLUMNS) for i in range(self.COLUMNS + 1)]
        gain = 2 ** ((o.get("sens", 50) - 50) / 50)
        self.want = [min(1, max(bands[a:b]) / self.top * gain) for a, b in zip(edge, edge[1:])]
        self.loud += (sum(self.want) / self.COLUMNS - self.loud) * 0.3
        self.bright += (max(self.want[9:]) - self.bright) * 0.12  # slow, or the river flickers
        self.trail = [t for t in self.trail if now - t[0] < 9] + [(now, min(1, max(0.1, self.loud * 1.25)), self.bright)]
        new = False
        found = self.find.find(now, bands, beat, {n: o.get(n + "_sens", 50) for n in HITS})
        found += self.soft(now, bands, found, o)
        for name, at in found:
            self.count[name] += 1
            self.hits[name] = [h for h in self.hits[name] if now - h[0] < 3][-7:] + [(at, self.count[name])]
            if o.get(name, name == "kick"):
                new, self.moved = True, at
            if name == "snare" and (not self.flashes or at - self.flashes[-1] > 0.34):
                self.flashes = [at]
            if name == lead(o) and (not self.floods or at - self.floods[-1][0] > 0.34):  # under three full sweeps a second
                self.floods = self.floods[-3:] + [(at, self.floods[-1][1] + 1 if self.floods else 1)]
        return new

    def soft(self, now, bands, found, o):
        """No drums for a second, as with a piano or strings: the big move follows the notes, or comes slowly by itself."""
        name, past = lead(o), self.find.past
        if name not in o or max(bands) < 8 or len(past) < 8 or any(o.get(n, n == "kick") for n, _ in found):
            return []
        note = max(n - was for n, was in zip(past[-1][6:24], past[-3][6:24])) > 4
        return [(name, now)] if now - self.moved > (0.9 if note else 1.6) else []

    def on(self, now):
        return now - self.heard < 2 and now - self.sounded < 3

    def pulse(self, now):
        """1 at a big hit, then fading. Never more than three a second."""
        return math.exp(-7 * max(0, now - self.floods[-1][0])) if self.floods else 0

    def walk(self, now, fast):
        """Keys walked so far: slow when the music is soft, quick when it is loud."""
        self.walked, self.stepped = self.walked + min(0.2, max(0, now - self.stepped)) * (1.5 + 8 * self.loud) * fast, now
        return self.walked

    def move(self, now, fast):
        """The bars jump up at once and fall slowly."""
        fall, self.last = min(0.2, max(0, now - self.last)) * 1.6 * fast, now
        self.levels = [max(w, had - fall) for w, had in zip(self.want, self.levels)]


def lead(o):
    """The hit that drives an effect with one big move: the first one that is on."""
    return next((n for n in HITS if o.get(n, n == "kick")), None)


def extra(o, name):
    """This hit is on, and the big move is another one's."""
    return o[name] and lead(o) != name


def sparks(now, o, m, colors, few=0.92):
    """Highs: single white keys for a moment."""
    if o["highs"]:
        for at, n in m.hits["highs"][-3:]:
            age = max(0, now - at)
            if age < 0.3:
                colors = [mix(c, WHITE, 1 if age < 0.16 else 0.45) if noise(i * 3 + n * 7.7) > few else c for i, c in enumerate(colors)]
    return colors


def burst(now, m, colors, paint, spot):
    """Snare: a small ring that is gone in half a second. spot(n) says where."""
    for at, n in m.hits["snare"][-3:]:
        age = max(0, now - at)
        if age < 0.55:
            (cx, cy), fade = spot(n), 1 - age / 0.55
            colors = [mix(c, paint, max(0, 1 - abs(math.hypot(x - cx, (y - cy) * 1.25) - age * 7) / 1.6) * fade * 2.6)
                      for c, (x, y, _) in zip(colors, MID)]
    return colors


def inks(p, rest):
    """The colors for kick and snare: pink and cyan in most themes, others where those would not show on the resting keys."""
    kick = p[3] if apart(p[3], rest) >= 0.25 else max(p[1:5], key=lambda c: apart(c, rest))
    snare = p[1] if min(apart(p[1], rest), apart(p[1], kick)) >= 0.25 else max((*p[1:5], WHITE), key=lambda c: min(apart(c, rest), apart(c, kick)))
    return kick, snare


def rings(now, p, o, m, fast):
    """Kick: a big ring from a new spot. Snare: a small burst. Highs: sparks."""
    out, (big, small) = [], inks(p, o["rest"])
    for x, y, _ in MID:
        color = o["rest"]
        for at, n in m.hits["kick"] if o["kick"] else ():
            age = max(0, now - at)
            far = math.hypot(x - WIDTH * (0.15 + 0.7 * noise(n + 3)), (y - 5.25 * noise(n + 17)) * 1.25)
            glow = max(0, 1 - abs(far - age * 7.5 * fast) / o["width"]) * max(0, 1 - age / 1.6)
            if glow:  # alone, the kick takes turns with two colors; with the snare on, that one has its own
                color = mix(color, small if n % 2 and not o["snare"] else big, glow * 1.6)
        out.append(color)
    if o["snare"]:
        out = burst(now, m, out, small, lambda n: (WIDTH * (0.12 + 0.76 * noise(n + 41)), 5.25 * noise(n + 59)))
    return sparks(now, o, m, out)


def bars(now, p, o, m, fast):
    """Bass on the left, highs on the right."""
    m.move(now, fast)
    out = []
    for x, y, _ in MID:
        level = m.levels[min(m.COLUMNS - 1, int(x / WIDTH * m.COLUMNS))] * len(ROW_Y)
        up = len(ROW_Y) - 1 - ROW_Y.index(y)
        out.append(mix(o["rest"], mix(p[1], p[3], up / (len(ROW_Y) - 1)), level - up))
    return out


def flood(now, p, o, m, fast):
    """Kick: a new color floods in, from the left, the right or the middle. Snare: a wide white stripe runs across.
    Highs: sparks. In between, waves of the last color roll through the new one: bigger when it is louder."""
    at, n = m.floods[-1] if m.floods else (now - 9, 0)
    front = max(0, now - at) * 45 * fast - 2
    order = (1, 2, 3, 4, 3, 2)  # back the way it came: the last color next to the first makes a muddy green
    was, new = p[order[(n - 1) % 6]], p[order[n % 6]]
    roll, size, out = m.walk(now, fast) * 0.5, 0.15 + 1.1 * m.loud, []
    for x, y, _ in MID:
        way = (x, WIDTH - x, abs(x - WIDTH / 2) * 2)[n % 3]
        water = math.sin(x * 0.75 - roll + y * 0.9) * 0.6 + math.sin(x * 0.31 + roll * 0.7 - y * 0.6) * 0.4
        out.append(mix(was, mix(new, was, (water + size - 0.75) * 1.6), (front - way) / 3 + 0.5))
    if extra(o, "snare"):
        for at, k in m.hits["snare"][-2:]:
            line = max(0, now - at) * 60 - 1
            line = line if k % 2 else WIDTH - line
            out = [WHITE if abs(x - line) < 1.5 else c for c, (x, _, _) in zip(out, MID)]
    return sparks(now, {**o, "highs": extra(o, "highs")}, m, out)


def muncher(now, p, o, m, fast):
    """He walks with the loudness and leaps on a kick, which sends a wave of color through the maze.
    Snare: the ghosts turn white and a ring bursts from him. Highs: dots spark."""
    lane, first = WIDTH + 9, lead(o)
    beats = m.hits[first] if first else []
    age = now - beats[-1][0] if beats else 9
    leaps = ((m.count[first] if first else 1) - 1 + min(1, max(0, age) * 7 * fast)) * 3
    pos = (m.walk(now, fast) + leaps) % (lane * len(ROW_Y))
    row, along = int(pos // lane), pos % lane
    here = (min(WIDTH, along) if row % 2 == 0 else WIDTH - min(WIDTH, along), ROW_Y[row])
    scared = extra(o, "snare") and m.hits["snare"] and now - m.hits["snare"][-1][0] < 0.35
    ghosts = [(2.6, (0, 255, 255)), (4.6, (233, 200, 255)), (6.6, (129, 215, 255))]
    cast = [(0, o["muncher"])] + [(back, WHITE if scared else paint) for back, paint in ghosts[:round(o["ghosts"])]]
    out, dots = [], []
    for x, y, w in MID:
        r = ROW_Y.index(y)
        go = x if r % 2 == 0 else WIDTH - x
        eaten = r < row or (r == row and go < along)
        color = o["rest"] if eaten else o["dots"]
        far = math.hypot(x - here[0], (y - here[1]) * 1.25)
        for at, n in beats[-3:]:
            old = max(0, now - at)
            if abs(far - old * 26 * fast) < 1.9 * max(0, 1 - old / 1.1):  # not mixed: cyan over the orange dots makes green
                color = p[3 if n % 2 else 1]
        dots.append(not eaten and r != row)
        if r == row:
            for back, paint in cast:
                if abs(go - (along - back)) <= max(0.6, w / 2):
                    color = paint
                    break
        out.append(color)
    if extra(o, "snare"):
        lit = burst(now, m, out, WHITE, lambda n: here)
        out = [a if ROW_Y.index(y) == row else b for a, b, (_, y, _) in zip(out, lit, MID)]
    lit = sparks(now, {**o, "highs": extra(o, "highs")}, m, out, 0.88)
    return [b if yes else a for a, b, yes in zip(out, lit, dots)]


def shapes(now, p, o, m, fast):
    """One shape per sound. Kick: a circle. Snare: a crossing X. Highs: ripples along the top like water.
    Bass: a glow on the bottom row."""
    (big, small), out = inks(p, o["rest"]), []
    water = p[4] if apart(p[4], o["rest"]) > 0.25 else WHITE
    high = 0.25 + 1.5 * math.exp(-3.2 * max(0, now - m.hits["highs"][-1][0])) if m.hits["highs"] else 0.25
    deep = WIDTH * 0.52 * max(m.want[:4]) ** 2
    for x, y, _ in MID:
        color = o["rest"]
        if y == ROW_Y[-1] and abs(x - WIDTH / 2) < deep:
            color = p[2]
        if o["highs"] and y < 0.35 + high * (1 + math.sin(x * 0.95 - now * 9 * fast)) * 0.85:
            color = water
        for at, n in m.hits["kick"][-2:] if o["kick"] else ():
            age = max(0, now - at) * fast
            far = math.hypot(x - WIDTH * (0.3 if n % 2 else 0.7), (y - 3.1) * 1.2)
            if age < 0.75 and abs(far - age * 11) < 1.25 * (1 - age / 0.95):
                color = big
        for at, n in m.hits["snare"][-2:] if o["snare"] else ():
            age, dx, dy = max(0, now - at) * fast, x - WIDTH * (0.22 + 0.56 * noise(n + 41)), (y - 2.9) * 1.25
            if age < 0.42 and abs(abs(dx) - abs(dy)) < 0.72 and age * 16 - 4.2 < math.hypot(dx, dy) < age * 16 + 1.6:
                color = small
        out.append(color)
    return out


def floor(now, p, o, m, fast):
    """Kick: every big tile gets a new color. Snare: every other tile flashes white. Highs: sparks."""
    at, n = m.floods[-1] if m.floods else (now - 9, 0)
    age, flash = max(0, now - at) * fast, extra(o, "snare") and m.flashes and 0 <= now - m.flashes[-1] < 0.13
    out = []
    for x, y, _ in MID:
        across, down = int(x / 2.27), ROW_Y.index(y) // 2
        turn = n if age > 0.12 * noise(across * 3 + down * 5) else n - 1
        color = p[1 + int(noise(across * 7 + down * 31 + turn * 13) * 4) % 4]
        out.append(WHITE if flash and (across + down) % 2 == 0 else color)
    return sparks(now, {**o, "highs": extra(o, "highs")}, m, out)


def river(now, p, o, m, fast):
    """The last seconds of sound flow from right to left. Louder is taller, from the middle out. More highs: the other color."""
    out, times, (high, low), middle = [], [t[0] for t in m.trail], inks(p, o["rest"]), (len(ROW_Y) - 1) / 2
    for x, y, _ in MID:
        i = bisect.bisect_right(times, now - (WIDTH - x) / 11 / fast) - 1
        loud, highs = m.trail[i][1:] if i >= 0 else (0, 0)
        lift = min(1, max(0, (loud - 0.32) / 0.42))  # most songs stay between those two
        tall = 0.4 + 2.2 * lift + (0.6 * (1 + math.sin(times[i] * 5)) if i >= 0 else 0)  # small waves, so an even sound moves too
        paint = mix(low, high, (highs - 0.3) / 0.35)
        out.append(mix(o["rest"], paint, (tall - abs(ROW_Y.index(y) - middle)) * 1.8))
    return out


def pads(now, p, o, m, fast):
    """Each drum owns a part: kick on the left, snare on the right of the letters, highs on the arrows and number pad."""
    big, small = inks(p, o["rest"])
    top = p[4] if apart(p[4], o["rest"]) > 0.25 else WHITE
    parts = (("kick", big, 3.6, 5.2, 0.42), ("snare", small, 10.9, 5.2, 0.42), ("highs", top, 18.9, 4.4, 0.2))
    out = []
    for x, y, _ in MID:
        name, paint, middle, size, life = parts[0 if x < 7.4 else 1 if x < 15.1 else 2]
        age = max(0, now - m.hits[name][-1][0]) * fast if o[name] and m.hits[name] else 9
        reach = size * (1 - age / life) ** 0.6 if age < life else 0
        out.append(mix(o["rest"], paint, (reach - math.hypot(x - middle, (y - 2.9) * 1.2)) / 1.4 + 0.4) if reach else o["rest"])
    return out


def fireworks(now, p, o, m, fast):
    """Kick: a rocket climbs and bursts into eight falling sparks. Snare: a small burst. Highs: glitter."""
    out = [o["rest"]] * len(MID)
    paints = [c for c in p[1:5] if apart(c, o["rest"]) > 0.25] or [WHITE]
    for at, n in m.hits["kick"][-4:] if o["kick"] else ():
        age, spot, top = max(0, now - at) * fast, WIDTH * (0.1 + 0.8 * noise(n * 3 + 5)), 1.6 + 1.6 * noise(n * 5 + 2)
        if age >= 1.3:
            continue
        if age < 0.16:
            dots = [(spot, 6.2 - (6.2 - top) * age / 0.16, 0.9)]
        else:
            old = age - 0.16
            far = 5.4 * (1 - math.exp(-4.5 * old))
            dots = [(spot + far * math.cos(j * math.pi / 4), top + far * 0.62 * math.sin(j * math.pi / 4) + 1.9 * old * old, 1.35) for j in range(8)]
            dots += [(spot, top, 2.8)] if old < 0.14 else []
        paint, fade = WHITE if age < 0.28 else paints[n % len(paints)], min(1, (1.3 - age) * 2.2)
        near = [max(1 - math.hypot(x - dx, (y - dy) * 1.1) / (size * 1.35) for dx, dy, size in dots) for x, y, _ in MID]
        out = [paint if v * 2.3 * fade > 0.5 else c for c, v in zip(out, near)]
    if o["snare"]:
        small = inks(p, o["rest"])[1]
        lit = burst(now, m, [o["rest"]] * len(MID), small, lambda n: (WIDTH * (0.12 + 0.76 * noise(n + 41)), 5.25 * noise(n + 59)))
        out = [small if apart(b, o["rest"]) > 0.12 else c for b, c in zip(lit, out)]  # not mixed: cyan over orange makes green
    return sparks(now, o, m, out)


MUSIC = {
    "rings": ("Rings", "Kick bursts a big ring, snare a small one, highs spark.", rings),
    "bars": ("Bars", "A sound meter. Bass left, highs right.", bars),
    "flood": ("Flood", "Kick floods in a new color, snare runs a white stripe, waves roll with the loudness.", flood),
    "muncher": ("Muncher", "Arcade chase. Runs with the loudness, leaps on a kick. Snare scares the ghosts.", muncher),
    "shapes": ("Shapes", "One shape per sound. Kick a circle, snare an X, highs ripple along the top, bass glows at the bottom.", shapes),
    "floor": ("Dance floor", "Big tiles change color on a kick. A snare flashes every other tile white.", floor),
    "river": ("Sound river", "The last seconds of sound flow from right to left. Louder is taller.", river),
    "pads": ("Drum pads", "Each drum owns a part. Kick left, snare right, highs on the arrows and number pad.", pads),
    "fireworks": ("Fireworks", "A kick sends up a rocket that bursts. Snares add small bursts, highs glitter.", fireworks),
}


# Options: key, label, kind, default, lowest, highest, step. A color's default is
# a place in the palette, or a fixed color.
# "hits" options have rows of their own in Ridgeline: a switch and a sensitivity per hit.
REST = [("rest", "Resting color", "color", 5)]
SENS = [("sens", "Sensitivity", "range", 50, 0, 100, 1)]
HIT = [o for n, words in (("kick", "Kick"), ("snare", "Snare"), ("highs", "Highs"))
       for o in ((n, words, "switch", True), (n + "_sens", words + " sensitivity", "range", 50, 0, 100, 1))]
OPTIONS = {
    "sunset": [("line", "Grid line color", "color", 1)],
    "aurora": [("size", "Cloud size", "range", 1, 0.4, 2.5, 0.05)],
    "arcade": REST + [("dots", "Dot color", "color", 6), ("muncher", "Muncher color", "color", (40, 255, 255)),
                      ("ghosts", "Ghosts", "range", 3, 0, 3, 1)],
    "rain": REST + [("amount", "Amount of rain", "range", 1, 0.3, 2.5, 0.1), ("trail", "Trail length", "range", 4, 0, 6, 0.5)],
    "ripple": REST + [("every", "Seconds between rings", "range", 2, 0.8, 6, 0.1), ("width", "Ring width", "range", 1.5, 0.8, 4, 0.1)],
    "rings": HIT + REST + [("width", "Ring width", "range", 1.7, 0.8, 4, 0.1)],
    "bars": SENS + REST,
    "flood": HIT,
    "shapes": HIT + REST,
    "floor": HIT,
    "river": SENS + REST,
    "pads": HIT + REST,
    "fireworks": HIT + REST,
    "muncher": HIT + REST + [("dots", "Dot color", "color", 6), ("muncher", "Muncher color", "color", (40, 255, 255)),
                       ("ghosts", "Ghosts", "range", 3, 0, 3, 1)],
    "breathe": [("low", "Dimmest point", "range", 0.35, 0.1, 1, 0.05)],
}
STRENGTH = ("strength", "Strength", "range", 1, 0.1, 1, 0.05)
for _name, _color in (("backspace", (4, 245, 255)), ("escape", (0, 240, 255)), ("blast", (233, 210, 255)), ("camera", (30, 25, 255))):
    OPTIONS[_name] = [("color", "Color", "color", _color), STRENGTH]
OPTIONS["campfire"] = REST + [("height", "Flame height", "range", 1, 0.4, 1.8, 0.1)]
OPTIONS["waves"] = [("size", "Wave size", "range", 1, 0.5, 2.5, 0.1)]
OPTIONS["wheel"] = [("arms", "Arms", "range", 2, 1, 4, 1)]
OPTIONS["lamp"] = REST + [("size", "Blob size", "range", 1, 0.6, 1.5, 0.05)]
OPTIONS["storm"] = REST + [("every", "Seconds between bolts", "range", 3.4, 2, 12, 0.2)]
OPTIONS["games"] = REST
OPTIONS["glow"] = [("color", "Color", "color", (233, 215, 255)), STRENGTH, ("fade", "Fade time", "range", 0.8, 0.2, 2.5, 0.1)]
OPTIONS["status"] = [("caps", "Caps", "color", (22, 255, 255)), ("num", "Num", "color", (0, 0, 255)), ("mic", "Mic", "color", (0, 255, 255)), STRENGTH,
                     *((n + "_off", f"{n.capitalize()}: light when off", "switch", False) for n in ("caps", "num", "mic"))]
OPTIONS["typing"] = [("color", "Color", "color", (8, 250, 255)), STRENGTH, ("warm", "Warm-up seconds", "range", 12, 1, 60, 1),
                     ("cool", "Cool-down seconds", "range", 6, 1, 60, 1), ("full", "Full heat at keys a second", "range", 8, 3, 14, 0.5)]


def from_hex(code):
    h, s, v = colorsys.rgb_to_hsv(*(int(code[i:i + 2], 16) / 255 for i in (1, 3, 5)))
    return h * 256, s * 255, v * 255


def to_hex(color):
    h, s, v = color
    return "#" + "".join(f"{round(c * 255):02x}" for c in colorsys.hsv_to_rgb((h % 256) / 256, s / 255, v / 255))


def options(name, palette, chosen):
    """The options of one look or effect, ready to use. palette is a name or a whole palette."""
    out, colors = {}, palette if isinstance(palette, tuple) else PALETTES[palette]
    for key, _, kind, default, *_ in OPTIONS.get(name, []):
        value = chosen.get(name, {}).get(key)
        if kind == "color":
            out[key] = from_hex(value) if value else colors[default] if isinstance(default, int) else default
        else:
            out[key] = default if value is None else value
    if "rest" in out:
        out["rest"] = dim(out["rest"], 95)
    return out


def hits_for_wall():
    """The rows of each music effect: id, name, on (None: no switch) and sensitivity."""
    out = {}
    for name in MUSIC:
        now = options(name, state["palette"], state["opts"])
        out[name] = [[n, n.capitalize(), now[n], now[n + "_sens"]] for n in HITS if n in now] or [["sens", "Sensitivity", None, now["sens"]]]
    return out


def options_for_page(name, palette, chosen):
    ready = options(name, palette, chosen)
    return {key: to_hex(dim(ready[key], 255) if key == "rest" else ready[key]) if kind == "color" else ready[key]
            for key, _, kind, *_ in OPTIONS.get(name, [])}


def valid_option(name, key, value):
    spec = next((o for o in OPTIONS.get(name, []) if o[0] == key), None)
    if spec is None:
        raise ValueError("no such option")
    if spec[2] == "color":
        if not (isinstance(value, str) and re.fullmatch("#[0-9a-fA-F]{6}", value)):
            raise ValueError("not a color")
        return value.lower()
    if spec[2] == "switch":
        if type(value) is not bool:
            raise ValueError("not a switch")
        return value
    value = float(value)
    if not spec[4] <= value <= spec[5]:
        raise ValueError("out of range")
    return value


STILL = {"a", "b", "c", "d", "zones", "games"}
SPOT = {(row, col): MID[i] for i, (row, col, *_) in enumerate(KEYS)}


def reach(spot, key):
    return math.hypot(key[0] - SPOT[spot][0], (key[1] - SPOT[spot][1]) * 1.2)


def blast(age, under, paint):
    """A shock wave from the Delete key that leaves cooling embers."""
    out = []
    for key, color in zip(MID, under):
        since = age - reach((2, 14), key) / 13
        if since > 0:
            color = mix(color, mix(paint, (paint[0] + 35, min(255, paint[1] * 1.14), paint[2]), since), math.exp(-2.6 * since))
        out.append(mix(color, (30, 40, 255), 1 - abs(since) / 0.12))
    return out


def camera(age, under, paint):
    """One soft white flash from the Print Screen key."""
    out = []
    for key, color in zip(MID, under):
        since = age - reach((0, 14), key) / 60
        out.append(mix(color, paint, min(since / 0.12, math.exp(-3 * (since - 0.12)))))
    return out


def heat(amount, under, paint):
    """Fire around Backspace. amount is 0 to 1 and grows the more you delete."""
    out = []
    for key, color in zip(MID, under):
        near = 1 - reach((1, 13), key) / (2 + 9 * amount)
        out.append(mix(color, mix(paint, (paint[0] + 28, paint[1] * 0.92, paint[2]), near), near * 1.6 * min(1, amount * 3)))
    return out


def escape(age, under, paint):
    """One red ring from Escape that fades before the middle of the board."""
    out = []
    for key, color in zip(MID, under):
        far = reach((0, 0), key)
        out.append(mix(color, paint, max(0, 1 - abs(far - age * 15) / 1.6) * max(0, 1 - far / 12)))
    return out


def glow(pressed, under, paint, fade):
    """pressed is {light: seconds since the press}. A short white flash, then the color fades."""
    out = list(under)
    for light, age in pressed.items():
        out[light] = mix(out[light], WHITE if age < min(0.1, fade / 4) else paint, 1.3 * (1 - age / fade))
    return out


def warm(amount, under, paint):
    """The whole board, 0 to 1."""
    return [mix(c, paint, 0.85 * amount) for c in under] if amount else under


def status(which, under, o):
    out = list(under)
    for name in which:
        out[STATUS[name]] = o[name]
    return out


STATUS = {"caps": 62, "num": 37, "mic": 14}  # light numbers of Caps Lock, Num Lock and the mute key
WORD = (70, 44, 47, 64)                      # K, E, Y, S: the made-up word behind the Try button


class Typing:
    """The heat of the board, 0 to 1, from the number of real presses alone. 12 steps, so a still look can rest.
    The faster you type the hotter it may get, and it takes warm seconds from cold to full, cool seconds back."""

    def __init__(self, now):
        self.rate, self.count, self.last, self.heat = 0.0, None, now, 0.0

    def step(self, count, now, o):
        passed, self.last = max(1e-3, now - self.last), now
        new = 0 if self.count is None else count - self.count
        self.count = count
        self.rate = self.rate * math.exp(-passed / 3) + new / 3  # presses a second
        goal = min(1, max(0, (self.rate - 1.5) / (o["full"] - 1.5)))
        self.heat = min(goal, self.heat + passed / o["warm"]) if goal > self.heat else max(goal, self.heat - passed / o["cool"])
        return round(12 * self.heat) / 12


EGGS = {
    "glow": ("Key glow", "Every key you press lights up. Never saved, and never shown on this page.", 1.8, lambda age, under, paint: glow(
        {k: age - n * 0.18 for n, k in enumerate(WORD) if 0 <= age - n * 0.18 < 1}, under, paint, 1)),
    "status": ("Status keys", "Caps Lock and Num Lock light while on. The key right of Print Screen lights while an app uses the mic. Each can be flipped.", 3.0,
               lambda age, under, paint: status(STATUS, under, options("status", state["palette"], state["opts"]))),
    "typing": ("Typing heat", "The board warms up while you keep typing, and cools when you stop. It only counts keys.", 3.0,
               lambda age, under, paint: warm(math.sin(math.pi * min(1, age / 3)), under, paint)),
    "backspace": ("Backspace heat", "Every Backspace. A small fire that grows the more you delete.", 0, heat),
    "escape": ("Escape ring", "Every Escape. One red ring from the Escape key.", 0.8, escape),
    "blast": ("Delete blast", "Press Ctrl+Delete. A shock wave bursts from the Delete key.", 3.0, blast),
    "camera": ("Camera flash", "Press Print Screen. One soft white flash.", 2.0, camera),
    "code": ("Secret code", "Press up, up, down, down, left, right, left, right, B, A. The arcade chase runs once.",
             (WIDTH + 9) * len(ROW_Y) / 24, lambda age, under, paint: arcade(
                 age * 3, PALETTES[state["palette"]], options("arcade", state["palette"], state["opts"]))),
    "surprise": ("Surprise", "The blast, flash or arcade plays by itself, every 15 to 40 minutes.", 0, None),
}
SHORT = {"code": "plays Arcade chase once", "surprise": "every 15 to 40 minutes"}  # for Ridgeline, where these have no settings
CTRL, DELETE, PRINT, BACK, ESC = 0x11, 0x2E, 0x2C, 0x08, 0x1B
EVERY = {"backspace", "escape", "glow", "status", "typing"}  # these fire on every press, over every look
CODE = [0x26, 0x26, 0x28, 0x28, 0x25, 0x27, 0x25, 0x27, 0x42, 0x41]


class Triggers:
    """Turns key states into easter eggs. is_down(key) says if a key is down now."""

    def __init__(self, is_down):
        self.is_down, self.held, self.step, self.at = is_down, {}, 0, 0.0

    def pressed(self, key):
        was, self.held[key] = self.held.get(key, False), self.is_down(key)
        return self.held[key] and not was

    def look(self, now, on):
        found = None
        if on["blast"] and self.pressed(DELETE) and self.is_down(CTRL):
            found = "blast"
        if on["camera"] and self.pressed(PRINT):
            found = "camera"
        if not on["code"]:
            self.step = 0
            return found
        if self.step and now - self.at > 2:
            self.step = 0
        arrows = [k for k in (0x26, 0x28, 0x25, 0x27) if self.pressed(k)]
        # B and A are looked at only after the eight arrows were right.
        letters = [k for k in (0x42, 0x41) if self.step >= 8 and self.pressed(k)]
        for key in arrows + letters:
            if key == CODE[self.step]:
                self.step += 1
            elif not (key == 0x26 and self.step == 2):  # a third up still counts as two
                self.step = 1 if key == 0x26 else 0
            self.at = now
            if self.step == len(CODE):
                self.step, found = 0, "code"
        if self.step < 8:
            self.held.pop(0x42, None)
            self.held.pop(0x41, None)
        return found


class Effects:
    """Decides which key effects show now and paints them over the look."""

    def __init__(self, is_down, now):
        self.keys, self.last = Triggers(is_down), now
        self.heat, self.escaped = 0.0, -9.0
        self.egg, self.began, self.surprise = None, 0.0, now + random.uniform(900, 2400)
        self.shown = {}  # glow, status or typing, started with a Try button: when

    def start(self, name, now):
        if name == "backspace":
            self.heat = 0.9
        elif name == "escape":
            self.escaped = now
        elif name in ("glow", "status", "typing"):
            self.shown[name] = now
        else:
            self.egg, self.began = name, now

    def paint(self, now, colors, still, on, speed=0, lit=()):
        """speed: how fast you type, 0 to 1. lit: which status keys are on."""
        passed, self.last = now - self.last, now
        self.shown = {n: at for n, at in self.shown.items() if now - at < EGGS[n][2]}
        if speed:
            o = options("typing", state["palette"], state["opts"])
            colors = warm(speed * o["strength"], colors, o["color"])
        for name, at in self.shown.items():
            colors = play_egg(name, now - at, colors)
        if lit:
            o = options("status", state["palette"], state["opts"])
            colors = [mix(a, b, o["strength"]) for a, b in zip(colors, status(lit, colors, o))]
        self.heat *= math.exp(-2.2 * passed)
        if on["backspace"]:
            if self.keys.pressed(BACK):
                self.heat += 0.25
            elif self.keys.held[BACK]:
                self.heat += 3 * passed
            self.heat = min(1, self.heat)
        if on["escape"] and self.keys.pressed(ESC):
            self.escaped = now
        want = self.keys.look(now, on) if still else None
        if now > self.surprise:
            self.surprise = now + random.uniform(900, 2400)
            ready = [n for n in ("blast", "camera", "code") if on[n]]
            if still and on["surprise"] and ready:
                want = want or random.choice(ready)
        if want and self.egg is None:
            self.start(want, now)
        if self.egg and now - self.began >= EGGS[self.egg][2]:
            self.egg = None
        if self.egg:
            colors = play_egg(self.egg, now - self.began, colors)
        if now - self.escaped < EGGS["escape"][2]:
            colors = play_egg("escape", now - self.escaped, colors)
        return play_egg("backspace", self.heat, colors) if self.heat > 0.02 else colors


def windows_is_down(key):
    return bool(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000)


def play_egg(name, at, under):
    """Paint one effect with its own color and strength."""
    o = options(name, state["palette"], state["opts"])
    over = EGGS[name][3](at, under, o.get("color"))
    strength = o.get("strength", 1)
    return over if strength == 1 else [mix(a, b, strength) for a, b in zip(under, over)]


def scaled(colors, bright):
    return [(round(h) % 256, round(s), round(v * bright)) for h, s, v in colors]


@functools.lru_cache(maxsize=30000)
def shade(h, s, v, tone):
    """The upper half of the dark to light master.

    50 is normal: deep, dark colors. 75 is the palette as drawn, 100 is
    nearly white. Below 50 the color stays and board_level() dims the board.
    """
    if tone <= 75:
        down = min(1, (75 - tone) / 25)
        return h, s + (255 - s) * 0.8 * down if s else 0, v * (1 - 0.65 * down)
    return mix((h, s, v), (h, 0, 255), 0.85 * (tone - 75) / 25)


def board_level(bright, tone, wave):
    """Whole-board brightness, 15 to 255. The keyboard ignores brightness per key."""
    dark = 0.25 + 0.75 * min(1, tone / 50)
    return max(15, round(255 * (bright * dark * wave) ** 1.8))


def power(colors, level):
    """How much light the keys give, for the battery log: 1 is one full color on every key, white is 3."""
    return level / 255 * sum(3 - s / 255 * (1 + abs(h / 256 * 6 % 2 - 1)) for h, s, _ in colors) / len(colors)


def picture(colors, level):
    """What the keys show: every key at the board's brightness, kept readable on a screen."""
    v = 255 * max(0.3, (level / 255) ** (1 / 2.2))
    return [(h, s, v) for h, s, _ in colors]


@functools.lru_cache(maxsize=30000)
def for_led(h, s, v, depth):
    parts = colorsys.hsv_to_rgb((h % 256) / 256, s / 255, 1)
    h, s, _ = colorsys.rgb_to_hsv(*(p ** (1 + 1.6 * depth) for p in parts))
    deep = 255 * (v / 255) ** (1 + 0.7 * depth)
    return h * 256, s * 255, max(deep, min(v, 40))  # dim keys stay lit


def for_leds(colors, depth):
    """Correct screen colors for the key lights.

    A screen makes the weaker parts of a color much darker than their numbers
    say; the key lights do not, so the same numbers look pale and too bright.
    depth 0 changes nothing, 0.75 is about what a screen does, 1 is deeper.
    """
    return [for_led(*c, depth) for c in scaled(colors, 1)]


def frame(name, t, bright, palette="synthwave", chosen={}):
    return scaled(ROUTINES[name][2](t, PALETTES[palette], options(name, palette, chosen)), bright)


# Not in Documents: Windows ransomware protection blocks a background Python there.
SETTINGS = personal.FOLDER / "settings.json"
state = {"look": "a", "palette": "synthwave", "bright": 1.0, "speed": 1.0, "depth": 1, "tone": 50, "eggs_on": True, "eggs": {n: True for n in EGGS},
         "opts": {}, "music": "rings", "playing": False, "home": None, "board": 0, "paused": False, "listen": True, "idle": 10, "smooth": True, "listening": False, "note": "", "problem": "", "quiet": False, "unsaved": "", "battery": None, "cable": False, "frame": MINE,
         "themes": {}, "mix": None, "scenes": {}, "paint": {}, "stamp": 0,
         "each": {}}  # brightness, speed, color depth and dark to light of every look you used
lock = threading.Lock()
music = Music()
sent_at = -99.0  # when another program, such as Ridgeline, last sent its sound here
mine = personal.load_keys(Path("nowhere"))  # what is on your keys; main() reads the real one
own_effect = None  # the effect the keyboard was on before; None: its own lights were never read
own_back = False   # True: the keyboard shows its own lights for sure, so they may be read again
picked = threading.Event()  # a look, theme or scene was chosen: leave any built-in effect of the keyboard
wake = threading.Event()  # a beat arrived: draw now, not at the next frame
undo = []  # the painted keys before each of the last 20 strokes
frozen = ""  # why nothing may be saved: the settings file could not be read, and must not be lost
play = []  # an easter egg asked for by the page's Try button


def valid(ask):
    """Keep the settings that make sense. Raises on anything else."""
    new = {}
    if "look" in ask:
        if ask["look"] not in ROUTINES:
            raise ValueError("no such look")
        new["look"] = ask["look"]
    if "palette" in ask:
        if ask["palette"] not in PALETTES:
            raise ValueError("no such palette")
        new["palette"] = ask["palette"]
    if "music" in ask:
        if ask["music"] not in MUSIC:
            raise ValueError("no such music effect")
        new["music"] = ask["music"]
    for name, low, high in (("bright", 0.1, 1), ("speed", 0.25, 3), ("depth", 0, 1), ("tone", 0, 100)):
        if name in ask:
            new[name] = min(high, max(low, float(ask[name])))
    if "opts" in ask:
        new["opts"] = {n: {k: valid_option(n, k, v) for k, v in o.items() if k in {s[0] for s in OPTIONS.get(n, [])}}
                       for n, o in ask["opts"].items()}
    if "opt" in ask:  # one change: name, key, value; no value means back to normal
        name, key, value = ask["opt"]
        mine = {k: v for k, v in state["opts"].get(name, {}).items() if k != key}
        if value is not None:
            mine[key] = valid_option(name, key, value)
        new["opts"] = {**state["opts"], name: mine}
    if "paused" in ask:
        new["paused"] = ask["paused"] is True
    if "listen" in ask:
        new["listen"] = ask["listen"] is True
    if "idle" in ask:
        if type(ask["idle"]) is not int or ask["idle"] not in battery.IDLES:
            raise ValueError("no such time")
        new["idle"] = ask["idle"]
    if "smooth" in ask:
        new["smooth"] = ask["smooth"] is True
    if "eggs_on" in ask:
        new["eggs_on"] = ask["eggs_on"] is True
    if "eggs" in ask:
        new["eggs"] = {n: ask["eggs"].get(n, state["eggs"][n]) is True for n in EGGS}
    return new


def valid_sound(ask):
    """32 loudness numbers and maybe a beat. Raises on anything else."""
    bands, beat = ask.get("bands"), ask.get("beat")
    if not isinstance(bands, list) or len(bands) not in (0, 32) or not all(type(b) is int and 0 <= b <= 255 for b in bands):
        raise ValueError("bands")
    if beat is not None and (type(beat) not in (int, float) or not 0 <= beat <= 1000):
        raise ValueError("beat")
    return bands or [0] * 32, beat


HEX = re.compile("#[0-9a-fA-F]{6}")
NUMBERS = ("bright", "speed", "depth", "tone")
KEEP = ("look", "palette", *NUMBERS, "eggs_on", "eggs", "opts", "music", "themes", "mix", "scenes", "paint", "each", "listen", "idle", "smooth")
MOST = 12  # own themes, and scenes


def valid_name(text):
    text = " ".join(text.split())
    if not 1 <= len(text) <= 24 or not text.isprintable():
        raise ValueError("name")
    return text


def valid_colors(colors):
    if not isinstance(colors, list) or len(colors) != 4 or not all(isinstance(c, str) and HEX.fullmatch(c) for c in colors):
        raise ValueError("four colors")
    return [c.lower() for c in colors]


def valid_mix(m):
    return None if m is None else {"from": str(m["from"]), "name": valid_name(m["name"]), "colors": valid_colors(m["colors"])}


def valid_paint(light, color):
    if int(light) not in range(LIGHTS) or not (color is None or isinstance(color, str) and HEX.fullmatch(color)):
        raise ValueError("no such key or color")
    return int(light), color and color.lower()


def valid_scene(s):
    """Every part must be there. The palette may be an own theme that is gone: then its colors are in mix."""
    good = valid({k: s[k] for k in ("look", "music", "opts", *NUMBERS)})
    return {"name": valid_name(s["name"]), "palette": str(s["palette"]), "mix": valid_mix(s["mix"]), **good}


def use_themes():
    """Call it after a change to themes or mix. PALETTES is replaced, never changed, so a reader sees a whole one."""
    global PALETTES
    new = {**BUILT, **{n: own_palette(*t) for n, t in state["themes"].items()}}
    if state["mix"]:
        if state["mix"]["from"] not in new:  # its theme was deleted; the page needs a tile to open the editor on
            state["mix"] = {**state["mix"], "from": "synthwave"}
        new["mix"] = own_palette(state["mix"]["name"], state["mix"]["colors"])
    PALETTES, state["stamp"] = new, state["stamp"] + 1
    if state["palette"] not in new:
        state["palette"] = "synthwave"


def use_paint():
    global painted
    painted = [from_hex(state["paint"][i]) if i in state["paint"] else c for i, c in enumerate(MINE)]
    state["stamp"] += 1


def use_own(colors, effect, bright, back):
    """The lights that belong to this keyboard. Call it with the lock held."""
    global MINE, own_effect, own_back
    MINE, own_effect, own_back, state["home"] = [tuple(c) for c in colors], effect, back, bright
    keyboard.seen_effects.add(effect)
    keyboard.seen_levels.add(bright)
    use_paint()


def looks_only(opts):
    """The options of looks and music effects, without those of key effects."""
    return {n: o for n, o in opts.items() if o and n not in EGGS}


def is_on(scene):
    same = all(scene[k] == state[k] for k in ("look", "music", *NUMBERS)) and looks_only(scene["opts"]) == looks_only(state["opts"])
    mixed = state["mix"] and scene["mix"] and state["mix"]["colors"] == scene["mix"]["colors"]
    return bool(same and (mixed if state["palette"] == "mix" else scene["palette"] == state["palette"]))


def scene_from_now(name):
    mix_now = state["mix"] if state["palette"] == "mix" else None
    if state["palette"] in state["themes"]:  # its own copy of the colors, in case the theme is deleted later
        title, colors = state["themes"][state["palette"]]
        mix_now = {"from": "synthwave", "name": title, "colors": colors}
    return {"name": name, "palette": state["palette"], "mix": mix_now, "opts": looks_only(state["opts"]),
            **{k: state[k] for k in ("look", "music", *NUMBERS)}}


def act(ask):
    """Scenes, own themes and painted keys. Raises ValueError or KeyError before anything is changed."""
    themes, scenes = state["themes"], state["scenes"]
    if "mix" in ask:
        colors, old = valid_colors(ask["mix"]), state["mix"] if state["palette"] == "mix" else None
        state["mix"] = {"from": old["from"] if old else state["palette"], "name": old["name"] if old else PALETTES[state["palette"]][0], "colors": colors}
        state["palette"] = "mix"
        use_themes()
    if "mix_undo" in ask and state["mix"]:
        state["palette"], state["mix"] = state["mix"]["from"], None
        use_themes()
    if "theme_add" in ask:
        name = valid_name(ask["theme_add"])
        if state["palette"] != "mix" or len(themes) >= MOST:
            raise ValueError("nothing changed, or too many themes")
        new = "own" + uuid.uuid4().hex[:8]  # never used twice, so a scene cannot meet the wrong theme
        state["themes"] = {**themes, new: [name, state["mix"]["colors"]]}
        state["palette"], state["mix"] = new, None
        use_themes()
    if "theme_keep" in ask:
        old = state["mix"]["from"] if state["mix"] else ""
        state["themes"] = {**themes, old: [themes[old][0], state["mix"]["colors"]]}
        state["palette"], state["mix"] = old, None
        use_themes()
    if "theme_name" in ask:
        old, name = ask["theme_name"]
        state["themes"] = {**themes, old: [valid_name(name), themes[old][1]]}
        use_themes()
    if "theme_del" in ask:
        themes[ask["theme_del"]]
        state["themes"] = {n: t for n, t in themes.items() if n != ask["theme_del"]}
        use_themes()
    if "scene_add" in ask:
        name = valid_name(ask["scene_add"])
        if len(scenes) >= MOST:
            raise ValueError("too many scenes")
        state["scenes"] = {**scenes, uuid.uuid4().hex[:8]: scene_from_now(name)}
    if "scene_keep" in ask:
        old = ask["scene_keep"]
        state["scenes"] = {**scenes, old: scene_from_now(scenes[old]["name"])}
    if "scene_name" in ask:
        old, name = ask["scene_name"]
        state["scenes"] = {**scenes, old: {**scenes[old], "name": valid_name(name)}}
    if "scene_del" in ask:
        scenes[ask["scene_del"]]
        state["scenes"] = {n: x for n, x in scenes.items() if n != ask["scene_del"]}
    if "scene" in ask:
        x = scenes[ask["scene"]]
        known = x["palette"] in BUILT or x["palette"] in themes
        state.update({k: x[k] for k in ("look", "music", *NUMBERS)})
        state["opts"] = {**{n: o for n, o in state["opts"].items() if n in EGGS}, **x["opts"]}
        state["mix"] = None if known else x["mix"]
        state["palette"] = x["palette"] if known else "mix"
        use_themes()
    if "paint" in ask:
        lights, color = ask["paint"]
        new = dict(valid_paint(n, color) for n in lights)
        undo[:] = undo[-19:] + [state["paint"]]
        state["paint"] = {n: c for n, c in {**state["paint"], **new}.items() if c}
        use_paint()
    if "paint_undo" in ask and undo:
        state["paint"] = undo.pop()
        use_paint()


def load():
    """Each setting is checked by itself. A bad one falls back alone, and the file is copied aside first."""
    global frozen
    bad = []

    def read(path):
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise ValueError("not settings")
        return saved

    def each(saved, name):
        """The parts of one group. A group of the wrong kind counts as bad."""
        part = saved.get(name, {})
        if isinstance(part, dict):
            return part.items()
        bad.append(name)
        return ()

    def take(name, step):
        try:
            step()
        except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError):
            bad.append(name)

    try:
        saved = read(SETTINGS)
    except FileNotFoundError:
        return
    except ValueError:
        bad.append("the whole file")
        try:
            saved = read(SETTINGS.with_name("settings.last-good.json"))
        except (OSError, ValueError):
            saved = {}
    except OSError as e:
        frozen = f"Your saved choices could not be read, so nothing is saved now. Restart the light program. ({type(e).__name__})"
        state["unsaved"] = frozen
        return
    for n, t in each(saved, "themes"):
        take("themes", lambda: state["themes"].update({n: [valid_name(t[0]), valid_colors(t[1])]}))
    take("mix", lambda: state.update(mix=valid_mix(saved.get("mix"))))
    use_themes()
    for n, c in each(saved, "paint"):
        take("paint", lambda: state["paint"].update([valid_paint(n, c or "none")]))
    use_paint()
    for n, x in each(saved, "scenes"):
        take("scenes", lambda: state["scenes"].update({n: valid_scene(x)}))
    for n, o in each(saved, "opts"):
        take("opts", lambda: state["opts"].update(valid({"opts": {n: o}})["opts"]))
    for n, x in each(saved, "each"):
        take("each", lambda: state["each"].update({valid({"look": n})["look"]: valid({k: x[k] for k in NUMBERS})}))
    for k in KEEP:
        if k in saved and k not in ("themes", "mix", "paint", "scenes", "opts", "each"):
            take(k, lambda: state.update(valid({k: saved[k]})))
    try:
        aside = SETTINGS.with_name(f"settings.bad-{time.strftime('%Y%m%d-%H%M%S')}.json" if bad else "settings.last-good.json")
        shutil.copyfile(SETTINGS, aside)
        if bad:
            state["unsaved"] = f"Some saved choices could not be read ({', '.join(sorted(set(bad)))}). The old file is kept as {aside.name}."
    except OSError as e:
        if bad:
            frozen = f"Some saved choices could not be read, so nothing is saved now. ({type(e).__name__})"
            state["unsaved"] = frozen


to_save = threading.Event()


def save():
    """Your choices go to the disk a moment later, so the lights never wait for it."""
    to_save.set()


def keep_saving():
    """A slider that moves makes many changes: they are written together."""
    last = False
    while not last:
        to_save.wait()
        to_save.clear()
        last = stop.wait(0.3)
        write_settings()


def write_settings():
    """Write a new file, then swap it in, so a crash cannot leave half a file. Call it without the lock."""
    if frozen:
        state["unsaved"] = frozen
        return
    with lock:
        text = json.dumps({k: state[k] for k in KEEP})
    new = SETTINGS.with_name("settings.new.json")
    try:
        SETTINGS.parent.mkdir(exist_ok=True)
        with new.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())  # on the disk before the swap, so a power cut cannot leave an empty file
        for again in (0.02, 0.05, None):  # a virus scanner may hold the old file for a moment
            try:
                os.replace(new, SETTINGS)
                break
            except PermissionError:
                if again is None:
                    raise
                time.sleep(again)
        state["unsaved"] = ""
    except OSError as e:
        state["unsaved"] = f"Your choices work now but could not be saved for next time. ({type(e).__name__})"


stop = threading.Event()


def send(kb, shown, colors):
    for start in range(0, LIGHTS, GROUP):
        group = colors[start:start + GROUP]
        if group != shown[start:start + GROUP]:
            kb.set_group(start, group)
            shown[start:start + GROUP] = group


@functools.lru_cache(maxsize=20000)
def on_led(h, s):
    return colorsys.hsv_to_rgb((h % 256) / 256, s / 255, 1)


def apart(a, b):
    """How different two key colors look, 0 to 1. Brightness per key does not count on this keyboard."""
    return max(abs(x - y) for x, y in zip(on_led(*a[:2]), on_led(*b[:2])))


class Air:
    """The keyboard through the 2.4 GHz receiver. Send only: no answer ever comes back, and a lone message is
    lost now and then. Each frame sends at most CAP messages of 9 neighboring keys, those with the biggest visible
    change first. That is half the traffic of sending every key, at the same frame rate. A key that came to rest is
    sent once more, and repeat() goes around the whole board."""
    PRODUCT = 0xD028
    GAP = 0.004  # seconds between messages; with no gap the receiver drops most of them
    CAP = 6

    def __init__(self):
        import hid
        found = [d for d in hid.enumerate(VENDOR, self.PRODUCT) if d["usage_page"] == USAGE_PAGE]
        if len(found) != 1:
            raise WrongKeyboard("Plug the keyboard in with its cable, or plug in its receiver.")
        self.dev = hid.device()
        self.dev.open_path(found[0]["path"])
        self.start()
        self.battery = battery.Battery.on(VENDOR, self.PRODUCT, SETTINGS.with_name("battery.csv"))

    def start(self):
        self.free, self.turn, self.again, self.board_at, self.sent = 0.0, 0, 0.0, 0.0, 0
        self.late, self.twice, self.last = [0] * LIGHTS, {}, None  # frames a key waits, keys to send once more, last picture

    def close(self):
        self.dev.close()
        self.battery.close()

    def tell(self, message):
        wait = self.free - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        if self.dev.write(b"\0" + check(message)) < 0:
            raise SystemExit("the receiver is gone")
        self.sent += 1
        self.free = time.perf_counter() + self.GAP

    def set_group(self, start, group):
        self.tell([0xA8, 0x0A, start, len(group)] + [v for hsv in group for v in hsv])

    def set_board(self, value):
        self.tell([0x07, 3, 1, value])

    def set_effect(self, effect=PER_KEY):
        self.tell([0x07, 3, 2, effect])

    def frame(self, shown, colors, now):
        small = 0.02 if colors != self.last else 0  # while it moves, nobody sees 2 percent; at rest every key gets exact
        self.last = colors
        need = []
        for i, (old, new) in enumerate(zip(shown, colors)):
            off = 0 if old == new else 1 if old is None else apart(old, new)
            self.late[i] = self.late[i] + 1 if off > small else 0
            need.append(off * off * (1 + self.late[i] / 2) if off > small else 1e-6 if now - self.twice.get(i, now) > 0.15 else 0)
        for _ in range(self.CAP):
            sums = [0, *itertools.accumulate(need)]
            start = max(range(LIGHTS - GROUP + 1), key=lambda s: sums[s + GROUP] - sums[s])
            if sums[start + GROUP] - sums[start] < 1e-7:
                break
            self.set_group(start, colors[start:start + GROUP])
            for i in range(start, start + GROUP):
                if shown[i] != colors[i]:
                    self.twice[i] = now
                elif need[i]:
                    self.twice.pop(i, None)
                shown[i], need[i] = colors[i], 0

    def repeat(self, colors, board, now):
        """One group four times a second, so every key within 3 seconds. The color mode and the brightness every 3
        seconds: a keyboard that wakes up or was switched on shows its own effect, and misses what was sent just then."""
        if now - self.again > 0.2:
            self.again, start = now, self.turn * GROUP
            self.turn = (self.turn + 1) % (LIGHTS // GROUP)
            self.set_group(start, colors[start:start + GROUP])
        if board and now - self.board_at > 3:
            self.board_at = now
            self.set_effect()
            self.set_board(board)


LIT_AGAIN = 594    # seconds without a key when the brightness comes back: just before the keyboard turns its lights off itself
asked_at = -99.0  # when a page last changed something: that counts like a key for "Lights off when idle"


def is_dark(now, keys):
    """Lights off when idle, sooner than the keyboard does it by itself. While music plays too: 2 minutes means 2 minutes."""
    return keys.working and state["idle"] < 10 and now - max(keys.at, asked_at) > state["idle"] * 60


def is_quiet(now, keys):
    return keys.working and now - keys.at > QUIET or is_dark(now, keys)  # not working: keep sending, as before


known = {"left": None}  # what the battery log says; read beside the drawing, because a long log takes a moment


def dark_step(age, dark, since, idle_over):
    """What to send while the lights are off: 0, a brightness to leave it with, or None for nothing.
    dark: how often 0 was sent, since: seconds since the last of these messages. More than once, and not at once, because the
    radio can be gone for a moment. Just before the keyboard turns its lights off by itself the brightness goes back:
    later it takes none, and it must not stay black with another PC or over Bluetooth."""
    if idle_over and age < QUIET:
        return keyboard.DARK if dark < 5 and since > 2 else None
    return min(state["home"], state["board"] or 255) if dark and LIT_AGAIN <= age < LIT_AGAIN + 5 and since > 1.5 else None


def read_log():
    global known
    known = battery.history(SETTINGS.with_name("battery.csv"))


@functools.lru_cache(maxsize=64)
def usual_light(name, palette, opts, depth, tone, bright, stamp):
    """The average light of a look, from 12 moments of it, drawn as draw() does it. stamp: painted keys can change it."""
    o, moments = options(name, palette, json.loads(opts)), [3 + 2.3 * i for i in range(12)]
    return sum(power(for_leds([shade(*c, max(50, tone)) for c in scaled(ROUTINES[name][2](t, palette, o), 1)], depth), board_level(bright, tone, wave(name, t, o))) for t in moments) / 12


heard_light = collections.deque(maxlen=24)  # (when, effect, its colors): the music effect of the last 2 minutes of music


def music_light(name, depth, tone, bright):
    """The average light of a music effect as it really was just now, or None: it depends on the song, so it cannot be known before."""
    seen = [c for at, n, c in list(heard_light) if n == name and time.perf_counter() - at < 600]
    return sum(power(for_leds([shade(*c, max(50, tone)) for c in x], depth), board_level(bright, tone, 1)) for x in seen) / len(seen) if seen else None


def hours_for_page():
    """Hours left with the lights as they are set now, and how many hours each saver time gives over 10 minutes."""
    k = known
    if k["left"] is None:
        return {"left": None}
    with lock:
        now, palette, opts = dict(state), PALETTES[state["palette"]], json.dumps(state["opts"], sort_keys=True)
    light = music_light(now["music"], now["depth"], now["tone"], now["bright"])
    if light is None:
        light = usual_light(now["look"], palette, opts, now["depth"], now["tone"], now["bright"], now["stamp"])
    ten = battery.hours_now(k, light, 10)
    return {"left": battery.hours_now(k, light, now["idle"]), "saves": {n: round(battery.hours_now(k, light, n) - ten, 1) for n in battery.IDLES}}


def cable_is_in():
    return bool(keyboard.on_cable())


def connect():
    """The keyboard on the cable, or the receiver where my-keys.json says so."""
    if cable_is_in():
        return Keyboard()
    if not mine["radio"]:
        raise WrongKeyboard("Plug the keyboard in with its USB cable. Its lights cannot be changed over Bluetooth or 2.4 GHz.")
    if own_effect is None:
        raise WrongKeyboard("Plug the keyboard in with its USB cable once, so its own colors can be read.")
    return Air()


def keep_own(colors, effect, bright, back):
    personal.save_own(colors, effect, bright, back, SETTINGS.parent)
    with lock:
        use_own(colors, effect, bright, back)


def take_over(kb):
    """Before the first change. The keyboard's own lights are read the first time, and whenever they were back for sure,
    because you may have changed them in Launcher or with the Fn keys. At any other time the keyboard may still show
    a picture of this program, so nothing is taken over."""
    if own_effect is not None and not own_back:
        return
    own = (MINE, own_effect, state["home"]) if isinstance(kb, Air) else (kb.get_colors(), kb.get_effect(), kb.get_board())
    try:
        keep_own(*own, False)
    except OSError as e:
        raise WrongKeyboard(f"Your own colors could not be saved on this PC, so nothing was changed on the keyboard. ({type(e).__name__})")


def give_back(kb):
    """The keyboard's own colors, effect and brightness. Twice over the air, where nobody can say it arrived."""
    if own_effect is None:
        return  # nothing was changed yet
    for _ in range(2 if isinstance(kb, Air) else 1):
        send(kb, [None] * LIGHTS, MINE)
        kb.set_effect(own_effect)
        kb.set_board(state["home"])
    if not isinstance(kb, Air):
        try:
            keep_own(MINE, own_effect, state["home"], True)
        except OSError:
            pass  # they are back; the next start just does not read them again


def give_back_at_last(kb=None):
    """The end of the program. Some tries, because Launcher may be talking to the keyboard too."""
    ends = time.perf_counter() + 4  # Windows waits 5 seconds when it shuts down
    while time.perf_counter() < ends:
        try:
            kb = kb or connect()
            give_back(kb)
            print("Your own colors were sent." if isinstance(kb, Air) else "Your own colors are back." if kb.get_colors() == MINE else "Colors differ. Unplug and replug.")
            break
        except WrongKeyboard:  # no keyboard to give them to
            break
        except (Exception, SystemExit):
            if kb:
                kb.close()
            kb = None
            time.sleep(0.3)
    if kb:
        kb.close()


def heard(bands, beat=None):
    """32 loudness numbers of this moment, from sound.py or from another program."""
    with lock:
        hit = music.hear(time.perf_counter(), bands, beat, options(state["music"], state["palette"], state["opts"]))
    if hit:
        wake.set()


def may_listen():
    """Own ears, but not while another program sends its sound."""
    return state["listen"] and not state["paused"] and time.perf_counter() - sent_at > 3


def own_numbers(before, given=()):
    """Every look keeps its own sliders. A look seen for the first time starts with those of the last one.
    Call it after a change, with the lock held. given: the sliders the change itself set."""
    each = {before["look"]: {k: before[k] for k in NUMBERS}, **state["each"]}
    if state["look"] != before["look"]:
        state.update({k: v for k, v in each.get(state["look"], {}).items() if k not in given})
    state["each"] = {**each, state["look"]: {k: state[k] for k in NUMBERS}}


def next_look():
    """The light key: the next moving look, in the order of the page."""
    moving = [n for n in ROUTINES if n not in STILL]
    with lock:
        if not state["paused"]:
            before = dict(state)
            state["look"] = moving[(moving.index(state["look"]) + 1) % len(moving)] if state["look"] in moving else moving[0]
            own_numbers(before)
            save()
            picked.set()


def draw():
    kb, shown, board, t, last, looked = None, [], 0, 0.0, time.perf_counter(), 0.0
    changed = own_effect is not None and not own_back  # the keyboard may show a picture of this program
    blended = 0.0  # 0 is the normal look, 1 is the music effect
    effects, typing, mic = Effects(windows_is_down, last), Typing(last), Mic(stop)
    on_page, no_keys = Effects(lambda key: False, last), {n: False for n in EGGS}  # what the page may show: see below
    keys, steps, own = LastKey(VENDOR), 0, 0  # own: how often to send the per-key color mode
    dark, dark_at = 0, -99.0  # how often "lights off" was sent, and when last
    ear = sound.Ear(stop, may_listen, heard)
    while not stop.is_set():
        now = time.perf_counter()
        passed = now - last
        t, last = t + passed * state["speed"], now
        while steps < keys.steps:
            steps += 1
            next_look()
        keys.glow.switch(state["eggs_on"] and state["eggs"]["glow"] and not state["paused"])  # first: it must work even if drawing fails
        problem = ""
        try:
            with lock:  # settings change only with the lock held, so one picture never mixes two of them
                name, opts, colors_now = state["look"], state["opts"], PALETTES[state["palette"]]
                o = options(name, colors_now, opts)
                colors = ROUTINES[name][2](t, colors_now, o)
                breath = wave(name, t, o)
                state["playing"], state["listening"] = music.on(now), ear.open
                blended = min(1, max(0, blended + (3 if state["playing"] else -1.5) * passed))
                if blended:
                    dance = MUSIC[state["music"]][2](now, colors_now, options(state["music"], colors_now, opts), music, state["speed"])
                    if blended == 1 and (not heard_light or now - heard_light[-1][0] > 5):
                        heard_light.append((now, state["music"], scaled(dance, 1)))
                    colors = dance if blended == 1 else [mix(a, b, blended) for a, b in zip(colors, dance)]
                level = board_level(state["bright"], state["tone"], blend(breath, 1, blended))
                if play:
                    name_now = play.pop()
                    effects.start(name_now, now)
                    on_page.start(name_now, now)
                on = {n: state["eggs_on"] and yes for n, yes in state["eggs"].items()}
                mic.wanted, keys.heat = on["status"], on["typing"]
                flip = options("status", colors_now, opts)
                lit = [n for n, yes in (("caps", keys.caps), ("num", keys.num), ("mic", mic.on)) if on["status"] and yes != flip[n + "_off"]]
                speed = typing.step(keys.typed, now, options("typing", colors_now, opts))
                # The page and other programs never see which key you press: not the key effects, and not the glow further down.
                seen = on_page.paint(now, colors, False, no_keys, 0, lit)
                colors = effects.paint(now, colors, name in STILL and not blended, on, speed if on["typing"] else 0, lit)
                state["frame"] = scaled(picture([shade(*c, state["tone"]) for c in scaled(seen, 1)], level), 1)
                colors = [shade(*c, state["tone"]) for c in scaled(colors, 1)]
                colors = [(h, s, 255) for h, s, _ in scaled(for_leds(colors, state["depth"]), 1)]
                g = options("glow", colors_now, opts)
                pressed = keys.glow.now(now, g["fade"])
                if pressed:
                    ink = for_led(*g["color"], state["depth"])
                    lit_up = glow({k: max(0, now - at) for k, at in pressed.items()}, colors, (ink[0], ink[1], 255), g["fade"])
                    colors = [(h, s, 255) for h, s, _ in scaled([mix(a, b, g["strength"]) for a, b in zip(colors, lit_up)], 1)]
        except Exception as e:  # keep going, so your own colors still go back to the keyboard at the end
            problem = f"The light program could not draw this look. Pick another one. ({type(e).__name__})"
            keys.glow.now(now, 0)
        try:
            if state["paused"]:
                state["problem"] = ""
                # Sent over the air, nobody can say it arrived. Once the cable is in, as Launcher needs, make sure.
                if changed or own_effect is not None and not own_back and cable_is_in():
                    try:
                        kb = kb or connect()
                        give_back(kb)
                        changed = False
                    except (Exception, SystemExit) as e:  # try again until it worked
                        state["problem"] = "Your own colors are not back yet. " + (str(e) if isinstance(e, WrongKeyboard) else "Check the cable, and close Keychron Launcher for a moment.")
                if kb:
                    kb.close()
                    kb = None
                stop.wait(1 if changed or not own_back else 0.3)
                continue
            if problem:  # Pause still works above, and the last good picture stays on the keys
                state["problem"], looked = problem, 0.0
                stop.wait(0.3)
                continue
            if kb is None:
                kb, shown, looked = connect(), [None] * LIGHTS, 0.0
                picked.set()
                state["cable"] = not isinstance(kb, Air)  # by cable the keyboard does not tell its battery level
                take_over(kb)
                changed, board = True, None
            air = isinstance(kb, Air)
            if picked.is_set() and not (air and is_quiet(now, keys)):
                picked.clear()
                own = 2 if air else 1  # over the air a lone message can get lost
            if own:
                own -= 1
                kb.set_effect()
                shown, looked = [None] * LIGHTS, looked if air else 0.0
            if now - looked > 2 and air:
                looked, state["problem"] = now, ""
                if cable_is_in():
                    kb.battery.write("radio.csv", "cable")  # it charges now, so the estimate starts a new stretch
                    kb.close()
                    kb = None
                    continue
            elif now - looked > 2:
                looked = now
                ready = kb.ask([8, 3, 2])[3] == PER_KEY
                if ready and state["problem"]:
                    shown = [None] * LIGHTS
                state["problem"] = "" if ready else (
                    "The keyboard is on a built-in effect. Pick any look here to bring your own colors back.")
            state["quiet"] = air and is_quiet(now, keys)
            if state["quiet"]:
                shown, board = [None] * LIGHTS, None  # send everything again after the next key
                picked.set()
                level = dark_step(now - keys.at, dark, now - dark_at, is_dark(now, keys))
                if level is not None:
                    kb.set_board(level)
                    dark, dark_at = dark + (level == keyboard.DARK), now
            elif not state["problem"]:
                dark, dark_at = 0, -99.0
                if air:
                    kb.frame(shown, colors, now)
                else:
                    send(kb, shown, colors)
                if level != board:
                    kb.set_board(level)
                    board = state["board"] = level
                if air:
                    kb.repeat(colors, board, now)
                    if kb.battery.step(kb.tell, now, now - keys.at, keys.count, kb.sent, power(colors, level),
                                       f"look {state['music'] if state['playing'] else name},idle {state['idle']},smooth {int(state['smooth'])}"):
                        state["battery"] = {"percent": kb.battery.percent, "at": round(kb.battery.at)}
                        threading.Thread(target=read_log, daemon=True).start()
        except (Exception, SystemExit) as e:
            state["problem"] = str(e) if isinstance(e, WrongKeyboard) else (  # of others only the kind: the text can hold colors
                f"No answer from the keyboard. Check the cable, and close Keychron Launcher. ({type(e).__name__})")
            if kb:
                kb.close()
            kb = None
            stop.wait(1)
        wake.wait(max(0, 1 / (FPS if not isinstance(kb, Air) else AIR_FPS if state["smooth"] else SAVER_FPS) - (time.perf_counter() - now)))
        wake.clear()
    if changed:
        give_back_at_last(kb)
    elif kb:
        kb.close()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows, reuse would let two copies run at once


def about():
    """What a page needs to draw the controls."""
    return {"version": VERSION, "names": mine["names"], "keys": [k[2:] for k in KEYS],
            "routines": [[n, r[0], r[1]] for n, r in ROUTINES.items()],
            "palettes": [[n, p[0], [p[1], p[2], p[3], p[4]]] for n, p in PALETTES.items() if n != "mix"],
            "music": [[n, r[0], r[1]] for n, r in MUSIC.items()],
            "still": sorted(STILL),
            "options": OPTIONS,
            "eggs": [[n, e[0], e[1], bool(e[3])] + ([SHORT[n]] if n in SHORT else []) for n, e in EGGS.items()],
            "eggs_note": "The first five work over every look, the rest over still looks."}


@functools.lru_cache(maxsize=90)
def preview(name, palette, chosen, stamp=0):
    """A few seconds of one look for the page's small pictures: 8 frames a second, 6 hex letters per key.

    palette is a name or a whole palette. stamp is only there so newly painted keys are drawn again."""
    colors, o, out, m = palette if isinstance(palette, tuple) else PALETTES[palette], options(name, palette, {name: json.loads(chosen)}), [], Music()
    for i in range(1 if name in STILL else 56 if name == "breathe" else 40):  # 56: one whole breath
        now = 100 + i / 8
        if name in ROUTINES:
            shown = ROUTINES[name][2](now, colors, o)
        else:  # made-up music: a kick every half second, a snare after every other one, highs between, bass louder than the highs
            m.loud = 0.45
            m.want = [0.95 if i % 4 == 0 else 0.5] * 5 + [0.4] * 9
            m.trail = m.trail[-40:] + [(now, 0.25 + 0.6 * abs(math.sin(i * 0.45)), abs(math.sin(i * 0.2)))]
            for part, yes in (("snare", i % 8 == 6), ("highs", i % 4 == 2)):
                if yes:
                    m.count[part] += 1
                    m.hits[part] = m.hits[part][-7:] + [(now, m.count[part])]
                    m.flashes = [now] if part == "snare" else m.flashes
            m.levels = [abs(math.sin(i * 0.45 + c * 0.7)) * (1 - 0.5 * c / m.COLUMNS) for c in range(m.COLUMNS)]
            if i % 4 == 0:
                m.count["kick"] += 1
                m.hits["kick"] = m.hits["kick"][-7:] + [(now, m.count["kick"])]
                m.floods = m.floods[-3:] + [(now, m.count["kick"])]
            shown = MUSIC[name][2](now, colors, o, m, 1)
        level = board_level(1, 50, wave(name, now, o))
        out.append("".join(to_hex(dim(c, 255 * max(0.25, (level / 255) ** 0.7)))[1:] for c in shown))
    return out


def previews():
    with lock:
        colors, opts, stamp = PALETTES[state["palette"]], state["opts"], state["stamp"]
    return {n: preview(n, colors, json.dumps(opts.get(n, {}), sort_keys=True), stamp if n in ("a", "breathe") else 0) for n in (*ROUTINES, *MUSIC)}


def now_for_page():
    hours = hours_for_page() if state["battery"] else {}
    with lock:
        out = {k: v for k, v in state.items() if k not in ("scenes", "themes", "paint", "each")}
        if out["battery"]:
            out["battery"] = {**out["battery"], **hours}
        return {**out, "options": {n: options_for_page(n, state["palette"], state["opts"]) for n in OPTIONS},
                "scenes": [[n, x["name"], is_on(x)] for n, x in state["scenes"].items()],
                "themes": [[n, *t] for n, t in state["themes"].items()],
                "swatch": [to_hex(c) for c in PALETTES[state["palette"]][1:5]],
                "painted": len(state["paint"]), "can_undo": bool(undo),
                "hits": hits_for_wall(), "hearing": {**music.find.show, "sens": max(music.want)} if state["playing"] else {}}


class Page(BaseHTTPRequestHandler):
    protocol_version, timeout, disable_nagle_algorithm = "HTTP/1.1", 30, True  # Ridgeline keeps one line open

    def reply(self, code, body=b"", kind="application/json"):
        if code != 200:
            self.close_connection = True  # a refused message may still have unread text on the line
        self.send_response(code)
        if code != 200:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")  # no other web page may put this one under its own buttons
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def ours(self):
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if not self.ours():
            return self.reply(403)
        if self.path == "/":
            html = (HERE / "lights.html").read_text(encoding="utf-8").replace("/*INFO*/null", json.dumps(about()).replace("<", "\\u003c"))  # a theme name must not end the script
            return self.reply(200, html.encode(), "text/html; charset=utf-8")
        if self.path == "/about":
            return self.reply(200, json.dumps(about()).encode())
        if self.path == "/previews":
            return self.reply(200, json.dumps(previews()).encode())
        if self.path == "/state":
            return self.reply(200, json.dumps(now_for_page()).encode())
        if self.path == "/battery":
            return self.reply(200, json.dumps({**battery.history(SETTINGS.with_name("battery.csv")), **hours_for_page()}).encode())
        self.reply(404)

    def do_POST(self):
        # The JSON type makes a browser block this call from any other web page.
        if not self.ours() or self.path not in ("/set", "/music", "/quit") or self.headers.get("Content-Type") != "application/json":
            return self.reply(403)
        try:
            ask = json.loads(self.rfile.read(min(int(self.headers["Content-Length"]), 1000)))
            if self.path == "/quit":
                self.reply(200, b"{}")
                threading.Thread(target=self.server.shutdown).start()
                return
            if self.path == "/music":
                global sent_at
                bands, beat = valid_sound(ask)
                sent_at = time.perf_counter()
                return self.reply(200, heard(bands, beat) or b"{}")
            global asked_at
            asked_at = time.perf_counter()
            with lock:
                before, steps, new = {k: state[k] for k in (*KEEP, "paused")}, undo[:], valid(ask)
                try:
                    state.update(new)
                    if "palette" in new and new["palette"] != "mix" and state["mix"]:
                        state["mix"] = None  # another theme was picked
                        use_themes()
                    act(ask)
                    own_numbers(before, NUMBERS if "scene" in ask else new)
                except Exception:  # a refused request changes nothing
                    state.update(before)
                    undo[:] = steps
                    use_themes()
                    use_paint()
                    raise
                if any(before[k] != state[k] for k in KEEP):
                    save()
            if ask.keys() & {"look", "palette", "scene"}:
                picked.set()
            if "play" in ask:
                if not EGGS[ask["play"]][3]:
                    raise ValueError("nothing to play")
                play[:] = [ask["play"]]
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            return self.reply(400)
        self.reply(200, b"{}")

    def log_message(self, *_):
        pass


def check_hits():
    """Made-up drums: each part is told from the others, and each slider and switch does its own job."""
    bed = [120] * 8 + [70] * 24
    kick, click = [230] * 8 + [70] * 24, [230] * 8 + [70] * 10 + [190] * 14
    snare = [120] * 8 + [90] * 10 + [200] * 14
    fading, hat = [120] * 8 + [80] * 10 + [150] * 14, [120] * 8 + [70] * 20 + [170] * 4
    parts = {"kick": [kick, kick, bed], "click": [click, kick, bed], "snare": [snare, fading, bed], "highs": [hat, bed, bed],
             "s": [hat, hat, hat]}

    def hear(plan, every, **o):
        """plan: parts in turn, one each `every` messages. The hits found, by name."""
        m, now = Music(), 10.0
        for _ in range(20):
            now += 1 / FPS
            m.hear(now, bed, None, o)
        start = now
        for name in plan * 4:
            for i in range(every):
                now += 1 / FPS
                m.hear(now, parts[name][i] if i < 3 else bed, 33 if name in ("kick", "click") and i == 1 else None, o)
        return m.count, m, now, now - start

    for name, found in (("kick", "kick"), ("click", "kick"), ("snare", "snare"), ("highs", "highs"), ("s", None)):
        count = hear([name], 12)[0]
        assert count == {h: 4 if h == found else 0 for h in HITS}, (name, count)
    song = ["kick", "highs", "snare", "highs"]
    assert hear(song, 6)[0] == {"kick": 4, "snare": 4, "highs": 8}, hear(song, 6)[0]
    none = {**dict.fromkeys(HITS, False), "kick": True}
    for o, least, most in ((none, 4, 9), ({**none, "kick": False, "snare": True}, 4, 9), (dict.fromkeys(HITS, False), 0, 0)):
        m = Music()  # ten seconds of a held chord: the first hit that is on moves gently
        for i in range(10 * FPS):
            m.hear(10 + i / FPS, bed, None, o)
        assert least <= sum(m.count.values()) == m.count[lead(o) or "kick"] <= most, (o, m.count)
    for name in HITS:  # calm finds fewer of its own part and as many of the others
        usual, calm = hear(song, 5)[0], hear(song, 5, **{name + "_sens": 0})[0]
        assert calm[name] < usual[name] and all(calm[n] == usual[n] for n in HITS if n != name), (name, usual, calm)
    for name in (n for n in MUSIC if "kick" in options(n, "synthwave", {})):
        def shown(**on):
            o = {**options(name, "synthwave", {}), **on}
            _, m, now, _ = hear(song, 6, **o)
            return [MUSIC[name][2](now - i / 10, PALETTES["synthwave"], o, m, 1) for i in range(12)]
        plain = shown()
        for hit in HITS:
            other = shown(**{hit: False})
            assert other != plain, (name, hit, "its switch does nothing")
            assert all(0 <= v <= 256 for f in other for c in f for v in c), (name, hit)
        if name not in ("flood", "muncher", "shapes"):
            assert len({str(f) for f in shown(**dict.fromkeys(HITS, False))}) == 1, (name, "moves with every hit off")
        elif name != "shapes":  # these two also move with the loudness: more when it is loud
            far = []
            for loud in (30, 220):
                m, o = Music(), {**options(name, "synthwave", {}), **dict.fromkeys(HITS, False)}
                for i in range(60):
                    m.hear(10 + i / FPS, [220] * 4 + [loud] * 28, None, o)
                    MUSIC[name][2](10 + i / FPS, PALETTES["synthwave"], o, m, 1)
                far.append(m.walked)
            assert 0 < far[0] < far[1] * 0.6, (name, "does not follow the loudness", far)
    for palette, p in PALETTES.items():  # a kick shows on the resting keys in every theme
        for name in ("rings", "shapes", "pads", "fireworks"):
            o, m = {**options(name, palette, {}), "snare": False, "highs": False}, Music()
            m.hits["kick"] = [(10.0, 1)]
            assert any(apart(c, o["rest"]) > 0.2 for i in range(9) for c in MUSIC[name][2](10 + i / 30, p, o, m, 1)), (name, palette)
    m, o = Music(), options("floor", "synthwave", {})
    white = []
    for i in range(300):  # five snares a second: under three white flashes
        now = 10 + i / FPS
        if i % 6 == 0:
            m.find.find = lambda *_: [("snare", now)]
        else:
            m.find.find = lambda *_: []
        m.hear(now, bed, None, o)
        white.append(sum(c == WHITE for c in floor(now, PALETTES["synthwave"], o, m, 1)) > 30)
    flashes = sum(b and not a for a, b in zip(white, white[1:]))
    assert 0 < flashes < 3 * 300 / FPS, flashes
    m, o = Music(), options("river", "synthwave", {})
    for i in range(120):
        m.hear(10 + i / FPS, [220] * 32 if i >= 90 else [20] * 32, None, o)
    drawn = river(10 + 119 / FPS, PALETTES["synthwave"], o, m, 1)
    tall = lambda a, b: sum(apart(c, o["rest"]) > 0.2 for c, (x, _, _) in zip(drawn, MID) if a <= x < b)
    assert tall(16, 23) > tall(0, 7), "the river must bring new sound in from the right"
    low, high = (hear(["kick"], 12, sens=v)[1].want for v in (0, 100))
    assert max(low) < 0.6 and all(a <= b for a, b in zip(low, high)), "Bars ignores its slider"
    for bad in (("rings", "kick", 1), ("rings", "kick", "true"), ("rings", "kick_sens", 101), ("bars", "kick", True)):
        try:
            valid_option(*bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def check_music():
    loud, quiet = [200, 220, 180] + [90] * 20 + [60] * 9, [0] * 32
    for name in MUSIC:
        for palette in PALETTES:
            m, o, p = Music(), options(name, palette, {}), PALETTES[palette]
            assert not m.on(0) and m.pulse(0) == 0
            assert len(MUSIC[name][2](0, p, o, m, 1)) == LIGHTS, "must draw before the first beat"
            seen, before = [], None
            for i in range(150):  # 5 seconds, a beat each half second
                now, beat = 10 + i / FPS, 20 if i % 15 == 0 else None
                m.hear(now, loud if i % 15 < 4 else [b // 3 for b in loud], beat, o)
                assert m.on(now)
                colors = scaled(MUSIC[name][2](now, p, o, m, 1.5), 1)
                assert len(colors) == LIGHTS and all(0 <= v <= 255 for c in colors for v in c), (name, palette, i)
                assert min(c[2] for c in colors) >= 65, f"{name} in {palette} has a black key"
                if before and 1 <= i % 15 <= 8:
                    seen.append(sum(a != b for a, b in zip(colors, before)))
                before = colors
            assert m.count["kick"] == 10 and sum(seen) / len(seen) > 5, (name, palette, "does not move with the beat")
            assert m.on(now + 1.9) and not m.on(now + 2.1), "must stop when the sound stops"
            for i in range(120):
                m.hear(now + i / FPS, quiet, None)
            assert not m.on(now + 119 / FPS), "must stop when the music stops"
    m = Music()
    for i in range(100):
        m.hear(i * 0.1, loud, 0)  # ten beats a second must not strobe
    assert all(b[0] - a[0] > 0.33 for a, b in zip(m.floods, m.floods[1:])) and len(m.hits["kick"]) <= 8
    for bad in ({}, {"bands": 3}, {"bands": [1] * 31}, {"bands": [256] * 32}, {"bands": [1.5] * 32}, {"bands": [True] * 32},
                {"bands": [1] * 32, "beat": -1}, {"bands": [1] * 32, "beat": float("nan")}, {"bands": [], "beat": "1"}):
        try:
            valid_sound(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    assert valid_sound({"bands": []}) == ([0] * 32, None)
    check_hits()
    print(f"music OK: {len(MUSIC)} effects in {len(PALETTES)} palettes, each stops when the sound does")


def check_saver():
    """Lights off when idle: only when asked, with music too, and a key or the page brings them back."""
    global asked_at
    keys, kept = types.SimpleNamespace(at=1000.0, working=True), ({k: state[k] for k in ("idle", "playing", "home", "board")}, asked_at)
    asked_at = 0.0
    try:
        for idle, playing, passed, dark, quiet in ((10, False, 200, False, False), (10, False, 550, False, True), (2, False, 110, False, False),
                                                   (2, False, 130, True, True), (2, True, 110, False, False), (2, True, 130, True, True), (10, True, 200, False, False), (5, False, 290, False, False), (5, False, 310, True, True)):
            state.update(idle=idle, playing=playing)
            assert (is_dark(1000 + passed, keys), is_quiet(1000 + passed, keys)) == (dark, quiet), (idle, playing, passed)
        state.update(idle=2, playing=False)
        asked_at = 1100.0
        assert not is_dark(1130, keys) and is_dark(1230, keys), "a change on the page must count like a key"
        state["home"], state["board"], sent, dark, at = 180, 171, [], 0, -99.0
        for i in range(121 * 20, 800 * 20):  # the whole pause, as draw() does it
            age = i / 20
            if (v := dark_step(age, dark, age - at, age > 120)) is not None:
                sent.append((age, v))
                dark, at = dark + (v == keyboard.DARK), age
        off, back = [a for a, v in sent if v == 0], [a for a, v in sent if v == 171]
        assert len(off) == 5 and off[-1] - off[0] > 8, ("one second without radio must not keep the lights on", off)
        assert len(back) >= 3 and LIT_AGAIN <= back[0] and back[-1] < 600, ("the keyboard must not stay black", back)
        assert dark_step(LIT_AGAIN + 1, 0, 99, False) is None, "nothing to give back when the lights were never turned off"
    finally:
        state.update(kept[0])
        asked_at = kept[1]
    opts = json.dumps({"rain": {"rest": "#1185ac"}})
    at = lambda bright, tone=50, name="rain": usual_light(name, PALETTES["synthwave"], opts, 1, tone, bright, 0)
    before = list(heard_light)
    try:
        heard_light.clear()
        assert music_light("rings", 1, 50, 1) is None, "no music yet: the look counts"
        heard_light.extend((time.perf_counter(), "rings", [(0, 0, v)] * LIGHTS) for v in (255, 0))
        white, other = music_light("rings", 1, 50, 1), music_light("floor", 1, 50, 1)
        heard_light[0] = heard_light[1] = (time.perf_counter() - 700, *heard_light[0][1:])
        assert 0 < white <= 3 and other is None and music_light("rings", 1, 50, 1) is None, ("only this effect, and only from just now", white, other)
    finally:
        heard_light.clear()
        heard_light.extend(before)
    assert at(1) > at(0.8) > at(0.5) > at(0.2) == at(0.1) and at(0.8, 20) < at(0.8) and at(1, 100) > at(1), "more light must cost more"
    assert at(1, 50, "breathe") < at(1, 50, "a") and at(0.1, 50, "breathe") == at(0.1, 50, "a"), "at the lowest brightness breathing saves nothing"


def check_air():
    class Dev:
        def __init__(self):
            self.got, self.at = [], []

        def write(self, m):
            self.got.append(bytes(m[1:]))
            self.at.append(time.perf_counter())
            return 33

    kb = Air.__new__(Air)
    kb.dev = Dev()
    kb.start()
    shown, keys_now = [None] * LIGHTS, {}

    def arrived():
        for m in kb.dev.got:
            if m[0] == 0xA8:
                keys_now.update({m[2] + i: tuple(m[4 + 3 * i:7 + 3 * i]) for i in range(m[3])})
        return [keys_now.get(i) for i in range(LIGHTS)]

    whole = [tuple(round(v) for v in c) for c in MINE]
    for i in range(40):  # one change, then two seconds of the same picture
        kb.frame(shown, whole, 10 + i / AIR_FPS)
        assert len(kb.dev.got) <= Air.CAP * (i + 1), "more than the cap"
    assert arrived() == whole and len(kb.dev.got) <= 2.5 * LIGHTS / GROUP, "a change must be sent twice, then rest"
    one = [(1, 255, 255) if i == 50 else c for i, c in enumerate(whole)]
    before = len(kb.dev.got)
    for i in range(10):
        kb.frame(shown, one, 20 + i / AIR_FPS)
    assert arrived() == one and len(kb.dev.got) - before == 2, "one key is one message, sent twice"
    waits = [0] * LIGHTS
    for i in range(80):  # everything changes all the time: each key must still get its turn soon
        busy = [((k * 7 + i * (3 if k < 60 else 1) * 5) % 256, 255, 255) for k in range(LIGHTS)]
        kb.frame(shown, busy, 30 + i / AIR_FPS)
        waits = [0 if a == b else n + 1 for a, b, n in zip(shown, busy, waits)]
        assert max(waits) <= 9, "a key was left behind"
    assert min(b - a for a, b in zip(kb.dev.at, kb.dev.at[1:])) >= Air.GAP * 0.9, "messages too close together"
    kb.dev.got.clear()
    for i in range(int(3.2 * AIR_FPS)):
        kb.repeat(whole, 200, 10 + i / AIR_FPS)
    starts = {m[2] for m in kb.dev.got if m[0] == 0xA8}
    assert starts == set(range(0, LIGHTS, GROUP)), "a key would stay wrong"
    for what, value in ((1, 200), (2, PER_KEY)):  # a keyboard that woke up on its own effect must come back
        assert 1 <= sum(m[:4] == bytes([7, 3, what, value]) for m in kb.dev.got) <= 2, "brightness or color mode is not repeated"
    assert len(kb.dev.got) < 22
    assert (Air.CAP + 3) * Air.GAP < 0.8 / AIR_FPS, "a full frame does not fit"
    check_saver()
    print("wireless OK: paced and capped, sends a change twice and then rests, no key waits long, puts every key and the color mode right within 3 seconds")


def check_own():
    """Themes, scenes, painted keys, and a settings file that survives bad parts. Uses a folder of its own."""
    global SETTINGS, frozen
    import tempfile
    kept, normal = (SETTINGS, frozen), json.dumps({k: state[k] for k in KEEP})

    def reset():
        global frozen
        state.update(json.loads(normal))
        frozen = ""
        undo.clear()
        use_themes()
        use_paint()

    def refused(ask):
        before = json.dumps({k: state[k] for k in KEEP})
        try:
            act(ask)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            assert before == json.dumps({k: state[k] for k in KEEP}), (ask, "was refused but changed something")
            return
        raise AssertionError(ask)

    four = ["#ff0000", "#00ff00", "#0000ff", "#000000"]
    with tempfile.TemporaryDirectory() as folder:
        SETTINGS = Path(folder) / "settings.json"
        reset()
        for bad in ({"mix": four[:3]}, {"mix": ["red"] * 4}, {"theme_add": "x"}, {"theme_keep": True}, {"theme_del": "lava"}, {"theme_name": ["lava", "x"]},
                    {"scene": "no"}, {"scene_add": " "}, {"scene_add": "x" * 25}, {"scene_del": "no"}, {"paint": [[108], "#ffffff"]}, {"paint": [[-1], "#ffffff"]},
                    {"paint": [[1], "red"]}, {"paint": 5}):
            refused(bad)
        state["palette"] = "lava"
        act({"mix": four})
        assert state["palette"] == "mix" and PALETTES["mix"][0] == "Lava"
        for name in (*ROUTINES, *MUSIC):  # black was picked, and still no key may go black
            assert all(f != "000000" for film in preview(name, PALETTES["mix"], "{}") for f in re.findall("......", film)), name
        act({"mix_undo": True})
        assert state["palette"] == "lava" and "mix" not in PALETTES
        act({"mix": four})
        act({"theme_add": "  My   own "})
        own = state["palette"]
        assert state["themes"][own] == ["My own", four] and state["mix"] is None
        state["look"] = "rain"
        state["opts"] = {"rain": {"trail": 2}, "blast": {"strength": 0.5}}
        act({"scene_add": "Work"})
        scene = next(iter(state["scenes"]))
        assert is_on(state["scenes"][scene]) and "blast" not in state["scenes"][scene]["opts"]
        act({"mix": ["#123456"] * 4})
        assert not is_on(state["scenes"][scene])
        act({"theme_keep": True})
        assert state["themes"][own][1] == ["#123456"] * 4 and state["palette"] == own
        act({"scene_keep": scene})
        act({"scene_name": [scene, "Evening"]})
        act({"theme_del": own})
        assert state["palette"] == "synthwave"
        state.update(look="a", opts={"blast": {"strength": 0.7}})
        act({"scene": scene})
        assert state["palette"] == "mix" and state["mix"]["colors"] == ["#123456"] * 4 and state["look"] == "rain", "a scene must keep the colors of a deleted theme"
        assert state["opts"] == {"rain": {"trail": 2}, "blast": {"strength": 0.7}} and is_on(state["scenes"][scene])
        act({"paint": [[0, 5], "#FF0000"]})
        act({"paint": [[5], "#00ff00"]})
        assert to_hex(painted[5]) == "#00ff00" and painted[1] == MINE[1] and ROUTINES["a"][2](0, None, None) is painted
        act({"paint_undo": True})
        assert to_hex(painted[5]) == "#ff0000"
        act({"scene_del": scene})
        act({"mix_undo": True})
        act({"mix": four})
        act({"theme_add": "Gone soon"})
        old = state["palette"]
        act({"mix": four[::-1]})
        act({"scene_add": "Half changed"})
        act({"mix_undo": True})
        act({"theme_del": old})
        scene = next(iter(state["scenes"]))
        act({"scene": scene})
        assert state["palette"] == "mix" and state["mix"]["from"] in BUILT and state["mix"]["colors"] == four[::-1], "the editor needs a theme that exists"
        act({"paint": [[5], None]})
        assert state["paint"] == {0: "#ff0000"} and painted[5] == MINE[5]
        for n in range(MOST - 1):
            act({"scene_add": f"S{n}"})
        refused({"scene_add": "one too many"})
        want = json.dumps({k: state[k] for k in KEEP})
        write_settings()
        assert not state["unsaved"]
        reset()
        load()
        assert json.loads(json.dumps({k: state[k] for k in KEEP})) == json.loads(want) and to_hex(painted[0]) == "#ff0000", "a restart must bring everything back"
        # one bad scene, key, option and number: only those fall back, and the old file is kept
        broken = json.loads(want)
        broken["paint"]["7"] = None
        broken["scenes"][scene]["look"], broken["paint"]["300"], broken["tone"], broken["opts"]["rain"]["trail"] = "nope", "#ffffff", "x", 99
        SETTINGS.write_text(json.dumps(broken), encoding="utf-8")
        reset()
        load()
        assert len(state["scenes"]) == MOST - 1 and state["paint"] == {0: "#ff0000"} and state["tone"] == 50 and state["look"] == "rain"
        aside = list(Path(folder).glob("settings.bad-*.json"))
        assert len(aside) == 1 and json.loads(aside[0].read_text(encoding="utf-8")) == broken and "scenes" in state["unsaved"], "the bad file must be kept"
        # half a file: the last good one is used
        SETTINGS.write_text(want[:300], encoding="utf-8")
        reset()
        load()
        assert json.loads(json.dumps({k: state[k] for k in KEEP})) == json.loads(want)
        # a file that cannot be read at all is never overwritten
        SETTINGS.unlink()
        SETTINGS.mkdir()
        reset()
        load()
        assert frozen
        write_settings()
        assert SETTINGS.is_dir() and state["unsaved"] and not SETTINGS.with_name("settings.new.json").exists()
        for bad in ({"themes": 5, "scenes": [1], "paint": "x", "opts": None, "mix": 7}, {"palette": "mix"}, {"themes": {"a": 1}, "scenes": {"b": {}}, "home": None}):
            SETTINGS = Path(folder) / "other.json"
            SETTINGS.write_text(json.dumps(bad), encoding="utf-8")
            reset()
            load()
            assert state["palette"] == "synthwave" and not state["scenes"]
        assert len(json.dumps({"paint": [list(range(LIGHTS)), "#ffffff"]})) < 1000, "painting all keys does not fit in one message"
    SETTINGS = kept[0]
    reset()
    frozen = kept[1]
    # typing speed: nothing at rest, full at about 95 words a minute, and it rests on a step
    speed = {}
    for keys_a_second in (0, 1, 4, 8, 14):
        typing, count = Typing(0.0), 0
        for i in range(1, 400):
            count = int(i / 20 * keys_a_second)
            speed[keys_a_second] = typing.step(count, i / 20, options("typing", "synthwave", {}))
    assert speed[0] == speed[1] == 0 and 0.2 < speed[4] < 0.6 and speed[8] >= 0.9 and speed[14] == 1, speed
    took = []  # seconds from cold to full, and back, follow the sliders
    for up, down in ((1, 1), (12, 6), (60, 60)):
        typing, now, o = Typing(0.0), 0.0, {**options("typing", "synthwave", {}), "warm": up, "cool": down}
        for ends, rate in ((1, 12), (0, 0)):
            start, count = now, typing.count or 0
            while typing.step(count + int((now - start) * rate), now, o) != ends:
                now += 0.05
                assert now < 400, "never gets there"
            took.append(now - start)
    assert 2 < took[0] < 7 and 10 < took[2] < 16 and 55 < took[4] < 64 and took[1] < took[3] < took[5] and took[5] > 55, took
    assert warm(0, MINE, WHITE) is MINE and warm(1, MINE, (8, 250, 255)) != MINE
    got = glow({3: 0.0, 4: 0.4, 5: 0.79}, MINE, (0, 255, 255), 0.8)
    assert [i for i in range(LIGHTS) if got[i] != MINE[i]] == [3, 4, 5] and got[3][1] < 5, "only the pressed keys, first white"
    print("own themes, scenes, painted keys and settings file OK: a bad part never costs the rest")


def check_looks(share=0, shares=1):
    for name in list(ROUTINES)[share::shares]:
        for palette in PALETTES:
            darkest = 255
            for step in range(600):
                colors = frame(name, step / 2.3, 1, palette)
                assert len(colors) == LIGHTS, name
                assert all(0 <= v <= 255 for c in colors for v in c), (name, palette, step)
                darkest = min(darkest, min(c[2] for c in colors))
            assert name == "b" or darkest >= 65, f"{name} in {palette} has a black key: {darkest}"
    print(f"looks OK: {len(ROUTINES)} looks in {len(PALETTES)} palettes, no key goes black (part {share + 1} of {shares})")


def check_options():
    for name, specs in OPTIONS.items():
        for key, _, kind, default, *limits in specs:
            values = ["#000000", "#ffffff", "#12ab9f"] if kind == "color" else limits[:2]
            for value in values:
                chosen = {name: {key: valid_option(name, key, value)}}
                assert options_for_page(name, "lava", chosen)[key] == (value if key != "rest" or value != "#000000" else "#ffffff") or key == "rest"
                if name in ROUTINES:
                    normal = [frame(name, i / 2.3, 1, "ocean") for i in range(60)]
                    changed = [frame(name, i / 2.3, 1, "ocean", chosen) for i in range(60)]
                    assert all(0 <= v <= 255 for f in changed for c in f for v in c), (name, key, value)
                    if name == "breathe":
                        changed, normal = ([wave(name, i / 2, {"low": low}) for i in range(9)] for low in (value, default))
                    assert changed != normal or value == default, (name, key, value, "does nothing")
    for bad in (("rain", "amount", 99), ("rain", "amount", float("nan")), ("rain", "rest", "red"), ("rain", "nope", 1), ("zz", "rest", "#000000")):
        try:
            valid_option(*bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    for name, at in (("storm", 3 * 3.4 + 0.12), ("waves", None)):  # the bolt and the foam must stay pale at the normal setting
        pale = max(sum(shade(*c, 50)[1] < 120 for c in frame(name, t, 1, "moonlight")) for t in ([at] if at else [i / 5 for i in range(60)]))
        assert pale >= 4, (name, pale, "nothing pale shows")
    print("options OK: each one changes its look, wrong ones are refused")


def check_previews():
    for name in (*ROUTINES, *MUSIC):
        films = {palette: preview(name, palette, "{}") for palette in PALETTES}
        assert all(re.fullmatch(f"[0-9a-f]{{{6 * LIGHTS}}}", f) for film in films.values() for f in film), name
        assert name in STILL or all(len(set(film)) > 5 for film in films.values()), f"{name}: the small picture does not move"
    print("small pictures OK: complete, and the moving ones move")


def check_effects():
    RED = (0, 240, 255)
    for name, (_, _, seconds, draw_egg) in EGGS.items():
        if name == "surprise":
            continue
        if name in ("glow", "status", "typing"):  # their Try buttons work over every look, and end
            fx = Effects(lambda k: False, 0.0)
            fx.start(name, 1.0)
            assert fx.paint(1.05 + (name == "typing"), MINE, False, {n: False for n in EGGS}) != MINE and fx.paint(2 + seconds, MINE, False, {n: False for n in EGGS}) == MINE, name
        for step in range(int((seconds or 1) * 30) + 1):
            for under in ("B", "C"):
                colors = scaled(draw_egg(min(step / 30, seconds or 1), look(under), RED), 1)
                assert len(colors) == LIGHTS and all(0 <= v <= 255 for c in colors for v in c), (name, step)
    down, all_on = set(), {n: True for n in EGGS}
    keys = Triggers(down.__contains__)

    def tap(now, *pressed):
        down.update(pressed)
        found = [keys.look(now, all_on), keys.look(now + 0.03, all_on)]  # held for two looks must fire once
        down.clear()
        return found + [keys.look(now + 0.06, all_on)]

    def run(codes, gap=0.3):
        return [f for i, k in enumerate(codes) for f in tap(run.t + i * gap, k) if f]

    run.t = 100
    assert tap(1, CTRL, DELETE) == ["blast", None, None] and not any(tap(2, DELETE)) and not any(tap(3, CTRL))
    assert tap(4, PRINT) == ["camera", None, None]
    assert run(CODE) == ["code"], "the secret code did not work"
    run.t = 200
    assert run([0x26] + CODE) == ["code"], "an extra up broke the code"
    run.t = 300
    assert run(CODE[:8] + CODE[9:]) == [] and run(CODE, 2.5) == [], "a wrong code worked"
    every = [(h, s, v) for h in range(0, 256, 5) for s in range(0, 256, 15) for v in range(0, 256, 15)]
    for a, b in zip(scaled(for_leds(every, 0), 1), every):
        assert abs(a[1] - b[1]) <= 1 and abs(a[2] - b[2]) <= 1, "depth 0 must change nothing"
    for c in every:
        steps = [scaled([shade(*c, tone)], 1)[0] for tone in range(0, 101, 10)]
        assert all(0 <= x <= 255 for s in steps for x in s) , c
        assert all(a[2] <= b[2] + 1 and a[1] >= b[1] - 1 for a, b in zip(steps, steps[1:]) if c[2]), (c, "must only get lighter")
        assert scaled([shade(*c, 75)], 1)[0] == c, (c, "75 must be the palette as drawn")
    for depth in (0.25, 0.75, 1):
        for (h, s, v), (_, s2, v2) in zip(every, scaled(for_leds(every, depth), 1)):
            assert s - 1 <= s2 <= 255 and min(v, 40) <= v2 <= v, "correction must only deepen, never go black"
    for bright in (0.1, 0.5, 1):
        levels = [board_level(bright, tone, 1) for tone in range(0, 101, 5)]
        assert all(10 <= a <= b <= 255 for a, b in zip(levels, levels[1:])) and levels[10] == levels[-1], levels
    assert board_level(1, 50, 1) == 255 and board_level(1, 25, 1) < 120 and board_level(0.5, 50, 1) < 80
    # Every switch must stop its own effect, and only that one.
    press = {"backspace": [[BACK]], "escape": [[ESC]], "blast": [[CTRL, DELETE]], "camera": [[PRINT]],
             "code": [[k] for k in CODE]}
    for still in (True, False):
        for name, presses in press.items():
            for off in (None, *press, "surprise"):
                down, asked = set(), set()
                fx = Effects(lambda k: asked.add(k) or k in down, 0.0)
                on, now, seen = {n: n != off for n in EGGS}, 1.0, False
                for codes in presses:
                    for held in (codes, []):
                        down = set(codes) if held else set()
                        now += 0.1
                        seen |= fx.paint(now, MINE, still, on) != MINE
                works = name != off and (still or name in EVERY)
                if name == "code":  # an arrow key press alone must not light anything
                    now += 0.1
                    seen = fx.paint(now, MINE, still, on) != MINE
                assert seen == works, (name, "with", off, "off, still" if still else "off, moving", seen)
                if off == "backspace":
                    assert BACK not in asked, "a switched off key was still looked at"
                assert fx.paint(now + 30, MINE, still, on) == MINE, f"{name} never ends"
        for allowed in ({"surprise", "camera"}, {"surprise"}, {"camera", "blast"}):
            for _ in range(20):
                fx = Effects(lambda k: False, 0.0)
                fx.paint(1000000, MINE, still, {n: n in allowed for n in EGGS})
                assert fx.egg == ("camera" if still and len(allowed) == 2 and "surprise" in allowed else None), "surprise"
    for name, egg in EGGS.items():  # strong colors over strong colors: a number above 255 would stop the drawing
        for i in range(40 if egg[3] else 0):
            for color in (RED, WHITE, (170, 255, 255)):
                for under in ([RED] * LIGHTS, [(0, 0, 0)] * LIGHTS):
                    assert all(0 <= s <= 255 and 0 <= v <= 255 for _, s, v in scaled(egg[3](egg[2] * i / 40, under, color), 1)), name
    # Escape and a light Backspace stay near their own key.
    for step in range(25):
        moved = [i for i, (a, b) in enumerate(zip(escape(step / 30, MINE, RED), MINE)) if scaled([a], 1) != scaled([b], 1)]
        assert all(reach((0, 0), MID[i]) < 12 for i in moved) and len(moved) < 40, f"Escape ring lit {len(moved)} keys"
    assert all(reach((1, 13), k) < 4.5 for k, a, b in zip(MID, heat(0.25, MINE, RED), MINE) if scaled([a], 1) != scaled([b], 1))
    print("key effects OK: each fires on its keys, each switch stops only its own, all of them end")


CHECKS = {**{f"looks{n}": functools.partial(check_looks, n, 4) for n in range(4)}, "options": check_options, "previews": check_previews,
          "effects": check_effects, "music": check_music, "air": check_air, "own": check_own,
          **{part.__name__: part.self_check for part in (keyboard, looks, personal, lastkey, battery, sound)}}


def self_check():
    """Every check in a process of its own, side by side."""
    began, bad = time.perf_counter(), []
    with ThreadPoolExecutor(max(2, (os.cpu_count() or 4) // 2)) as pool:
        run = lambda name: (name, subprocess.run([sys.executable, __file__, "check", name], capture_output=True, text=True, encoding="utf-8",
                                                 env={**os.environ, "PYTHONIOENCODING": "utf-8"}))
        for name, done in pool.map(run, CHECKS):
            print(done.stdout.strip() if done.returncode == 0 else f"FAILED {name}\n{done.stdout}{done.stderr}", flush=True)
            bad += [name] if done.returncode else []
    print(f"{len(CHECKS) - len(bad)} of {len(CHECKS)} checks passed in {time.perf_counter() - began:.0f} s")
    raise SystemExit(1 if bad else 0)


def ask_running(path, body=None):
    """The answer of the program on our port: its text, "" when it refused, None when it said nothing in time.
    Straight to this PC: urllib would ask a proxy, and a company proxy does not know this program."""
    line = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
    try:
        line.request("POST" if body else "GET", path, body, {"Content-Type": "application/json"} if body else {})
        answer = line.getresponse()
        text = answer.read().decode("utf-8", "replace")
        return text if answer.status == 200 else ""
    except (ConnectionRefusedError, http.client.HTTPException):
        return ""
    except OSError:
        return None
    finally:
        line.close()


def is_ours(answer):
    """Is it Keyboard Lights that answered on /about?"""
    try:
        return {"version", "routines", "palettes"} <= json.loads(answer or "0").keys()
    except (ValueError, AttributeError):
        return False


def port_is_free():
    try:
        Server(("127.0.0.1", PORT), Page).server_close()
        return True
    except OSError:
        return False


def quit_running():
    """Ends the running light program and waits until the keyboard has its own colors back. False: it still runs."""
    global mine
    if port_is_free():
        mine, own = personal.load_keys(), personal.load_own()
        if own and not own[-1]:  # it was killed, and its picture may still be on the keys
            use_own(*own)
            give_back_at_last()
        return True
    about_it = ask_running("/about")
    if about_it is not None and not is_ours(about_it):
        return True  # some other program
    ask_running("/quit", b"{}")
    for _ in range(150):
        time.sleep(0.1)
        if port_is_free():  # only after the drawing thread is done
            time.sleep(0.5)  # and its process ends a moment later, before the installer replaces its files
            return True
    return False


def say_why(text):
    """The installed program has no console, so a start that fails must say so in a window."""
    if sys.stdout is None:
        ctypes.windll.user32.MessageBoxW(None, text, "Keyboard Lights", 0x10030)  # a warning, in front
    raise SystemExit(text)


def main():
    global mine
    if sys.argv[1:2] == ["check"] and len(sys.argv) == 3:
        return CHECKS[sys.argv[2]]()
    way = sys.argv[1] if len(sys.argv) == 2 else ""
    if way == "check":
        return self_check()
    if way == "quit":
        raise SystemExit(0 if quit_running() else 3)  # the installer looks for the 3
    if len(sys.argv) > 1 and way != "open":
        raise SystemExit(__doc__)
    page = f"http://127.0.0.1:{PORT}/"
    if way == "open" and is_ours(ask_running("/about")):
        return webbrowser.open(page)
    first = not SETTINGS.exists()
    load()
    if first:
        state["look"] = "aurora"
    mine = personal.load_keys()
    state["note"] = mine["problem"]
    lastkey.set_keys(mine["sends"], mine["media"])
    if own := personal.load_own():
        use_own(*own)
    read_log()
    if mine["radio"] and known["points"]:
        state["battery"] = {"percent": known["points"][-1][1], "at": known["points"][-1][0]}
    try:
        server = Server(("127.0.0.1", PORT), Page)
    except OSError:
        text = f"Another program on this PC uses port {PORT}, so Keyboard Lights cannot start. End that program, then try again."
        if way == "open":
            say_why(text)
        raise SystemExit(f"Already running. Open {page}" if is_ours(ask_running("/about")) else text)
    worker, saver = threading.Thread(target=draw), threading.Thread(target=keep_saving)

    def end():
        stop.set()
        wake.set()
        worker.join(4.5)

    lastkey.at_end = end
    worker.start()
    saver.start()
    if way == "open":
        webbrowser.open(page)
    elif sys.stdout:  # pythonw has none
        print(page, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        wake.set()
        to_save.set()
        worker.join()
        saver.join()
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        if sys.argv[1:] == ["open"] and sys.stdout is None:
            say_why(f"Keyboard Lights could not start. ({type(e).__name__}: {e})")
        raise
