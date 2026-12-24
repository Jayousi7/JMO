"""Reads and writes Windows .lnk files through the shell's own COM objects.

Unlike WScript.Shell this keeps non-English letters, and it can set the app's taskbar identity.
"""

import ctypes
import uuid
from contextlib import contextmanager
from ctypes import POINTER, byref, c_int, c_ushort, c_void_p, c_wchar_p
from dataclasses import dataclass
from pathlib import Path

SHELL_LINK = "00021401-0000-0000-C000-000000000046"
I_SHELL_LINK = "000214F9-0000-0000-C000-000000000046"
I_PERSIST_FILE = "0000010B-0000-0000-C000-000000000046"
I_PROPERTY_STORE = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"
APP_ID = "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"  # with number 5: AppUserModel.ID
LONG = 32768


@dataclass(frozen=True)
class Link:
    target: str
    arguments: str
    folder: str  # the working directory
    icon: str
    comment: str


class _Key(ctypes.Structure):
    _fields_ = [("id", ctypes.c_byte * 16), ("number", ctypes.c_ulong)]


class _Text(ctypes.Structure):
    """A PROPVARIANT holding a string."""

    _fields_ = [("kind", c_ushort), ("reserved", c_ushort * 3), ("text", c_wchar_p),
                ("rest", c_void_p)]


def _guid(text: str):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _call(thing: c_void_p, slot: int, *args, types=()) -> None:
    """Call a COM method by its place in the interface. Raises OSError if it fails."""
    table = ctypes.cast(thing, POINTER(POINTER(c_void_p))).contents
    ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *types)(table[slot])(thing, *args)


def _release(thing: c_void_p) -> None:
    table = ctypes.cast(thing, POINTER(POINTER(c_void_p))).contents
    ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(table[2])(thing)


@contextmanager
def _part(thing: c_void_p, interface: str):
    out = c_void_p()
    _call(thing, 0, _guid(interface), byref(out), types=(c_void_p, c_void_p))
    try:
        yield out
    finally:
        _release(out)


@contextmanager
def _shell_link():
    ole = ctypes.OleDLL("ole32")
    started = ctypes.WinDLL("ole32").CoInitializeEx(None, 2) >= 0  # Qt may have done it already
    try:
        link = c_void_p()
        ole.CoCreateInstance(_guid(SHELL_LINK), None, 1, _guid(I_SHELL_LINK), byref(link))
        try:
            yield link
        finally:
            _release(link)
    finally:
        if started:
            ctypes.WinDLL("ole32").CoUninitialize()


def write(path: Path, link: Link, app_id: str) -> None:
    with _shell_link() as shell:
        for slot, text in ((20, link.target), (11, link.arguments), (9, link.folder),
                           (7, link.comment)):
            _call(shell, slot, text, types=(c_wchar_p,))
        _call(shell, 17, link.icon, 0, types=(c_wchar_p, c_int))
        with _part(shell, I_PROPERTY_STORE) as store:
            key = _Key(_guid(APP_ID), 5)
            value = _Text(31, (c_ushort * 3)(), app_id, None)
            _call(store, 6, byref(key), byref(value), types=(c_void_p, c_void_p))
            _call(store, 7)
        with _part(shell, I_PERSIST_FILE) as file:
            _call(file, 6, str(path), 1, types=(c_wchar_p, c_int))


def read(path: Path) -> Link:
    with _shell_link() as shell:
        with _part(shell, I_PERSIST_FILE) as file:
            _call(file, 5, str(path), 0, types=(c_wchar_p, ctypes.c_ulong))
        text, number = ctypes.create_unicode_buffer(LONG), c_int()

        def get(slot: int) -> str:
            _call(shell, slot, text, LONG, types=(c_wchar_p, c_int))
            return text.value

        _call(shell, 3, text, LONG, None, 4, types=(c_wchar_p, c_int, c_void_p, ctypes.c_ulong))
        target = text.value
        comment, folder, arguments = get(6), get(8), get(10)
        _call(shell, 16, text, LONG, byref(number), types=(c_wchar_p, c_int, c_void_p))
        return Link(target, arguments, folder, text.value, comment)
