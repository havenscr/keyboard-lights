"""Is any program using a microphone right now?

Asks Windows which programs hold a recording session, on every microphone, every 2 seconds. No sound is ever
opened or read. It cannot see a mute button inside a meeting program. Any failure means "no".
"""
import ctypes
import threading
from ctypes import c_int, c_uint, c_void_p

import com
from com import guid

EVERY, CAPTURE, IN_USE = 2, 1, 1
I_MANAGER = guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")


def in_use():
    """Needs com.start() first, in the same thread."""
    with com.devices() as all_devices, all_devices.object(3, c_int(CAPTURE), c_int(1)) as mics:
        for i in range(mics.number(3)):
            try:
                with mics.object(4, c_uint(i)) as mic, \
                        mic.object(3, ctypes.pointer(I_MANAGER), c_uint(23), c_void_p()) as manager, \
                        manager.object(5) as sessions:
                    for j in range(sessions.number(3)):
                        with sessions.object(4, c_int(j)) as session:
                            if session.number(3) == IN_USE:
                                return True
            except OSError:
                continue  # this one was just unplugged
    return False


class Mic:
    def __init__(self, stop):
        self.on, self.wanted, self.stop = False, True, stop
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self):
        try:
            com.start()
        except OSError:
            return
        while not self.stop.wait(EVERY):
            try:
                self.on = self.wanted and in_use()
            except (OSError, ValueError):
                self.on = False


if __name__ == "__main__":
    import time
    com.start()
    began = time.perf_counter()
    print("a program uses a microphone:", in_use(), f"({1000 * (time.perf_counter() - began):.0f} ms)")
