"""The hit finder and every music effect against a made-up song whose every drum hit is known (tests/song).

song/bands.json is the song as the 32 loudness numbers, 30 times a second; song/answers.json the true times of its hits."""
import bisect
import json
import os
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ["LOCALAPPDATA"] = tempfile.gettempdir()
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "keyboard_lights"))
import lights as L  # noqa: E402

PARTS = json.loads((HERE / "song" / "answers.json").read_text())
BANDS = json.loads((HERE / "song" / "bands.json").read_text())
TRUE = {n: sorted(t for p in PARTS for t in p["hits"][n]) for n in L.HITS}
LEAST = {"kick": 0.75, "snare": 0.8, "highs": 0.55}  # share of the true hits that must be found


def finder():
    music, seen, found = L.Music(), dict.fromkeys(L.HITS, 0), {n: [] for n in L.HITS}
    for i, bands in enumerate(BANDS):
        music.hear(10 + i / 30, bands, None, {})
        for n in L.HITS:
            if music.count[n] != seen[n]:
                seen[n] = music.count[n]
                found[n].append(music.hits[n][-1][0] - 10)
    line = []
    for n, times in found.items():
        near = sum(any(abs(t - u) < 0.09 for u in times[max(0, bisect.bisect(times, t) - 2):bisect.bisect(times, t) + 2]) for t in TRUE[n])
        line.append(f"{n} {near} of {len(TRUE[n])}")
        assert near / len(TRUE[n]) >= LEAST[n], line
    return "hits found: " + ", ".join(line)


def effect(name):
    p, o = L.PALETTES["synthwave"], L.options(name, L.PALETTES["synthwave"], {})
    music, frames = L.Music(), []
    for i, bands in enumerate(BANDS):
        music.hear(10 + i / 30, bands, None, o)
        frames.append(L.scaled(L.MUSIC[name][2](10 + i / 30, p, o, music, 1), 1))
    moved = [0] + [sum(L.apart(a, b) > 0.12 for a, b in zip(x, y)) / L.LIGHTS for x, y in zip(frames, frames[1:])]
    after = sum(sum(moved[int(t * 30) + 1:int(t * 30) + 8]) for t in TRUE["kick"]) / len(TRUE["kick"])
    assert after > 0.25, f"{name} does not answer the kick"
    assert sum(moved) / len(moved) * 30 < 9, f"{name} flickers"
    # Flashing lights: a quarter of the board may turn white at most three times in any second.
    white = [sum(s < 40 and v > 150 for _, s, v in f) / L.LIGHTS for f in frames]
    flashes = [i for i in range(1, len(white)) if white[i] > 0.25 >= white[i - 1]]
    most = max((sum(f <= x < f + 30 for x in flashes) for f in flashes), default=0)
    assert most <= 3, f"{name} flashes {most} times in a second"
    # Ten seconds of a held chord, no drums.
    music, seen, still = L.Music(), [], 0
    for i in range(300):
        music.hear(10 + i / 30, [120] * 24 + [60] * 8, None, o)
        seen.append(L.scaled(L.MUSIC[name][2](10 + i / 30, p, o, music, 1), 1))
        still = still + 1 if i > 45 and sum(L.apart(a, b) > 0.2 for a, b in zip(seen[-1], seen[-16])) < 2 else 0
        assert still < 45 or name == "bars", f"{name} stands still without drums"
    return f"{name}: {after:.2f} color changes a key after each kick, at most {most} big white flashes in a second"


if __name__ == "__main__":
    print(finder())
    with ProcessPoolExecutor(max(2, (os.cpu_count() or 4) // 2)) as pool:
        for line in pool.map(effect, L.MUSIC):
            print(line)
    print("music OK")
