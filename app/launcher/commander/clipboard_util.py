"""Clipboard snapshot / restore / set, using raw Win32 calls.

Why not ``win32clipboard``: pywin32 converts some formats on the way out
(``CF_HDROP`` becomes a list of paths, ``CF_BITMAP`` a GDI handle), which
cannot be put back byte for byte.  Here every *memory-backed* format is
copied as raw bytes with ``GetClipboardData`` + ``GlobalLock`` and later
restored with ``GlobalAlloc`` + ``SetClipboardData``.

Formats that are GDI handles (bitmaps, metafiles, palettes, owner-drawn
formats) cannot be read as memory, so they are reported in
``Snapshot.skipped`` and lost if a restore happens.  Text, Unicode text,
HTML/RTF from browsers, file lists (``CF_HDROP``) and application-private
memory formats all round-trip fine.
"""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes as wt
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.CloseClipboard.restype = wt.BOOL
user32.EmptyClipboard.restype = wt.BOOL
user32.EnumClipboardFormats.argtypes = [wt.UINT]
user32.EnumClipboardFormats.restype = wt.UINT
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
user32.IsClipboardFormatAvailable.restype = wt.BOOL

kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
kernel32.GlobalFree.restype = wt.HGLOBAL
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalUnlock.restype = wt.BOOL
kernel32.GlobalSize.argtypes = [wt.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t

GMEM_MOVEABLE = 0x0002

CF_TEXT = 1
CF_BITMAP = 2
CF_METAFILEPICT = 3
CF_OEMTEXT = 7
CF_DIB = 8
CF_PALETTE = 9
CF_UNICODETEXT = 13
CF_ENHMETAFILE = 14
CF_HDROP = 15
CF_DIBV5 = 17

# Formats that are GDI handles / owner-drawn: no memory copy possible.
_SKIPPED_FORMATS = {
    CF_BITMAP,
    CF_METAFILEPICT,
    CF_PALETTE,
    CF_ENHMETAFILE,
    0x0080,  # CF_OWNERDISPLAY
    0x0082,  # CF_DSPBITMAP
    0x0083,  # CF_DSPMETAFILEPICT
    0x008E,  # CF_DSPENHMETAFILE
}

# Text-like formats: trim the GlobalSize padding down to the terminator.
_TEXT_FORMATS = {CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT}


@dataclass
class Snapshot:
    """Raw bytes of every restorable clipboard format."""

    formats: dict[int, bytes] = field(default_factory=dict)
    skipped: list[int] = field(default_factory=list)
    ok: bool = False

    def __bool__(self) -> bool:
        return self.ok


def _open_clipboard(retries: int = 25, delay: float = 0.02) -> bool:
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def _trim_text(fmt: int, data: bytes) -> bytes:
    """Strip the tail padding that GlobalSize includes."""
    if fmt == CF_UNICODETEXT:
        end = len(data) - (len(data) % 2)
        for i in range(0, end, 2):
            if data[i] == 0 and data[i + 1] == 0:
                return data[: i + 2]
        return data[:end]
    nul = data.find(b"\x00")
    return data[: nul + 1] if nul >= 0 else data


def snapshot() -> Snapshot:
    """Read the whole clipboard into memory (best effort)."""
    snap = Snapshot()
    if not _open_clipboard():
        logger.warning("clipboard: could not open the clipboard for reading")
        return snap

    try:
        fmt = 0
        while True:
            fmt = user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if fmt in _SKIPPED_FORMATS:
                snap.skipped.append(fmt)
                continue
            handle = user32.GetClipboardData(fmt)
            if not handle:
                continue
            size = kernel32.GlobalSize(handle)
            if not size:
                snap.skipped.append(fmt)
                continue
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                snap.skipped.append(fmt)
                continue
            try:
                data = ctypes.string_at(ptr, size)
            finally:
                kernel32.GlobalUnlock(handle)
            if fmt in _TEXT_FORMATS:
                data = _trim_text(fmt, data)
            snap.formats[fmt] = data
        snap.ok = True
    finally:
        user32.CloseClipboard()

    if snap.skipped:
        logger.info(
            "clipboard: %d format(s) cannot be restored (GDI/owner-draw): %s",
            len(snap.skipped), ", ".join(str(f) for f in snap.skipped),
        )
    return snap


def _set_formats(formats: dict[int, bytes]) -> bool:
    if not _open_clipboard():
        logger.warning("clipboard: could not open the clipboard for writing")
        return False
    try:
        user32.EmptyClipboard()
        for fmt, data in formats.items():
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not handle:
                logger.warning("clipboard: GlobalAlloc failed for format %d", fmt)
                continue
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                kernel32.GlobalFree(handle)
                logger.warning("clipboard: GlobalLock failed for format %d", fmt)
                continue
            ctypes.memmove(ptr, data, len(data))
            kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(fmt, handle):
                kernel32.GlobalFree(handle)
                logger.warning("clipboard: SetClipboardData failed for format %d", fmt)
        return True
    finally:
        user32.CloseClipboard()


def restore(snap: Snapshot) -> bool:
    """Put a snapshot back.  An empty snapshot clears the clipboard."""
    if not snap.ok:
        logger.warning("clipboard: no usable snapshot — leaving the clipboard alone")
        return False
    if not snap.formats:
        # The clipboard was empty (or only held unrestorable data): keep it
        # consistent with what it was instead of leaving our text behind.
        ok = _set_formats({})
        logger.info("clipboard: restored empty clipboard (%s)", ok)
        return ok
    ok = _set_formats(snap.formats)
    logger.info("clipboard: restored %d format(s) (%s)", len(snap.formats), ok)
    return ok


def set_text(text: str) -> bool:
    """Replace the clipboard with *text* (CF_UNICODETEXT + CF_TEXT)."""
    encoded = text.encode("utf-16-le") + b"\x00\x00"
    formats = {CF_UNICODETEXT: encoded}
    try:  # ANSI copy for legacy apps
        formats[CF_TEXT] = text.encode("mbcs", "replace") + b"\x00"
    except Exception:  # noqa: BLE001 - mbcs can fail for exotic characters
        pass
    return _set_formats(formats)


def get_text() -> str:
    """Return the clipboard text (for tests / diagnostics)."""
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return ""
    if not _open_clipboard():
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
