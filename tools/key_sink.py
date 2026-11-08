"""Tiny separate-process key sink used by probe_crossproc.py.

Creates a visible window, takes the foreground, and appends every WM_KEYDOWN /
WM_SYSKEYDOWN / WM_CHAR to the log file given as argv[1].
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import time
from ctypes import POINTER, byref

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


user32.RegisterClassW.argtypes = [POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.GetMessageW.argtypes = [POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.SetFocus.argtypes = [wt.HWND]
user32.SetFocus.restype = wt.HWND
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE

LOG_PATH = sys.argv[1] if len(sys.argv) > 1 else "keysink.log"
T0 = time.perf_counter()
_proc = None


def log(line: str) -> None:
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(f"{(time.perf_counter() - T0) * 1000:9.3f} ms  {line}\n")
    print(line, flush=True)


def wndproc(hwnd, msg, wparam, lparam):
    if msg == WM_KEYDOWN:
        log(f"WM_KEYDOWN vk=0x{wparam:02X} scan=0x{(lparam >> 16) & 0xFF:02X}")
    elif msg == WM_KEYUP:
        log(f"WM_KEYUP   vk=0x{wparam:02X} scan=0x{(lparam >> 16) & 0xFF:02X}")
    elif msg == WM_SYSKEYDOWN:
        log(f"WM_SYSKEYDOWN vk=0x{wparam:02X} scan=0x{(lparam >> 16) & 0xFF:02X}")
    elif msg == WM_SYSKEYUP:
        log(f"WM_SYSKEYUP   vk=0x{wparam:02X} scan=0x{(lparam >> 16) & 0xFF:02X}")
    elif msg == WM_CHAR:
        log(f"WM_CHAR char=0x{wparam:04X}")
    elif msg == WM_CLOSE:
        user32.DestroyWindow(hwnd)
    elif msg == WM_DESTROY:
        user32.PostQuitMessage(0)
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def main() -> None:
    global _proc
    open(LOG_PATH, "w", encoding="utf-8").close()
    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSW()
    _proc = WNDPROC(wndproc)
    wc.lpfnWndProc = _proc
    wc.hInstance = hinst
    wc.lpszClassName = "DSHKeySink"
    if not user32.RegisterClassW(byref(wc)):
        raise OSError(f"RegisterClassW: {ctypes.get_last_error()}")
    hwnd = user32.CreateWindowExW(
        0, "DSHKeySink", "DSH KeySink", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
        100, 100, 480, 200, None, None, hinst, None,
    )
    if not hwnd:
        raise OSError(f"CreateWindowExW: {ctypes.get_last_error()}")
    user32.ShowWindow(hwnd, 5)
    user32.SetForegroundWindow(hwnd)
    user32.SetFocus(hwnd)
    user32.SetTimer(hwnd, 1, 20000, None)
    log(f"READY hwnd=0x{hwnd:X} pid={__import__('os').getpid()}")
    msg = wt.MSG()
    while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(byref(msg))
        user32.DispatchMessageW(byref(msg))


if __name__ == "__main__":
    main()
