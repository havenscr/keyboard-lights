"""How full is the keyboard's battery? Only over the 2.4 GHz receiver, and only with changed firmware (docs/PROTOCOL.md).

The PC sends one message, C0. The keyboard answers with an unused media key: 0x300 plus the percent, then 0 for
"released". Windows does nothing with that code. It is asked every 30 seconds, and only while you type, so a
resting keyboard stays asleep. battery.csv gets one line every 10 minutes, and when the level
jumps by 3 or more: time, percent.

The same question shows when the radio freezes: four tries with no answer while you were just typing. radio.csv
then gets a line, and another one when answers come back. It also holds the number of key messages and light
messages of each minute you typed in, never which keys.
"""
import time

ASK, BASE, EVERY, TRIES, KEEP, AWAKE = [0xC0], 0x300, 30, 4, 600, 120


class Battery:
    def __init__(self, ear, log=None):
        self.ear, self.log = ear, log          # ear: the receiver's media key channel, or None
        self.next, self.tries, self.asked = 0.0, 0, -99.0
        self.percent = self.at = self.lost = None  # lost: since when nothing came back
        self.wrote, self.saved, self.minute = -1e9, 0, None

    @classmethod
    def on(cls, vendor, receiver, log):
        """Listens to the receiver. Without that channel it stays silent and never asks."""
        try:
            import hid
            path = next(d["path"] for d in hid.enumerate(vendor, receiver) if d["usage_page"] == 0x0C)
            ear = hid.device()
            ear.open_path(path)
            ear.set_nonblocking(1)
            return cls(ear, log)
        except (OSError, StopIteration):
            return cls(None, log)

    def close(self):
        if self.ear:
            self.ear.close()

    def step(self, tell, now, key_age, keys=0, lights=0):
        """Call it every frame. True when a new number came in. keys and lights: messages counted so far."""
        if not self.ear:
            return False
        new = False
        while m := self.ear.read(64):
            code = m[1] | m[2] << 8 if len(m) >= 3 else 0
            if BASE <= code <= BASE + 100 and now - self.asked < 10:
                self.percent, self.at, self.tries, self.next, new = code - BASE, time.time(), 0, now + EVERY, True
                if now - self.wrote >= KEEP - 5 or abs(self.percent - self.saved) >= 3:  # a jump is written at once
                    self.wrote, self.saved = now, self.percent
                    self.write("battery.csv", str(self.percent))
                if self.lost is not None:
                    self.write("radio.csv", f"answers again,after {now - self.lost:.0f} s")
                    self.lost = None
        # Once lost, keep asking for 10 minutes: that shows when it came back.
        if now >= self.next and (key_age < AWAKE or self.lost is not None and now - self.lost < 600):
            if self.tries == 0:
                self.first = now
            tell(ASK)
            self.asked, self.tries = now, self.tries + 1
            self.next = now + 2  # a lost message: again in 2 seconds
            if self.tries > TRIES:
                self.tries, self.next = 0, now + (10 if key_age >= AWAKE or self.lost is not None else EVERY)
                if self.lost is None:
                    self.lost, self.next = self.first, now + 10
                    self.write("radio.csv", f"NO ANSWER,last key {key_age:.0f} s ago,battery {self.percent}%,lights sent {lights - (self.minute or (0, 0, 0))[2]} this minute")
        if self.minute is None or now - self.minute[0] >= 60:
            if self.minute and keys != self.minute[1]:
                self.write("radio.csv", f"minute,keys {keys - self.minute[1]},lights {lights - self.minute[2]}")
            self.minute = now, keys, lights
        return new

    def write(self, name, text):
        if not self.log:
            return
        try:
            path = self.log.with_name(name)
            path.parent.mkdir(exist_ok=True)
            if name == "radio.csv" and path.exists() and path.stat().st_size > 1_000_000:
                path.replace(path.with_name("radio-old.csv"))
            with path.open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')},{text}\n")
        except OSError:
            pass


REST = 600                 # a pause up to this long still counts as use: the lights stay on that long
SURE = 3, 5                # hours of use and percent lost before there is an estimate


def rows(path):
    """(time, rest of the line) of a log; damaged lines are left out."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        when, _, text = line.partition(",")
        try:
            out.append((time.mktime(time.strptime(when, "%Y-%m-%d %H:%M:%S")), text))
        except (ValueError, OverflowError):
            pass
    return out


def history(log, now=None):
    """The last 14 days for the graph: [[time, percent], ...], and how many hours of use are left.

    Only hours of use count, not the hours of the clock: the minutes with typing in radio.csv, with
    pauses up to 10 minutes. By cable nothing is logged, so that never counts. "left" stays None until
    the log holds enough; "hours" and "lost" say how much it holds."""
    now, points = now or time.time(), []
    for at, text in rows(log):
        if text.isdecimal() and now - 14 * 86400 <= at <= now + 60 and int(text) <= 100:
            points.append([round(at), int(text)])
    radio = rows(log.with_name("radio-old.csv")) + rows(log.with_name("radio.csv"))
    used = [at for at, text in radio if text.startswith("minute,")]
    cable = [at for at, text in radio if text == "cable"]

    def hours(a, b):
        t = [x for x in used if a < x <= b]
        return sum(min(y - x, 60 if y - x > REST else REST) for x, y in zip([a, *t], t)) / 3600

    both = [p for p in points if used and p[0] >= used[0] - 60]  # before the typing log there are no hours to count
    runs, run = [], both[:1]  # stretches where the battery only went down
    for p in both[1:]:
        was = run[-1]
        took = hours(was[0], p[0])
        charged = p[1] > was[1] + 1 or any(was[0] < c <= p[0] for c in cable)
        wrong = was[1] - p[1] >= 5 and was[1] - p[1] > 40 * took  # no battery empties that fast
        if charged or wrong:
            runs.append(run)
            run = [p]
        else:
            run.append(p)
    runs.append(run)
    total = sum(hours(r[0][0], r[-1][0]) for r in runs if len(r) > 1)
    lost = sum(max(0, r[0][1] - r[-1][1]) for r in runs if len(r) > 1)
    left = round(points[-1][1] * total / lost, 1) if points and total >= SURE[0] and lost >= SURE[1] else None
    return {"points": points, "left": left, "hours": round(total, 1), "lost": lost}


def self_check():
    write = Battery.write

    class Ear:
        def __init__(self):
            self.box = []

        def read(self, _):
            return self.box.pop(0) if self.box else []

    def run(answers, seconds, key_age=lambda s: 5, level=lambda n: 87):
        ear, asked, seen = Ear(), [], []
        b = Battery(ear)
        for i in range(seconds * 20):
            now = i / 20

            def tell(m):
                asked.append(now)
                assert m == [0xC0]
                if answers(len(asked)):
                    ear.box += [[12, level(len(asked)), 3], [12, 0, 0]]
            if b.step(tell, now, key_age(now)):
                seen.append((now, b.percent))
        return asked, seen, b

    lines, Battery.write = [], lambda self, name, text: lines.append((name, text))
    asked, seen, _ = run(lambda n: True, 1500)
    assert len(asked) == len(seen) == 50 and all(p == 87 for _, p in seen), (asked, seen)
    assert [n for n, _ in lines] == ["battery.csv"] * 3, lines
    asked, seen, _ = run(lambda n: n % 3 == 0, 65)
    assert [round(t) for t in asked[:3]] == [0, 2, 4] and len(seen) == 2, (asked, seen)
    lines.clear()
    run(lambda n: True, 200, level=lambda n: 87 if n < 3 else 60)
    assert [t for _, t in lines] == ["87", "60"], ("a jump must be written at once", lines)
    lines.clear()
    asked, seen, b = run(lambda n: not 3 <= n <= 40, 400)  # answers, then a freeze, then answers again
    radio = [t for n, t in lines if n == "radio.csv"]
    assert len(radio) == 2 and radio[0].startswith("NO ANSWER") and radio[1].startswith("answers again") and b.lost is None, radio
    asked, seen, _ = run(lambda n: False, 3000, lambda s: 5 if s < 60 else s)
    assert max(asked) < 620 and not seen, "must stop asking a keyboard that is off"
    assert run(lambda n: True, 1300, lambda s: 199)[0] == [], "asked while nobody types"
    Battery.write = write
    b = Battery(ear := Ear())
    ear.box = [[12, 0xE9, 0], [12, 87, 3]]  # volume up, and a number nobody asked for
    assert not b.step(lambda m: None, -1, 5) and b.percent is None
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        log, start = Path(d) / "b.csv", time.mktime((2026, 12, 20, 8, 0, 0, 0, 0, -1))
        assert history(log) == {"points": [], "left": None, "hours": 0, "lost": 0}
        stamp = lambda h: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start + h * 3600))

        def use(readings, spans, cable=()):
            """readings: (hour, percent). spans: (from, to) hours with typing every minute."""
            log.write_text("junk\n" + "".join(f"{stamp(h)},{p}\n" for h, p in readings), encoding="utf-8")
            lines = [(a + i / 60, "minute,keys 9,lights 9") for a, b in spans for i in range(1, round((b - a) * 60) + 1)] + [(h, "cable") for h in cable]
            log.with_name("radio.csv").write_text("".join(f"{stamp(h)},{t}\n" for h, t in sorted(lines)), encoding="utf-8")
            return history(log, start + 200 * 3600)

        # 8 hours of work a day, 10 percent each: 80 percent is 64 hours of use, not 8 days
        got = use([(0, 100), (8, 90), (24, 90), (32, 80)], [(0, 8), (24, 32)])
        assert abs(got["left"] - 64) < 1 and abs(got["hours"] - 16) < 0.2 and got["lost"] == 20, got
        assert use([(0, 90), (2, 80)], [(0, 2)])["left"] is None, "too early to tell"
        assert use([(0, 90), (9, 87)], [(0, 9)])["left"] is None, "too little lost to tell"
        got = use([(0, 90), (4, 80), (6, 95), (10, 85)], [(0, 4), (6, 10)])
        assert abs(got["left"] - 34) < 1, ("a charge in between must not count", got)
        got = use([(0, 90), (4, 80), (6, 81), (10, 71)], [(0, 4), (6, 10)], cable=[5])
        assert got["lost"] == 20 and abs(got["hours"] - 8) < 0.2, ("time on the cable must not count", got)
        got = use([(0, 84), (4, 79), (4.1, 55), (4.2, 79), (8, 74)], [(0, 8)])
        assert got["lost"] == 10 and 50 < got["left"] < 65, ("one wrong reading must not count", got)
        got = use([(0, 100), (10, 85), (14, 75)], [(10, 14)])
        assert got["lost"] == 10 and abs(got["left"] - 30) < 1, ("a loss from before the typing log must not count", got)
        got = use([(0, 90), (4, 80)], [(i / 4, i / 4 + 1 / 60) for i in range(16)])
        assert got["hours"] < 1 and got["left"] is None, ("a key every 15 minutes is not four hours of use", got)
        log.write_bytes(b"\xff\xfe2\x00\n2026-12-20 08:00:00,50\n99999-99-99 0:0:0,5\n")
        assert history(log, start + 60)["points"][0][1] == 50, "a damaged line must not stop the program"
    print("battery OK: asks every 30 seconds while you type, logs a freeze and its end, stops for a keyboard that is off, counts hours of use")


if __name__ == "__main__":
    self_check()
