"""The whole program on a pretend keyboard.

  python tests/test_program.py            every story, side by side, in processes of their own
  python tests/test_program.py pause      one story
"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LOUD, KICK = [120] * 32, [230] * 8 + [120] * 24


def first_start(p, t):
    """A stranger's keyboard on one of its built-in effects."""
    p.until(lambda: t.board.effect == 0x17 and p.moves(), "the first look does not move")
    own = json.loads((t.FOLDER / "KeyboardLights" / "own-lights.json").read_text())
    assert [tuple(c) for c in own["colors"]] == t.board.saved[0] and own["effect"] == 5, "its own lights were not kept"
    now = p.state()
    assert now["look"] == "aurora" and now["home"] == 180 and not now["problem"], now["problem"]
    about = p.ask("/about")
    assert about["version"] and len(about["names"]) == 108 == len(about["keys"])
    p.ask("/set", {"look": "a"})
    p.until(lambda: not p.moves(), "a still look moves")
    p.quit()
    assert t.board.own(), "its own colors, effect and brightness must be back"


def own_ears(p, t):
    """The PC plays something, then Ridgeline sends its own sound, then nothing plays."""
    p.ask("/set", {"look": "b", "music": "flood"})
    time.sleep(1)
    assert not p.moves() and not p.state()["playing"]
    t.Ear.bands = LOUD
    p.until(lambda: p.state()["playing"] and p.moves(), "it does not dance to the PC's sound")
    assert p.state()["listening"]
    assert p.ask("/music", {"bands": [0] * 32}) == {}
    p.until(lambda: not p.state()["listening"], "own ears must rest while another program sends sound", 2)
    p.until(lambda: p.state()["listening"], "own ears must come back", 6)
    p.ask("/set", {"listen": False})
    p.until(lambda: not p.state()["playing"] and not p.moves(), "it still listens after the switch was turned off")
    for i in range(30):
        assert p.ask("/music", {"bands": KICK if i % 15 == 0 else LOUD, "beat": 5 if i % 15 == 0 else None}) == {}
        time.sleep(1 / 30)
    assert p.state()["playing"], "sound that another program sends must work with own ears off"
    p.quit()
    assert t.board.own() and json.loads((t.FOLDER / "KeyboardLights" / "settings.json").read_text())["listen"] is False


def pause(p, t):
    """Pause gives everything back. New colors from Launcher are taken over afterwards."""
    p.until(lambda: p.moves(), "it does not start")
    p.ask("/set", {"paused": True})
    p.until(t.board.own, "pause must give the keyboard's own lights back")
    t.board.saved = [(9, 9, 200)] * 108, 0x17, 120
    t.board.power()
    p.ask("/set", {"paused": False})
    p.until(lambda: p.moves(), "it does not go on after the pause")
    own = json.loads((t.FOLDER / "KeyboardLights" / "own-lights.json").read_text())
    assert own == {"back": False, "effect": 0x17, "bright": 120, "colors": [[9, 9, 200]] * 108}, "the new colors from Launcher were not taken over"
    p.quit()
    assert t.board.own()


def unplug(p, t):
    """Pulled out and put back, while a look runs."""
    p.until(lambda: p.moves(), "it does not start")
    t.board.plugged = False
    p.until(lambda: "USB cable" in p.state()["problem"], "it must say what to do")
    t.board.power()
    t.board.plugged = True
    p.until(lambda: not p.state()["problem"] and p.moves(), "it does not come back")
    p.quit()
    assert t.board.own()


def crash(p, t):
    """It was killed while its picture was on the keys. The next start must not take that picture for your colors."""
    p.until(lambda: p.moves(), "it does not start")
    assert t.board.colors != t.board.saved[0] and [tuple(c) for c in t.lights.MINE] == t.board.saved[0]
    p.quit()
    assert t.board.own()


def launcher_open(p, t):
    """The keyboard gives wrong answers for a while, as when Launcher is open. Pause and quit try again until it worked."""
    p.until(lambda: p.moves(), "it does not start")
    t.board.garble = 3
    p.ask("/set", {"paused": True})
    p.until(lambda: "not back yet" in p.state()["problem"], "it must say that the colors are not back")
    p.until(lambda: t.board.own() and not p.state()["problem"], "pause must try again")
    p.ask("/set", {"paused": False})
    p.until(lambda: p.moves(), "it does not go on after the pause")
    t.board.garble = 3
    p.quit()
    assert t.board.own(), "quit must try again"


def dark(p, t):
    """The owner has the lights all the way down. They must not come back bright."""
    p.until(lambda: p.moves(), "it does not start")
    assert t.board.bright > 0 and p.state()["home"] == 0
    p.quit()
    assert t.board.own() and t.board.bright == 0


def changed_since(p, t):
    """It ended well last time, and you changed your lights since. The new ones count, not those of the first day."""
    p.until(lambda: p.moves(), "it does not start")
    assert [tuple(c) for c in t.lights.MINE] == t.board.saved[0] and p.state()["home"] == 180
    p.quit()
    assert t.board.own()


def killed_then_removed(p, t):
    """It was killed, and the next one is told to quit at once, as when you uninstall."""
    p.quit()
    assert t.board.own(), "the picture of the killed program stays on the keys"


def private_keys(p, t):
    """The keys show that Backspace is held. The page and other programs do not."""
    p.ask("/set", {"look": "a"})
    time.sleep(1)
    calm, frame = list(t.board.colors), p.state()["frame"]
    held.add(0x08)
    p.until(lambda: sum(a != b for a, b in zip(calm, t.board.colors)) > 5, "the keyboard does not show it")
    for _ in range(20):
        assert p.state()["frame"] == frame, "the page shows which key you press"
        time.sleep(0.03)
    held.clear()
    p.ask("/set", {"play": "backspace"})
    p.until(lambda: p.state()["frame"] != frame, "the Try button must show on the page")
    p.quit()


def installer(p, t):
    """What the installer does: `quit`, on a PC with a proxy, and again when nothing runs."""
    os.environ.update(http_proxy="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9")
    p.until(lambda: p.moves(), "it does not start")
    p.ask("/set", {"look": "rain"})
    assert t.lights.is_ours(t.lights.ask_running("/about")) and not t.lights.is_ours("[]") and not t.lights.is_ours("")
    assert t.lights.quit_running() and not p.thread.is_alive() and t.board.own(), "it did not end"
    assert json.loads((t.FOLDER / "KeyboardLights" / "settings.json").read_text())["look"] == "rain", "the last choice was not saved"
    assert t.lights.quit_running(), "nothing runs, so there is nothing to wait for"
    # killed: the picture is still on the keys, and nobody is there to give the colors back
    import personal
    personal.save_own(t.board.saved[0], 5, 180, False, t.FOLDER / "KeyboardLights")
    t.board.colors, t.board.effect, t.board.bright = [(1, 255, 255)] * 108, 0x17, 90
    assert t.lights.quit_running() and t.board.own(), "uninstall after a crash must give the colors back"


def wrong_keyboard(p, t):
    """The right number on the plug, but 87 lights: hands off."""
    p.until(lambda: "nothing was changed" in p.state()["problem"], "it must say that it does not know this keyboard")
    time.sleep(1.5)
    assert all(m[0] == 0xA8 and m[1] in (1, 5) for m in t.board.messages), "only questions may be sent"
    p.quit()
    assert t.board.own() and not (t.FOLDER / "KeyboardLights" / "own-lights.json").exists()


def web_page(p, t):
    """Other web pages, wrong messages and wrong hosts get nothing."""
    import http.client
    def raw(method, path, body, **head):
        c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=5)
        c.request(method, path, body, head)
        return c.getresponse().status
    c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=5)
    c.request("GET", "/")
    assert c.getresponse().headers["X-Frame-Options"] == "DENY", "another page could put this one under its own buttons"
    assert raw("GET", "/", None) == 200 and raw("GET", "/state", None, Host="evil.example") == 403
    assert raw("POST", "/set", '{"look": "rain"}', **{"Content-Type": "text/plain"}) == 403
    assert raw("POST", "/quit", "{}", **{"Content-Type": "text/plain"}) == 403
    assert [p.ask("/set", b) for b in ({"look": "nope"}, {"bright": "x"}, {"opts": 5})] == [400] * 3
    assert p.ask("/music", {"bands": [1, 2]}) == 400 and p.state()["look"] == "aurora"
    p.quit()


STORIES = {f.__name__: f for f in (first_start, own_ears, pause, unplug, crash, launcher_open, dark, changed_since, killed_then_removed, private_keys,
                                    installer, wrong_keyboard, web_page)}
held = set()  # keys of this PC that are down, for private_keys


def one(name, port):
    import pretend as t
    if name == "wrong_keyboard":
        t.board.lights = 87
    if name == "dark":
        t.board.saved = *t.board.saved[:2], 0
        t.board.power()
    t.lights.windows_is_down = held.__contains__
    import personal
    if name == "changed_since":
        personal.save_own([(1, 2, 3)] * 108, 9, 50, True, t.FOLDER / "KeyboardLights")
    if name in ("crash", "killed_then_removed"):  # what a killed program leaves: its file, and its picture on the keys
        personal.save_own(t.board.saved[0], 5, 180, False, t.FOLDER / "KeyboardLights")
        t.board.colors, t.board.effect = [(n, 255, 255) for n in range(108)], 0x17
    p = t.Program(port)
    STORIES[name](p, t)
    assert not t.board.bad, f"messages that must never be sent: {t.board.bad[:3]}"
    print(f"{name} OK: {STORIES[name].__doc__.strip()}", flush=True)
    os._exit(0)


def main():
    if len(sys.argv) > 1:
        return one(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 8791)
    run = lambda job: (job[1], subprocess.run([sys.executable, __file__, job[1], str(8791 + job[0])], capture_output=True, text=True, timeout=90))
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(run, enumerate(STORIES)))
    for name, r in done:
        print(r.stdout.strip() if r.returncode == 0 else f"FAILED {name}\n{r.stdout}{r.stderr}")
    raise SystemExit(1 if any(r.returncode for _, r in done) else 0)


if __name__ == "__main__":
    main()
