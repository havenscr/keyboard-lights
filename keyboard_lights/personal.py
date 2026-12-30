"""What belongs to one person's keyboard, kept in %LOCALAPPDATA%\\KeyboardLights and never in this project.

own-lights.json   the colors and the effect the keyboard had before this program first changed them. They go back on
                  pause and exit. The program writes this file itself.
my-keys.json      optional, written by hand: what you put on your keys in Keychron Launcher (docs/MY-KEYS.md).
"""
import json
import os
from pathlib import Path

from looks import NAMES, light_named

FOLDER = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "KeyboardLights"
OWN, MINE = "own-lights.json", "my-keys.json"
MEDIA = {"previous": 0xB6, "play": 0xCD, "next": 0xB5}


def valid_own(saved):
    colors, effect = saved["colors"], saved["effect"]
    if len(colors) != len(NAMES) or not all(len(c) == 3 and all(type(v) is int and 0 <= v <= 255 for v in c) for c in colors):
        raise ValueError("colors")
    if type(effect) is not int or not 0 <= effect <= 255:
        raise ValueError("effect")
    return [tuple(c) for c in colors], effect


def load_own(folder=FOLDER):
    """(colors, effect), or None when they were never read. A damaged file is kept aside."""
    path = folder / OWN
    try:
        return valid_own(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        path.replace(path.with_name("own-lights.bad.json"))
        return None


def save_own(colors, effect, folder=FOLDER):
    folder.mkdir(parents=True, exist_ok=True)
    new = folder / "own-lights.new.json"
    new.write_text(json.dumps({"effect": effect, "colors": colors}), encoding="utf-8")
    os.replace(new, folder / OWN)


def load_keys(folder=FOLDER):
    """{names, sends, media, radio, problem}. A part that makes no sense is left out and named in problem."""
    out, bad = {"names": list(NAMES), "sends": {}, "media": {}, "radio": False, "problem": ""}, []
    try:
        saved = json.loads((folder / MINE).read_text(encoding="utf-8-sig"))
        parts = {k: dict(saved.get(k, {})) for k in ("names", "sends", "media")}
    except FileNotFoundError:
        return out
    except (OSError, ValueError, TypeError, AttributeError) as e:
        return {**out, "problem": f"{MINE} could not be read, so your own keys are not used. ({type(e).__name__})"}

    def light(key):
        n = light_named(int(key) if str(key).isdecimal() and int(key) > 9 else key)
        if n is None:
            bad.append(str(key)[:20])
        return n

    for key, text in parts["names"].items():
        if (n := light(key)) is not None:
            out["names"][n] = str(text)[:12]
    for key, sent in parts["sends"].items():
        lights = [light(k) for k in sent] if isinstance(sent, list) and len(sent) > 1 else [None]
        if (n := light(key)) is not None and None not in lights:
            out["sends"][n] = lights
        elif lights == [None]:
            bad.append(str(key)[:20])
    for key, what in parts["media"].items():
        if (n := light(key)) is not None and what in MEDIA:
            out["media"][MEDIA[what]] = n
        elif n is not None:
            bad.append(str(what)[:20])
    out["radio"] = saved.get("radio") is True
    if bad:
        out["problem"] = f"{MINE}: not understood: {', '.join(dict.fromkeys(bad))}"
    return out


def self_check():
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        assert load_own(folder) is None and load_keys(folder)["names"] == NAMES and not load_keys(folder)["radio"]
        colors = [(n, 200, 255) for n in range(108)]
        save_own(colors, 5, folder)
        assert load_own(folder) == (colors, 5)
        (folder / OWN).write_text('{"colors": [[1, 2]], "effect": 5}', encoding="utf-8")
        assert load_own(folder) is None and (folder / "own-lights.bad.json").exists() and not (folder / OWN).exists()
        (folder / MINE).write_text(json.dumps({"names": {"○": "Dictate", "nope": "x"}, "sends": {"Ins": ["Ctrl", "Shift", "V"], "Voice": "K"},
                                               "media": {"△": "previous", "□": "louder"}, "radio": True}), encoding="utf-8")
        got = load_keys(folder)
        assert got["names"][16] == "Dictate" and got["sends"] == {34: [95, 78, 82]} and got["media"] == {0xB6: 17} and got["radio"]
        assert all(w in got["problem"] for w in ("nope", "Voice", "louder"))
        for text in ("{", "[1]", '{"names": 5}'):
            (folder / MINE).write_text(text, encoding="utf-8")
            assert load_keys(folder)["names"] == NAMES and load_keys(folder)["problem"], text
    print("personal files OK: colors come back as saved, bad parts are left out and named")


if __name__ == "__main__":
    self_check()
