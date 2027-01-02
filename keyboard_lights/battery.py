"""How full is the keyboard's battery? Only over the 2.4 GHz receiver, and only with changed firmware (docs/PROTOCOL.md).

The PC sends one message, C0. The keyboard answers with an unused media key: 0x300 plus the percent, then 0 for
"released". Windows does nothing with that code. It is asked every 30 seconds, and only while you type, so a
resting keyboard stays asleep. battery.csv gets one line every 10 minutes, and when the level
jumps by 3 or more: time, percent.

The same question shows when the radio freezes: four tries with no answer while you were just typing. radio.csv
then gets a line, and another one when answers come back. It also holds the number of key messages and light
messages of each minute you typed in, how much light the keys gave, the look and the two battery savers, never which keys.
"""
import bisect
import functools
import itertools
import math
import re
import time

ASK, BASE, EVERY, TRIES, KEEP, AWAKE = [0xC0], 0x300, 30, 4, 600, 120


class Battery:
    def __init__(self, ear, log=None):
        self.ear, self.log = ear, log          # ear: the receiver's media key channel, or None
        self.next, self.tries, self.asked = 0.0, 0, -99.0
        self.percent = self.at = self.lost = None  # lost: since when nothing came back
        self.wrote, self.saved, self.minute = -1e9, 0, None
        self.light = [0.0, 0]  # sum and count of this minute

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

    def step(self, tell, now, key_age, keys=0, lights=0, light=0.0, note=""):
        """Call it every frame. True when a new number came in. keys and lights: messages counted so far.
        light: how much the keys shine now, 1 is one full color on every key (lights.py power())."""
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
        self.light = [self.light[0] + light, self.light[1] + 1]
        if self.minute is None or now - self.minute[0] >= 60:
            if self.minute and keys != self.minute[1]:
                self.write("radio.csv", f"minute,keys {keys - self.minute[1]},lights {lights - self.minute[2]},light {self.light[0] / self.light[1]:.3f},{note}")
            self.minute, self.light = (now, keys, lights), [0.0, 0]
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
SURE = 1                   # hours of use before there is an estimate: then it is known how long the lights are on
SETTLE = 2                 # hours of use after charging in which the level falls faster than the battery empties
# The keyboard's percent is only the voltage on a straight line: 3.5 V is 20, 4.1 V and more is 100. A lithium battery
# does not empty along that line, so 50 on the keyboard is nearly empty. This is the usual resting curve of such a
# battery, not one measured on this keyboard: (percent shown, charge really left).
CURVE = ((0, 0.4), (20, 3), (35, 5), (45, 10), (48, 15), (51, 20), (53, 25), (56, 30), (59, 35), (60, 40), (63, 45), (65, 50),
         (67, 55), (69, 60), (75, 65), (80, 70), (84, 75), (89, 80), (97, 85), (100, 88))


def charge(shown):
    """The charge really left, 0 to 100, for a percent the keyboard shows."""
    for (a, low), (b, high) in zip(CURVE, CURVE[1:]):
        if shown <= b:
            return low + (high - low) * (shown - a) / (b - a)
    return CURVE[-1][1]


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


# The drain in an hour of use, in 100ths of the battery: FLOOR * (1 + on * LIT + light * take).
# FLOOR: Keychron rates the V6 Ultra Hybrid at most 200 hours without lights. LIT: the same keyboard without magnetic
# switches is rated 660 hours without lights and 200 at the lowest light, so light at all costs 0.35 an hour, 0.7 of FLOOR.
# on: the share of the time the lights are on. light: as in lights.py power(). take is a guess; your own log moves it,
# the more the more it holds. OLD is the light of lines from before it was logged.
FLOOR, LIT, TAKE, OLD = 0.5, 0.7, 0.5, 0.9
IDLES = 2, 5, 10           # minutes without a key until the lights go off
TRUST = 25                 # the rating counts as much as this much charge lost in your own log


def learn(windows):
    """take from stretches of (charge lost, hours, share with lights on, average light), pulled to the first guess while they say little."""
    def miss(take):
        x = [h * (1 + LIT * on + take * e) for _, h, on, e in windows]
        k = sum(a * w[0] for a, w in zip(x, windows)) / (sum(a * a for a in x) or 1)
        return sum((w[0] - k * a) ** 2 for a, w in zip(x, windows)) / 2 + (math.log(take / TAKE) / 0.7) ** 2  # a loss is off by about 1
    return min((TAKE * 1.1 ** n for n in range(-20, 21)), key=miss)


def rate(lost, hours, on, shone, take):
    """The drain without lights in an hour. The level can stand still for hours of use, so a short log says little: the
    rating counts too. Never less than the rating, which is the most the maker promises."""
    return max(FLOOR, (lost + TRUST) / (hours + LIT * on + take * shone + TRUST / FLOOR))


def hours_now(known, light, idle):
    """Hours left with this much light and lights off after so many idle minutes, from what history() found."""
    m = known["model"]
    return round(m["charge"] / (m["rate"] * (1 + m["lit"][idle] * (LIT + m["take"] * light))), 1)


def history(log, now=None):
    """The last 14 days for the graph: [[time, percent], ...], and how many hours of use are left.

    Only hours of use count, not the hours of the clock: the minutes with typing in radio.csv, with
    pauses up to 10 minutes. By cable nothing is logged, so that never counts. "left" stays None for
    the first hour; "hours" and "lost" say how much the log holds. "model" is for hours_now()."""
    now, points = now or time.time(), []
    for at, text in rows(log):
        if text.isdecimal() and now - 14 * 86400 <= at <= now + 60 and int(text) <= 100:
            points.append([round(at), int(text)])
    radio = rows(log.with_name("radio-old.csv")) + rows(log.with_name("radio.csv"))
    lines = [(at, text) for at, text in radio if text.startswith("minute,") and at > now - 15 * 86400]
    used = [at for at, _ in lines]
    cable = [at for at, text in radio if text == "cable"]

    def part(text, name, other, most):
        """A number from a line; a damaged one, or one that cannot be, does not count."""
        found = re.search(rf",{name} (\d+(?:\.\d+)?)(?=,|$)", text)
        return float(found[1]) if found and float(found[1]) <= most else other

    def counts(gap):
        return min(gap, 60 if gap > REST else REST)

    gaps = [y - x for x, y in zip(used, used[1:])]
    light = [part(text, "light", OLD, 3) for _, text in lines]
    sums = lambda x: [0, *itertools.accumulate(x)]
    on = [min(gap, 60 + 60 * part(text, "idle", 10, 10)) for gap, (_, text) in zip(gaps, lines[1:])]
    use_sum, on_sum, shone_sum = sums(counts(g) for g in gaps), sums(on), sums(a * b for a, b in zip(light[1:], on))
    lit_sum = {n: sums(min(g, 60 + 60 * n) for g in gaps) for n in IDLES}  # the time with lights on, had they gone off after n minutes

    def total_of(sums, first, a, b):
        i, j = bisect.bisect_right(used, a), bisect.bisect_right(used, b)
        return (first(i, used[i] - a) + sums[j - 1] - sums[i]) / 3600 if j > i else 0

    def hours(a, b):
        return total_of(use_sum, lambda i, gap: counts(gap), a, b)

    def shining(a, b):
        """Like hours(), times how much light the keys gave."""
        return total_of(shone_sum, lambda i, gap: light[i] * min(gap, 660), a, b)

    def lights_on(a, b):
        return total_of(on_sum, lambda i, gap: min(gap, 660), a, b)

    def lit(n, a, b):
        return total_of(lit_sum[n], lambda i, gap: min(gap, 60 + 60 * n), a, b)

    def wrong(was, p):  # no battery empties that fast; right after a restart the keyboard says 60 for half a minute
        return was[1] - p[1] >= 5 and was[1] - p[1] > 40 * hours(was[0], p[0])

    both = [p for p in points if used and p[0] >= used[0] - 60]  # before the typing log there are no hours to count
    calm = [[b[0], sorted((a[1], b[1], c[1]))[1]] for a, b, c in zip(both, both[1:], both[2:])]  # one odd reading does not count
    both = both[:1] + calm + both[-1:] if len(both) > 1 else both
    if len(both) > 1 and wrong(*both[-2:]):
        both.pop()
    runs, run, full = [], both[:1], []  # stretches where the battery only went down; full: when it was charged
    bottom = run[0][1] if run else 0  # where the last climb began: a slow charger climbs 1 at a time
    for p in both[1:]:
        was, low = run[-1], min(q[1] for q in run)
        if low < run[0][1]:
            bottom = low
        charged = p[1] > low + 1
        if charged or wrong(was, p) or any(was[0] < c <= p[0] for c in cable):
            runs.append(run)
            run = [p]
            if p[1] >= min(was[1], bottom) + 5:  # 2 or 3 more is only a shaky reading
                full.append(p[0])
        else:
            run.append(p)
    runs.append(run)

    def fall(run):
        """The charge lost in a stretch, along the straight line through all its readings. From the first and the last
        alone, one shaky step of the keyboard moved the hours by a quarter."""
        x, y = [hours(run[0][0], p[0]) for p in run], [charge(p[1]) for p in run]
        mid = sum(x) / len(x)
        spread = sum((a - mid) ** 2 for a in x)
        return max(0, y[0] - y[-1] if len(run) < 4 or not spread else -sum((a - mid) * b for a, b in zip(x, y)) / spread * x[-1])

    def drain(runs):
        runs = [r for r in runs if len(r) > 1]
        return sum(hours(r[0][0], r[-1][0]) for r in runs), sum(fall(r) for r in runs)

    settled = [[p for p in r if not any(f <= p[0] and hours(f, p[0]) < SETTLE for f in full)] for r in runs]
    took = settled if drain(settled)[0] >= SURE else runs  # better a low number than none
    total, lost = drain(took)
    left, model = None, None
    if both and total >= SURE:
        windows = []
        for r in settled:  # pieces of an hour of use or more, so a step of 1 in the reading matters less
            first = r[0] if r else None
            for p in r[1:]:
                if (h := hours(first[0], p[0])) >= 1:
                    windows.append((charge(first[1]) - charge(p[1]), h, lights_on(first[0], p[0]) / h, shining(first[0], p[0]) / h))
                    first = p
        over = lambda f: sum(f(r[0][0], r[-1][0]) for r in took if len(r) > 1)
        take, have = learn(windows), charge(both[-1][1])
        each = rate(lost, total, over(lights_on), over(shining), take)
        left = round(have / (each * (1 + (LIT * over(lights_on) + take * over(shining)) / total)), 1)
        model = {"take": take, "rate": each, "charge": have, "lit": {n: over(functools.partial(lit, n)) / total for n in IDLES}}
    return {"points": points, "left": left, "hours": round(total, 1), "lost": round(lost, 1), "model": model}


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
        assert history(log) == {"points": [], "left": None, "hours": 0, "lost": 0, "model": None}
        stamp = lambda h: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start + h * 3600))

        def use(readings, spans, cable=(), light=lambda h: None):
            """readings: (hour, percent). spans: (from, to) hours with typing every minute."""
            log.write_text("junk\n" + "".join(f"{stamp(h)},{p}\n" for h, p in readings), encoding="utf-8")
            lines = [(a + i / 60, "minute,keys 9,lights 9" + (f",light {light(a + i / 60)},look rain,idle 10" if light(a) else "")) for a, b in spans for i in range(1, round((b - a) * 60) + 1)] + [(h, "cable") for h in cable]
            log.with_name("radio.csv").write_text("".join(f"{stamp(h)},{t}\n" for h, t in sorted(lines)), encoding="utf-8")
            return history(log, start + 200 * 3600)

        near = lambda got, hours, lost: got["left"] and abs(got["hours"] - hours) < 0.3 and abs(got["lost"] - lost) < 0.8

        def slope(a, b, high, rate, step=1 / 6):
            """A reading every 10 minutes from hour a to b, while the charge falls by rate every hour."""
            show = lambda real: min(range(101), key=lambda p: abs(charge(p) - real))
            return [(a + i * step, show(charge(high) - rate * i * step)) for i in range(round((b - a) / step) + 1)]

        assert [charge(p) for p in range(101)] == sorted(charge(p) for p in range(101)) and charge(100) == 88 and charge(0) < 1
        # 8 hours of work a day, about 1 of the charge each: 72 left is about 70 hours of use, not 9 days
        got = use(slope(0, 8, 100, 1) + slope(24, 32, 89, 1)[1:], [(0, 8), (24, 32)])
        assert 62 < got["left"] < 74 and abs(got["hours"] - 16) < 0.5, got
        assert use([(0, 90), (0.4, 89), (0.8, 88)], [(0, 0.8)])["left"] is None, "too early to tell"
        assert 60 < use([(0, 90), (4, 89), (9, 89)], [(0, 9)])["left"] < 90, "hardly anything lost: the rating decides"
        got = use([(0, 90), (4, 80), (6, 81), (7, 81), (10, 71)], [(0, 4), (6, 10)], cable=[5])
        assert abs(got["hours"] - 8) < 0.2, ("time on the cable must not count", got)
        got = use([(0, 84), (2, 81), (4, 79), (4.1, 60), (4.2, 79), (6, 76), (8, 74)], [(0, 8)])
        assert near(got, 8, charge(84) - charge(74)), ("one wrong reading must not count", got)
        got = use([(0, 84), (4, 79), (8, 74), (8.02, 60)], [(0, 8.1)])
        assert near(got, 8, charge(84) - charge(74)) and got["points"][-1][1] == 60 and got["left"] > 50, ("60 right after a restart must not count", got)
        got = use([(0, 100), (10, 85), (12, 80), (14, 75)], [(10, 14)])
        assert near(got, 4, charge(85) - charge(75)), ("a loss from before the typing log must not count", got)
        got = use([(0, 90), (2, 85), (4, 80)], [(i / 4, i / 4 + 1 / 60) for i in range(16)])
        assert got["hours"] < 1 and got["left"] is None, ("a key every 15 minutes is not four hours of use", got)
        # a keyboard that empties fast shows it; one whose level stands still for days never gets more than the rating
        fast, usual = (use(slope(0, 10, 90, rate), [(0, 10)]) for rate in (4, 1.1))
        assert fast["left"] / charge(fast["points"][-1][1]) < 0.75 * usual["left"] / charge(usual["points"][-1][1]), ("your own log must count", fast, usual)
        for days in (0, 10, 60):
            got = use([(0, 88), (2, 86), (4, 84)] + [(4 + i / 2, 83) for i in range(1, days * 2 + 1)], [(0, 4 + days)])
            assert 50 < got["left"] < charge(84) / FLOOR / (1 + LIT), ("more hours than the maker promises", days, got)
        # right after charging it falls 5 an hour for two hours, then 1 an hour: only the calm part counts
        after = slope(1, 3, 100, 5) + slope(3, 11, 87, 1)[1:]
        got = use([(0, 70), *after], [(0, 11)])
        assert 62 < got["left"] < 76 and got["hours"] < 9 and got["lost"] < 9, ("the first hours after charging must not count", got)
        # the lights: with the light of the log the hours are the same, with less light more, with a shorter rest more
        assert hours_now(got, OLD, 10) == got["left"] and hours_now(got, 0.2, 10) > hours_now(got, 0.5, 10) > got["left"] > hours_now(got, 1.5, 10)
        got = use([(0, 88), (4, 84), (9.6, 80)], [(i * 0.4, i * 0.4 + 1 / 6) for i in range(24)])  # 10 minutes of typing, 14 of rest
        assert hours_now(got, OLD, 2) > hours_now(got, OLD, 5) + 1 > hours_now(got, OLD, 10) + 2, ("less rest with lights on must give more hours", got["model"])
        assert abs(hours_now(got, OLD, 10) - got["left"]) < 0.2, got

        def lights_take(take):
            """20 hours of use, bright and dim by turns, on a keyboard whose lights take so much."""
            at, real, readings, light = 0, 74, [], lambda h: 1.5 if int(h / 2) % 2 else 0.2
            while at <= 20:
                readings.append((at, min(range(101), key=lambda p: abs(charge(p) - real))))
                real, at = real - 0.5 * (1 + LIT + take * light(at)) / 6, at + 1 / 6
            return use(readings, [(2 * i, 2 * i + 2) for i in range(10)], light=light)["model"]["take"]

        # a wall charger: nobody writes "cable", and the level climbs 1 at a time while you type
        slow = slope(0, 3, 90, 5) + [(3 + i / 6, 70 + i) for i in range(1, 30)] + slope(8, 12, 99, 5)
        got = use(slow, [(0, 12)])
        assert got["hours"] < 8 and got["left"] < 55, ("a slow charge must not count as use without loss", got)
        # one step of the keyboard, up or down, must not throw the hours around
        calm = [(i / 6, 88 - round(i / 8)) for i in range(36)]
        a, b = (use([*calm, (6, p)], [(0, 6.1)])["left"] for p in (83, 84))
        assert abs(a - b) < 0.12 * a, ("one shaky step moved the hours too far", a, b)
        # bursts last week, no breaks now: with nothing changed on the page, the hours are the measured ones
        got = use(slope(0, 6, 90, 1) + slope(20, 27, 82, 1)[1:], [(i / 4, i / 4 + 1 / 60) for i in range(24)] + [(20, 27)], cable=[10])
        assert abs(hours_now(got, OLD, 10) - got["left"]) < 0.3, ("the rests of another week must not count", got)
        for bad in ("1.2.3", ".", "2026-12-20 08:00:00", "99", ""):
            log.with_name("radio.csv").write_text("".join(f"{stamp(i / 60)},minute,keys 9,lights 9,light {bad},look rain,idle {bad}\n" for i in range(600)), encoding="utf-8")
            got = history(log, start + 200 * 3600)
            assert got["model"] is None or 40 < got["left"] < 80, ("a damaged number in the log must not count", bad, got)

        few, much = lights_take(0.3), lights_take(2.2)
        assert 0.7 * TAKE < few < 1.2 * TAKE < 1.3 * TAKE < much, ("your own log must decide", few, much)
        assert learn([]) == learn([(1, 1, 1, 0.9)]) == TAKE, "one light level says nothing about the lights"
        log.write_bytes(b"\xff\xfe2\x00\n2026-12-20 08:00:00,50\n99999-99-99 0:0:0,5\n")
        assert history(log, start + 60)["points"][0][1] == 50, "a damaged line must not stop the program"
    print("battery OK: asks every 30 seconds while you type, logs a freeze and its end, stops for a keyboard that is off, counts hours of use")


if __name__ == "__main__":
    self_check()
