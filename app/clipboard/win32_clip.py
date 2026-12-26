"""Pure Win32 clipboard listener (WM_CLIPBOARDUPDATE) and multi-format reader/writer."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import struct
import threading
import time
import zlib
from ctypes import byref, sizeof
from pathlib import Path
from typing import Callable

from ..core.win32_input import foreground_info

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_sh32 = ctypes.WinDLL("shell32", use_last_error=True)

_CF_DIB = 8
_CF_UNICODETEXT = 13
_CF_HDROP = 15
_GMEM_MOVEABLE = 0x0002
_WM_CLOSE = 0x0010
_WM_DESTROY = 0x0002
_WM_CLIPBOARDUPDATE = 0x031D
_HWND_MESSAGE = wt.HWND(-3)

_u32.OpenClipboard.argtypes = [wt.HWND]
_u32.OpenClipboard.restype = wt.BOOL
_u32.CloseClipboard.restype = wt.BOOL
_u32.EmptyClipboard.restype = wt.BOOL
_u32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
_u32.IsClipboardFormatAvailable.restype = wt.BOOL
_u32.GetClipboardData.argtypes = [wt.UINT]
_u32.GetClipboardData.restype = wt.HANDLE
_u32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
_u32.SetClipboardData.restype = wt.HANDLE
_u32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
_u32.RegisterClipboardFormatW.restype = wt.UINT
_u32.AddClipboardFormatListener.argtypes = [wt.HWND]
_u32.AddClipboardFormatListener.restype = wt.BOOL
_u32.RemoveClipboardFormatListener.argtypes = [wt.HWND]
_u32.RemoveClipboardFormatListener.restype = wt.BOOL
_u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_u32.DefWindowProcW.restype = ctypes.c_ssize_t
_u32.RegisterClassW.argtypes = [ctypes.c_void_p]
_u32.RegisterClassW.restype = wt.ATOM
_u32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
_u32.CreateWindowExW.restype = wt.HWND
_u32.DestroyWindow.argtypes = [wt.HWND]
_u32.DestroyWindow.restype = wt.BOOL
_u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
_u32.GetMessageW.restype = wt.BOOL
_u32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
_u32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
_u32.PostQuitMessage.argtypes = [ctypes.c_int]

_k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
_k32.GlobalAlloc.restype = wt.HGLOBAL
_k32.GlobalLock.argtypes = [wt.HGLOBAL]
_k32.GlobalLock.restype = ctypes.c_void_p
_k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
_k32.GlobalUnlock.restype = wt.BOOL
_k32.GlobalSize.argtypes = [wt.HGLOBAL]
_k32.GlobalSize.restype = ctypes.c_size_t
_k32.GlobalFree.argtypes = [wt.HGLOBAL]
_k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
_k32.GetModuleHandleW.restype = wt.HMODULE

_sh32.DragQueryFileW.argtypes = [wt.HANDLE, wt.UINT, wt.LPWSTR, wt.UINT]
_sh32.DragQueryFileW.restype = wt.UINT

CF_HTML = int(_u32.RegisterClipboardFormatW("HTML Format") or 0)
CF_RTF = int(_u32.RegisterClipboardFormatW("Rich Text Format") or 0)
CF_PNG = int(_u32.RegisterClipboardFormatW("PNG") or 0)

_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class _DROPFILES(ctypes.Structure):
    _fields_ = [
        ("pFiles", wt.DWORD),
        ("pt", wt.POINT),
        ("fNC", wt.BOOL),
        ("fWide", wt.BOOL),
    ]


def encode_rgba_to_png(rgba: bytes, width: int, height: int) -> bytes:
    """Pure-stdlib RGBA8 -> PNG encoder (zero Pillow dependency)."""
    stride = width * 4
    filtered = bytearray((stride + 1) * height)
    for y in range(height):
        dst = y * (stride + 1)
        src = y * stride
        filtered[dst] = 0
        filtered[dst + 1 : dst + 1 + stride] = rgba[src : src + stride]

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(filtered), level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _dib_to_png(dib_bytes: bytes) -> tuple[bytes, int, int] | None:
    """Convert a 24-bit or 32-bit BI_RGB / BI_BITFIELDS CF_DIB buffer into PNG bytes."""
    if len(dib_bytes) < 40:
        return None
    hdr_size, w, h, _planes, bpp, comp = struct.unpack_from("<IiiHHI", dib_bytes, 0)
    top_down = h < 0
    h = abs(h)
    if w <= 0 or h <= 0 or w > 4096 or h > 4096:
        return None
    if bpp not in (24, 32) or comp not in (0, 3):
        return None

    pixel_offset = hdr_size
    if comp == 3 and hdr_size == 40:
        pixel_offset += 12  # 3 DWORD color masks after BITMAPINFOHEADER
    row_bytes = ((w * bpp + 31) // 32) * 4
    if pixel_offset + row_bytes * h > len(dib_bytes):
        return None

    out = bytearray(w * h * 4)
    has_alpha = False
    for y in range(h):
        src_y = y if top_down else (h - 1 - y)
        row_start = pixel_offset + src_y * row_bytes
        dst_row = y * w * 4
        if bpp == 32:
            for x in range(w):
                si = row_start + x * 4
                di = dst_row + x * 4
                b, g, r, a = dib_bytes[si], dib_bytes[si + 1], dib_bytes[si + 2], dib_bytes[si + 3]
                if a:
                    has_alpha = True
                out[di] = r
                out[di + 1] = g
                out[di + 2] = b
                out[di + 3] = a
        else:
            for x in range(w):
                si = row_start + x * 3
                di = dst_row + x * 4
                out[di] = dib_bytes[si + 2]
                out[di + 1] = dib_bytes[si + 1]
                out[di + 2] = dib_bytes[si]
                out[di + 3] = 255
    if bpp == 32 and not has_alpha:
        out[3::4] = b"\xff" * (w * h)
    return encode_rgba_to_png(bytes(out), w, h), w, h


def _open_clipboard_retry(retries: int = 5, delay: float = 0.02) -> bool:
    for _ in range(retries):
        if _u32.OpenClipboard(0):
            return True
        time.sleep(delay)
    return False


def _read_global_bytes(fmt: int) -> bytes:
    h = _u32.GetClipboardData(fmt)
    if not h:
        return b""
    ptr = _k32.GlobalLock(h)
    if not ptr:
        return b""
    try:
        sz = int(_k32.GlobalSize(h) or 0)
        if sz <= 0:
            return b""
        return ctypes.string_at(ptr, sz)
    finally:
        _k32.GlobalUnlock(h)


def _set_global_bytes(fmt: int, data: bytes) -> bool:
    h = _k32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
    if not h:
        return False
    ptr = _k32.GlobalLock(h)
    if not ptr:
        _k32.GlobalFree(h)
        return False
    try:
        ctypes.memmove(ptr, data, len(data))
    finally:
        _k32.GlobalUnlock(h)
    if not _u32.SetClipboardData(fmt, h):
        _k32.GlobalFree(h)
        return False
    return True


def read_clipboard_snapshot() -> dict | None:
    """Read current clipboard contents safely (files, text+HTML/RTF, or image)."""
    if not _open_clipboard_retry():
        return None
    try:
        # 1. File list (CF_HDROP)
        if _u32.IsClipboardFormatAvailable(_CF_HDROP):
            hdrop = _u32.GetClipboardData(_CF_HDROP)
            if hdrop:
                cnt = int(_sh32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0))
                files: list[str] = []
                for i in range(min(cnt, 200)):
                    n = int(_sh32.DragQueryFileW(hdrop, i, None, 0))
                    if n > 0:
                        buf = ctypes.create_unicode_buffer(n + 1)
                        _sh32.DragQueryFileW(hdrop, i, buf, n + 1)
                        if buf.value:
                            files.append(buf.value)
                if files:
                    return {"kind": "files", "files": files}

        # 2. Text (+ optional HTML / RTF rich formats)
        if _u32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            h = _u32.GetClipboardData(_CF_UNICODETEXT)
            if h:
                ptr = _k32.GlobalLock(h)
                if ptr:
                    try:
                        text = ctypes.wstring_at(ptr)
                    finally:
                        _k32.GlobalUnlock(h)
                    if text:
                        html_b = b""
                        rtf_b = b""
                        if CF_HTML and _u32.IsClipboardFormatAvailable(CF_HTML):
                            raw = _read_global_bytes(CF_HTML)
                            nul = raw.find(b"\x00")
                            html_b = raw[:nul] if nul != -1 else raw
                        if CF_RTF and _u32.IsClipboardFormatAvailable(CF_RTF):
                            raw = _read_global_bytes(CF_RTF)
                            nul = raw.find(b"\x00")
                            rtf_b = raw[:nul] if nul != -1 else raw
                        return {"kind": "text", "text": text, "html": html_b, "rtf": rtf_b}

        # 3. Image (CF_DIB)
        if _u32.IsClipboardFormatAvailable(_CF_DIB):
            dib = _read_global_bytes(_CF_DIB)
            if dib:
                conv = _dib_to_png(dib)
                if conv is not None:
                    png_bytes, w, h = conv
                    return {"kind": "image", "png": png_bytes, "w": w, "h": h}
        return None
    finally:
        _u32.CloseClipboard()


def write_clipboard_text(
    text: str,
    *,
    html_bytes: bytes = b"",
    rtf_bytes: bytes = b"",
    plain_only: bool = False,
) -> bool:
    if not _open_clipboard_retry():
        return False
    try:
        _u32.EmptyClipboard()
        u16 = (text + "\x00").encode("utf-16-le")
        ok = _set_global_bytes(_CF_UNICODETEXT, u16)
        if not plain_only:
            if CF_HTML and html_bytes:
                _set_global_bytes(CF_HTML, html_bytes + b"\x00")
            if CF_RTF and rtf_bytes:
                _set_global_bytes(CF_RTF, rtf_bytes + b"\x00")
        return ok
    finally:
        _u32.CloseClipboard()


def write_clipboard_files(paths: list[str]) -> bool:
    clean = [p.strip() for p in paths if p.strip()]
    if not clean:
        return False
    hdr = _DROPFILES()
    hdr.pFiles = sizeof(_DROPFILES)
    hdr.fWide = 1
    body = ("\x00".join(clean) + "\x00\x00").encode("utf-16-le")
    blob = bytes(hdr) + body
    if not _open_clipboard_retry():
        return False
    try:
        _u32.EmptyClipboard()
        return _set_global_bytes(_CF_HDROP, blob)
    finally:
        _u32.CloseClipboard()


def write_clipboard_image_file(png_path: str) -> bool:
    p = Path(png_path)
    if not png_path or not p.is_file():
        return False
    try:
        from imgui_kit.win32 import decode_image_rgba
    except Exception:
        return False
    arr = decode_image_rgba(png_path)
    if arr is None or getattr(arr, "ndim", 0) != 3 or arr.shape[2] != 4:
        return False
    h, w = int(arr.shape[0]), int(arr.shape[1])
    if w <= 0 or h <= 0:
        return False

    # Build standard Windows bottom-up 32-bit BGRA CF_DIB (widest app compatibility)
    bgra_bottom_up = arr[::-1, :, [2, 1, 0, 3]].tobytes()
    hdr = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 32, 0, len(bgra_bottom_up), 0, 0, 0, 0)
    dib = hdr + bgra_bottom_up
    try:
        png_raw = p.read_bytes()
    except OSError:
        png_raw = b""

    if not _open_clipboard_retry():
        return False
    try:
        _u32.EmptyClipboard()
        ok = _set_global_bytes(_CF_DIB, dib)
        if CF_PNG and png_raw:
            _set_global_bytes(CF_PNG, png_raw)
        return ok
    finally:
        _u32.CloseClipboard()


class ClipboardMonitorThread(threading.Thread):
    """Background message-only window listening for WM_CLIPBOARDUPDATE."""

    def __init__(
        self,
        *,
        on_captured: Callable[[dict, str], None],
        is_excluded: Callable[[str], bool],
    ) -> None:
        super().__init__(daemon=True, name="KeyDeckClipboardMonitor")
        self.on_captured = on_captured
        self.is_excluded = is_excluded
        self._hwnd: int = 0
        self._stop_ev = threading.Event()
        self._suppress_until: float = 0.0
        self._wndproc_ref = None

    def suppress_briefly(self, seconds: float = 0.55) -> None:
        self._suppress_until = max(self._suppress_until, time.perf_counter() + seconds)

    def stop(self) -> None:
        self._stop_ev.set()
        if self._hwnd:
            try:
                _u32.PostMessageW(self._hwnd, _WM_CLOSE, 0, 0)
            except Exception:
                pass

    def run(self) -> None:
        cls_name = f"KeyDeckClipMon_{threading.get_ident()}"
        hinst = _k32.GetModuleHandleW(None)

        def _wndproc(hwnd, msg, wp, lp):
            if msg == _WM_CLIPBOARDUPDATE:
                if time.perf_counter() >= self._suppress_until:
                    fg = foreground_info()
                    proc = fg.process or ""
                    if not self.is_excluded(proc):
                        snap = read_clipboard_snapshot()
                        if snap is not None:
                            try:
                                self.on_captured(snap, proc)
                            except Exception:
                                pass
                return 0
            if msg == _WM_CLOSE:
                _u32.DestroyWindow(hwnd)
                return 0
            if msg == _WM_DESTROY:
                _u32.PostQuitMessage(0)
                return 0
            return _u32.DefWindowProcW(hwnd, msg, wp, lp)

        self._wndproc_ref = _WNDPROC(_wndproc)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        _u32.RegisterClassW(byref(wc))

        hwnd = _u32.CreateWindowExW(
            0, cls_name, "", 0, 0, 0, 0, 0, _HWND_MESSAGE, None, hinst, None
        )
        if not hwnd:
            return
        self._hwnd = int(hwnd)
        ok_add = bool(_u32.AddClipboardFormatListener(hwnd))
        if not ok_add:
            _u32.DestroyWindow(hwnd)
            self._hwnd = 0
            return
        try:
            msg = wt.MSG()
            while not self._stop_ev.is_set():
                r = _u32.GetMessageW(byref(msg), None, 0, 0)
                if r <= 0:
                    break
                _u32.TranslateMessage(byref(msg))
                _u32.DispatchMessageW(byref(msg))
        finally:
            try:
                _u32.RemoveClipboardFormatListener(hwnd)
            except Exception:
                pass
            self._hwnd = 0
