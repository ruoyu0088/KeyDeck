"""Async Win32 file icon extractor & OpenGL texture cache for KeyDeck Launcher."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import queue
import threading
from ctypes import byref, sizeof

from imgui_kit import GLTexture

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_g32 = ctypes.WinDLL("gdi32", use_last_error=True)
_sh32 = ctypes.WinDLL("shell32", use_last_error=True)
_ole32 = ctypes.WinDLL("ole32", use_last_error=True)

_SHGFI_ICON = 0x000000100
_SHGFI_LARGEICON = 0x000000000
_DIB_RGB_COLORS = 0
_BI_RGB = 0


class _SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ("hIcon", wt.HICON),
        ("iIcon", ctypes.c_int),
        ("dwAttributes", wt.DWORD),
        ("szDisplayName", wt.WCHAR * 260),
        ("szTypeName", wt.WCHAR * 80),
    ]


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wt.BOOL),
        ("xHotspot", wt.DWORD),
        ("yHotspot", wt.DWORD),
        ("hbmMask", wt.HBITMAP),
        ("hbmColor", wt.HBITMAP),
    ]


class _BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", ctypes.c_long),
        ("bmWidth", ctypes.c_long),
        ("bmHeight", ctypes.c_long),
        ("bmWidthBytes", ctypes.c_long),
        ("bmPlanes", wt.WORD),
        ("bmBitsPixel", wt.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


_sh32.SHGetFileInfoW.argtypes = [
    wt.LPCWSTR,
    wt.DWORD,
    ctypes.POINTER(_SHFILEINFOW),
    wt.UINT,
    wt.UINT,
]
_sh32.SHGetFileInfoW.restype = ctypes.c_size_t
_u32.GetIconInfo.argtypes = [wt.HICON, ctypes.POINTER(_ICONINFO)]
_u32.DestroyIcon.argtypes = [wt.HICON]
_u32.GetDC.argtypes = [wt.HWND]
_u32.GetDC.restype = wt.HDC
_u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
_g32.GetObjectW.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p]
_g32.GetDIBits.argtypes = [
    wt.HDC,
    wt.HBITMAP,
    wt.UINT,
    wt.UINT,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.UINT,
]
_g32.DeleteObject.argtypes = [wt.HGDIOBJ]


def extract_file_icon_rgba(path: str) -> tuple[bytes, int, int] | None:
    """Extract the 32-bit RGBA icon for an .exe / .lnk / file via SHGetFileInfoW."""
    if not path or not os.path.exists(path):
        return None
    shfi = _SHFILEINFOW()
    res = _sh32.SHGetFileInfoW(path, 0, byref(shfi), sizeof(shfi), _SHGFI_ICON | _SHGFI_LARGEICON)
    if not res or not shfi.hIcon:
        return None

    hicon = shfi.hIcon
    ii = _ICONINFO()
    hdc = 0
    try:
        if not _u32.GetIconInfo(hicon, byref(ii)):
            return None
        if not ii.hbmColor:
            return None

        bm = _BITMAP()
        if not _g32.GetObjectW(ii.hbmColor, sizeof(bm), byref(bm)):
            return None
        w, h = int(bm.bmWidth), int(bm.bmHeight)
        if w <= 0 or h <= 0 or w > 256 or h > 256:
            return None

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = _BI_RGB

        hdc = _u32.GetDC(0)
        color_buf = (ctypes.c_ubyte * (w * h * 4))()
        if not _g32.GetDIBits(hdc, ii.hbmColor, 0, h, color_buf, byref(bmi), _DIB_RGB_COLORS):
            return None

        raw = bytearray(color_buf)
        # Convert BGRA -> RGBA
        raw[0::4], raw[2::4] = raw[2::4], raw[0::4]

        # Legacy icons without embedded alpha channel: derive alpha from hbmMask
        if ii.hbmMask and not any(raw[3::4]):
            mask_buf = (ctypes.c_ubyte * (w * h * 4))()
            if _g32.GetDIBits(hdc, ii.hbmMask, 0, h, mask_buf, byref(bmi), _DIB_RGB_COLORS):
                for i in range(0, len(raw), 4):
                    raw[i + 3] = 0 if mask_buf[i] >= 128 else 255
            else:
                raw[3::4] = b"\xff" * (w * h)

        return bytes(raw), w, h
    except Exception:
        return None
    finally:
        if hdc:
            _u32.ReleaseDC(0, hdc)
        if ii.hbmColor:
            _g32.DeleteObject(ii.hbmColor)
        if ii.hbmMask:
            _g32.DeleteObject(ii.hbmMask)
        _u32.DestroyIcon(hicon)


class AppIconCache:
    """Background Win32 icon extractor with main-thread OpenGL texture uploads."""

    def __init__(self) -> None:
        self._textures: dict[str, GLTexture | None] = {}
        self._pending: set[str] = set()
        self._req_q: queue.Queue[tuple[str, str] | None] = queue.Queue()
        self._ready_q: queue.Queue[tuple[str, tuple[bytes, int, int] | None]] = queue.Queue()
        self._worker_started = False
        self._stopped = False

    def _ensure_worker(self) -> None:
        if self._worker_started or self._stopped:
            return
        self._worker_started = True
        threading.Thread(target=self._worker_loop, daemon=True, name="AppIconExtractor").start()

    def _worker_loop(self) -> None:
        try:
            _ole32.CoInitialize(None)
        except Exception:
            pass
        try:
            while not self._stopped:
                item = self._req_q.get()
                if item is None:
                    break
                key, path = item
                rgba = extract_file_icon_rgba(path)
                self._ready_q.put((key, rgba))
        finally:
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass

    def poll_uploads(self, max_per_frame: int = 6) -> None:
        """Upload up to ``max_per_frame`` decoded RGBA icons to OpenGL on the GUI thread."""
        for _ in range(max_per_frame):
            try:
                key, rgba = self._ready_q.get_nowait()
            except queue.Empty:
                break
            self._pending.discard(key)
            if rgba is None:
                self._textures[key] = None
                continue
            raw, w, h = rgba
            try:
                tex = GLTexture(nearest=False)
                tex.update_from_rgba(raw, w, h)
                self._textures[key] = tex
            except Exception:
                self._textures[key] = None

    def get_texture_id(self, path: str) -> int:
        """Return OpenGL texture id for ``path``, or 0 while loading / unavailable."""
        if not path:
            return 0
        key = path.lower()
        if key in self._textures:
            tex = self._textures[key]
            return tex.tex_id if tex is not None else 0
        if key not in self._pending:
            self._pending.add(key)
            self._ensure_worker()
            self._req_q.put((key, path))
        return 0

    def destroy(self) -> None:
        self._stopped = True
        if self._worker_started:
            self._req_q.put(None)
        for tex in self._textures.values():
            if tex is not None:
                try:
                    tex.destroy()
                except Exception:
                    pass
        self._textures.clear()
        self._pending.clear()
