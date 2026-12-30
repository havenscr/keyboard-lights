"""Draws the films of the README: the program's own pictures, on a drawing of the keyboard. No keyboard needed.

  python docs/film.py            all of them, side by side        (needs Pillow, and Playwright with Chrome for the page)
  python docs/film.py hero rain  only these
"""
import json
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
os.environ["LOCALAPPDATA"] = tempfile.gettempdir()  # never the settings of this PC
sys.path.insert(0, str(ROOT / "keyboard_lights"))
import lights as L  # noqa: E402

OUT, FPS, BIG = ROOT / "docs" / "readme", 12, 2
CASE, PLATE, PAD = (24, 26, 34), (6, 7, 11), 0.42
# name: (look, theme, start second)
LOOKS = {"sunset": ("synthwave", 3), "aurora": ("polar", 20), "arcade": ("synthwave", 2), "rain": ("cyberpunk", 5), "ripple": ("royal", 6), "campfire": ("halloween", 4),
         "waves": ("ocean", 3), "wheel": ("candy", 2), "lamp": ("royal", 10), "storm": ("moonlight", 9.5)}
SONGS = {"rings": "synthwave", "bars": "ocean", "flood": "royal", "muncher": "synthwave", "shapes": "cyberpunk", "floor": "candy", "river": "polar",
         "pads": "cyberpunk", "fireworks": "halloween"}
KEYS = {"glow": 2.2, "typing": 3, "blast": 2.4, "escape": 1.4}


def font(size, names=("seguisb.ttf", "DejaVuSans-Bold.ttf")):
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def draw(colors, width):
    """One picture of the keyboard. colors: what the page would show."""
    w = width * BIG
    u = w / (L.WIDTH + 2 * PAD)
    h = round((max(k[3] for k in L.KEYS) + 1 + 2 * PAD) * u)
    rgb = [tuple(int(L.to_hex(c)[i:i + 2], 16) for i in (1, 3, 5)) for c in colors]
    spots = []
    for n, (row, col, x, y, kw) in enumerate(L.KEYS):
        tall = 2 if col == 20 and L.looks.NAMES[n] in ("+", "Enter") else 1
        spots.append(((x + PAD) * u, (y + PAD) * u, (x + kw + PAD) * u, (y + tall + PAD) * u))
    glow = Image.new("RGB", (w, h), PLATE)
    g = ImageDraw.Draw(glow)
    for (a, b, c, d), color in zip(spots, rgb):
        g.rectangle((a, b, c, d), fill=color)
    glow = glow.filter(ImageFilter.GaussianBlur(u * 0.16))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((u * 0.2, u * 0.2, w - u * 0.2, h - u * 0.2), u * 0.22, fill=255)
    out = Image.new("RGB", (w, h), CASE)
    out.paste(glow, (0, 0), mask)
    p = ImageDraw.Draw(out)
    small, normal, signs = font(round(u * 0.23)), font(round(u * 0.34)), font(round(u * 0.36), ("seguisym.ttf", "DejaVuSans.ttf"))
    for n, ((a, b, c, d), color) in enumerate(zip(spots, rgb)):
        side, top = tuple(round(v * 0.42) for v in color), tuple(round(v * 0.72 + 14) for v in color)
        e = u * 0.07
        p.rounded_rectangle((a + e, b + e, c - e, d - e), u * 0.13, fill=side)
        p.rounded_rectangle((a + e + u * 0.08, b + e + u * 0.03, c - e - u * 0.08, d - e - u * 0.12), u * 0.1, fill=top)
        name = L.looks.NAMES[n]
        if width > 500 and name != "Space":
            dark = 0.3 * top[0] + 0.59 * top[1] + 0.11 * top[2] > 150
            p.text(((a + c) / 2, (b + d) / 2 - u * 0.04), name, font=small if len(name) > 2 else signs if name in "○△□✕↑↓←→" else normal, fill=(12, 13, 18) if dark else (255, 255, 255), anchor="mm")
    return out.resize((width, round(h / BIG)), Image.LANCZOS)


def shown(colors):
    """The same steps the program takes for the picture on its page."""
    return L.scaled(L.picture(L.scaled([L.shade(*c, 50) for c in L.scaled(colors, 1)], 1), 255), 1)


def look(name, seconds):
    palette, begin = LOOKS[name]
    return [shown(L.frame(name, begin + i / FPS, 1, palette)) for i in range(int(seconds * FPS))]


def song(name, seconds=5):
    """A part of the test song with drums, from tests/song."""
    bands, parts = json.loads((ROOT / "tests/song/bands.json").read_text()), json.loads((ROOT / "tests/song/answers.json").read_text())
    hits = {n: [t for p in parts for t in p["hits"][n]] for n in L.HITS}
    count = lambda at: sum(min(len([t for t in hits[n] if at <= t < at + seconds]), 12) for n in L.HITS)
    begin = max(range(2, len(bands) // 30 - int(seconds) - 1), key=count)
    music, o, out = L.Music(), L.options(name, L.PALETTES[SONGS[name]], {}), []
    for i in range((begin - 2) * 30, int((begin + seconds) * 30)):
        now = 100 + i / 30
        music.hear(now, bands[i], None, o)
        if i >= begin * 30 and i % 5 in (0, 2):  # 12 of 30
            out.append(shown(L.MUSIC[name][2](now, L.PALETTES[SONGS[name]], o, music, 1)))
        else:
            L.MUSIC[name][2](now, L.PALETTES[SONGS[name]], o, music, 1)
    return out


def key(name, seconds):
    under = [(158, 215, 110)] * L.LIGHTS
    return [shown(L.play_egg(name, i / FPS, under)) for i in range(int(seconds * FPS))] + [shown(under)] * 5


def save(name, frames, width, quality):
    pictures = [draw(f, width) for f in frames]
    path = OUT / f"{name}.webp"
    pictures[0].save(path, save_all=True, append_images=pictures[1:], duration=round(1000 / FPS), loop=0, quality=quality, method=6)
    return f"{path.name} {len(pictures)} pictures, {path.stat().st_size // 1024} KB"


def page():
    """The real page, on the pretend keyboard of the tests. Needs Playwright and Chrome."""
    import subprocess
    import urllib.request
    from io import BytesIO
    from playwright.sync_api import sync_playwright
    port, pictures = 8789, []
    program = subprocess.Popen([sys.executable, str(ROOT / "tests" / "show.py"), str(port)], stdout=subprocess.DEVNULL)
    ask = lambda **b: urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/set", json.dumps(b).encode(), {"Content-Type": "application/json"}))
    try:
        with sync_playwright() as p:
            chrome = p.chromium.launch(channel="chrome")
            tab = chrome.new_page(viewport={"width": 1600, "height": 990})
            for _ in range(50):
                try:
                    tab.goto(f"http://127.0.0.1:{port}/")
                    break
                except Exception:
                    tab.wait_for_timeout(200)
            tab.wait_for_timeout(1500)
            for name, theme in (("Ocean waves", "Ocean"), ("Pixel rain", "Cyberpunk"), ("Sunset grid", "Synthwave")):
                tab.locator(f".set[title={theme}]").click()
                tab.locator(".look", has_text=name).click()
                tab.mouse.move(800, 5)
                tab.wait_for_timeout(1500)  # the small pictures follow the theme
                for _ in range(11):
                    pictures.append(Image.open(BytesIO(tab.screenshot())).convert("RGB").resize((830, 514), Image.LANCZOS))
            chrome.close()
    finally:
        try:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/quit", b"{}", {"Content-Type": "application/json"}))
        except OSError:
            program.kill()
    path = OUT / "page.webp"
    pictures[0].save(path, save_all=True, append_images=pictures[1:], duration=130, loop=0, quality=55, method=6)
    return f"{path.name} {len(pictures)} pictures, {path.stat().st_size // 1024} KB"


def film(name):
    if name == "page":
        return page()
    if name == "hero":
        return save(name, [f for n in ("sunset", "campfire", "waves", "storm", "arcade", "wheel") for f in look(n, 1.7)], 830, 42)
    if name in LOOKS:
        return save("look-" + name, look(name, 3.5), 400, 45)
    if name in SONGS:
        return save("music-" + name, song(name), 400, 45)
    return save("key-" + name, key(name, KEYS[name]), 400, 45)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(6) as pool:
        for line in pool.map(film, sys.argv[1:] or ["hero", "page", *LOOKS, *SONGS, *KEYS]):
            print(line, flush=True)
