"""The little that is needed to use Windows' sound objects from Python, without a library."""
import ctypes
import uuid
from ctypes import HRESULT, POINTER, byref, c_int, c_uint, c_void_p


def guid(text):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


ENUMERATOR, I_ENUMERATOR = guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), guid("A95664D2-9614-4F35-A746-DE8DB63617E6")


class Com:
    """One Windows object. call(n) runs its n-th function and raises OSError when that fails."""

    def __init__(self, at):
        self.at = at

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        at, self.at = self.at, None
        if at:
            ctypes.WINFUNCTYPE(c_uint, c_void_p)(self.function(2, at))(at)

    def function(self, n, at=None):
        return ctypes.cast(ctypes.cast(at or self.at, POINTER(c_void_p))[0], POINTER(c_void_p))[n]

    def call(self, n, *args):
        ctypes.WINFUNCTYPE(HRESULT, c_void_p, *map(type, args))(self.function(n))(self.at, *args)

    def number(self, n):
        out = c_int()
        self.call(n, ctypes.pointer(out))
        return out.value

    def object(self, n, *args):
        out = c_void_p()
        self.call(n, *args, ctypes.pointer(out))
        return Com(out.value)


def start():
    """Once in every thread that uses these objects."""
    ctypes.oledll.ole32.CoInitializeEx(None, 0)


def devices():
    """The list of all sound devices."""
    at = c_void_p()
    ctypes.oledll.ole32.CoCreateInstance(byref(ENUMERATOR), None, 23, byref(I_ENUMERATOR), byref(at))
    return Com(at.value)
