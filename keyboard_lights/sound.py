"""What this PC plays now, as 32 loudness numbers, about 30 times a second.

  python sound.py     5 seconds of it as a small meter

It reads what goes to the default speakers. Nothing is recorded, saved or sent anywhere: each moment of sound becomes
32 numbers and is gone. The microphone is never opened. While the PC is silent no sound stream is open, only
Windows' own volume meter is read, because an open stream can keep a PC from going to sleep.
"""
import ctypes
import math
import sys
import threading
import time
from ctypes import c_int, c_int64, c_uint32, c_void_p

import numpy as np

import com
from com import guid

SIZE, COUNT, LOW, HIGH = 1024, 32, 20.0, 16000.0
I_CLIENT, I_CAPTURE = guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"), guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
I_METER = guid("C02216F6-8C67-4B5B-9D00-D008E73E0064")
LOOPBACK, SILENT = 0x20000, 2
FPS, REST = 30, 10        # REST: seconds of silence before the stream is closed


class Bands:
    """32 bands from 20 Hz to 16 kHz, evenly spread as the ear hears them. 0 is -70 dB, 255 is -10 dB."""

    def __init__(self, rate):
        self.window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(SIZE) / SIZE)
        self.norm = 2 / (SIZE * (self.window ** 2).sum())
        step, ratio, low, top = rate / SIZE, (HIGH / LOW) ** (1 / COUNT), LOW, SIZE // 2
        self.parts = []
        for _ in range(COUNT):
            high = low * ratio
            a, b = min(max(math.ceil(low / step), 1), top), min(max(math.ceil(high / step), 1), top + 1)
            if b > a:
                self.parts.append((a, b, 1.0))
            else:  # narrower than one step: a share of the nearest one
                near = min(max(int((low * high) ** 0.5 / step + 0.5), 1), top)
                self.parts.append((near, near + 1, min((high - low) / step, 1)))
            low = high

    def of(self, samples):
        """samples: the newest 1024 or more, mono, -1 to 1."""
        s = np.asarray(samples[-SIZE:], float)
        if len(s) < SIZE:
            s = np.concatenate([np.zeros(SIZE - len(s)), s])
        if np.abs(s).max() < 1e-5:
            return [0] * COUNT
        power = np.abs(np.fft.rfft(s * self.window)) ** 2
        out = []
        for a, b, share in self.parts:
            db = 10 * math.log10(max(power[a:b].sum() * self.norm * share, 1e-18))
            out.append(round(min(1, max(0, (db + 70) / 60)) * 255))
        return out


class Format(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", ctypes.c_uint16), ("channels", ctypes.c_uint16), ("rate", c_uint32), ("bytes", c_uint32),
                ("align", ctypes.c_uint16), ("bits", ctypes.c_uint16), ("extra", ctypes.c_uint16)]


class Speakers:
    """The default speakers of this moment. Needs com.start() first, in the same thread."""

    def __init__(self):
        with com.devices() as all_devices:
            self.device = all_devices.object(4, c_int(0), c_int(0))
        self.meter = self.client = self.reader = None
        try:
            text = c_void_p()
            self.device.call(5, ctypes.pointer(text))
            self.name = ctypes.wstring_at(text.value)
            ctypes.windll.ole32.CoTaskMemFree(text)
            self.meter = self.part(I_METER)
        except Exception:
            self.close()
            raise

    def part(self, kind):
        return self.device.object(3, ctypes.pointer(kind), c_uint32(23), c_void_p())

    def loud(self):
        """How loud right now, 0 to 1, without opening the sound."""
        out = ctypes.c_float()
        self.meter.call(3, ctypes.pointer(out))
        return out.value

    def open(self):
        self.client, at = self.part(I_CLIENT), c_void_p()
        self.client.call(8, ctypes.pointer(at))
        form = ctypes.cast(at, ctypes.POINTER(Format))[0]
        self.rate, self.channels, bits = form.rate, form.channels, form.bits
        try:
            if bits != 32:
                raise ValueError(f"expected 32 bit sound from Windows, got {bits}")
            self.client.call(3, c_int(0), c_uint32(LOOPBACK), c_int64(2_000_000), c_int64(0), at, c_void_p())
        finally:
            ctypes.windll.ole32.CoTaskMemFree(at)
        self.reader = self.client.object(14, ctypes.pointer(I_CAPTURE))
        self.client.call(10)
        self.recent, self.heard, self.bands = np.zeros(SIZE), time.perf_counter(), Bands(self.rate)

    def shut(self):
        """Close the sound, keep the meter."""
        if self.client:
            try:
                self.client.call(11)
            except OSError:
                pass
        for part in (self.reader, self.client):
            if part:
                part.close()
        self.reader = self.client = None

    def close(self):
        self.shut()
        for part in (self.meter, self.device):
            if part:
                part.close()

    def read(self):
        """The 32 numbers of this moment."""
        while self.reader.number(5):
            data, frames, flags = c_void_p(), c_uint32(), c_uint32()
            self.reader.call(3, ctypes.pointer(data), ctypes.pointer(frames), ctypes.pointer(flags), c_void_p(), c_void_p())
            n = frames.value
            if flags.value & SILENT or not n:
                new = np.zeros(n)
            else:
                raw = np.ctypeslib.as_array(ctypes.cast(data, ctypes.POINTER(ctypes.c_float)), (n * self.channels,))
                new = raw.reshape(-1, self.channels).mean(1).astype(float)
            self.reader.call(4, c_uint32(n))
            self.recent = np.concatenate([self.recent, new])[-SIZE:]
            self.heard = time.perf_counter()
        if time.perf_counter() - self.heard > 0.1:  # Windows sends nothing at all while nothing plays
            self.recent = np.zeros(SIZE)
        return self.bands.of(self.recent)


class Ear:
    """Listens in its own thread and calls hear(bands) about 30 times a second, only while something plays.

    wanted(): may it listen now? make: gives a new Speakers; the tests give a pretend one."""

    def __init__(self, stop, wanted, hear, make=Speakers):
        self.stop, self.wanted, self.hear, self.make = stop, wanted, hear, make
        self.open, self.problem = False, ""   # is a sound stream open, and why it cannot listen
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        try:
            com.start()
        except OSError as e:
            self.problem = type(e).__name__
            return
        while not self.stop.is_set():
            speakers = None
            try:
                if self.wanted():
                    speakers = self.make()
                    self.problem = ""
                    self.follow(speakers)
            except (OSError, ValueError) as e:  # unplugged, or no speakers at all: look again in a moment
                self.problem = type(e).__name__
            finally:
                self.open = False
                if speakers:
                    speakers.close()
            self.stop.wait(1)

    def follow(self, speakers):
        """Until it is no longer wanted, or Windows has other default speakers."""
        sounded, looked = -99.0, time.perf_counter()
        while self.wanted() and not self.stop.is_set():
            now = time.perf_counter()
            if now - looked > 3:
                looked, other = now, self.make()
                same = other.name == speakers.name
                other.close()
                if not same:
                    return
            if not self.open:
                if speakers.loud() < 0.0005:
                    self.stop.wait(0.2)
                    continue
                speakers.open()
                self.open, sounded = True, now
            bands = speakers.read()
            if max(bands) >= 8:
                sounded = now
            if now - sounded > REST:
                speakers.shut()
                self.open = False
                continue
            if now - sounded < 1:
                self.hear(bands)
            time.sleep(max(0.001, 1 / FPS - (time.perf_counter() - now)))  # stop.wait() rounds up to 16 ms steps


def self_check():
    """Pretend speakers: silence opens nothing, sound does, and a change of speakers is followed."""
    global REST
    normal, REST = REST, 1.2
    made, heard, shuts, stop, wanted = [], [], [], threading.Event(), [True]

    class Pretend:
        name, sound = "one", 0.0

        def __init__(self):
            self.name, self.opened = Pretend.name, 0
            made.append(self)

        def loud(self):
            return Pretend.sound

        def open(self):
            self.opened += 1

        def read(self):
            return [100 if Pretend.sound else 0] * COUNT

        def shut(self):
            shuts.append(self)

        def close(self):
            pass

    def soon(what, text, seconds=6):
        end = time.perf_counter() + seconds
        while not what():
            assert time.perf_counter() < end, text
            time.sleep(0.02)

    tone = Bands(48000).of(np.sin(2 * np.pi * 1000 * np.arange(SIZE) / 48000) * 0.3)
    assert 16 <= tone.index(max(tone)) <= 20 and max(tone) > 200 and Bands(44100).of(np.zeros(10)) == [0] * COUNT, tone
    ear = Ear(stop, lambda: wanted[0], heard.append, Pretend)
    time.sleep(0.6)
    assert not heard and not ear.open and not any(m.opened for m in made), "a silent PC must not get an open sound stream"
    Pretend.sound = 0.5
    soon(lambda: len(heard) > 5 and ear.open, "it does not hear")
    Pretend.name = "two"
    soon(lambda: made[-1].name == "two" and made[-1].opened, "it does not follow to the new speakers")
    Pretend.sound = 0.0
    soon(lambda: shuts and not ear.open, "the stream stays open after the music stopped")
    Pretend.sound = 0.5
    soon(lambda: ear.open, "it does not hear the next song")
    began, count = time.perf_counter(), len(heard)
    time.sleep(1)
    rate = (len(heard) - count) / (time.perf_counter() - began)
    assert 20 < rate < 34, f"{rate:.0f} readings a second"
    wanted[0] = False
    soon(lambda: not ear.open, "it listens although it is switched off")
    count = len(heard)
    time.sleep(0.3)
    assert len(heard) == count
    stop.set()
    ear.thread.join(3)
    assert not ear.thread.is_alive()
    REST = normal
    print("listening OK: closed while silent, follows the speakers, stops when switched off")


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        self_check()
        raise SystemExit
    com.start()
    ear = Speakers()
    print(f"loudness {ear.loud():.3f}")
    ear.open()
    print(f"{ear.rate} Hz, {ear.channels} channels")
    loudest = 0
    for _ in range(150):
        b = ear.read()
        loudest = max(loudest, *b)
        print("\r" + "".join(" .:-=+*#%@"[min(9, v // 26)] for v in b), end="", flush=True)
        time.sleep(1 / 30)
    ear.close()
    print("\nHeard something." if loudest else "\nSilence. Is something playing, on the default speakers?")
