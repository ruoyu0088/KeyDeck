"""Probe: is RIDEV_NOLEGACY global or scoped to the registering process?

Parent registers keyboard raw input with RIDEV_INPUTSINK | RIDEV_NOLEGACY,
launches key_sink.py as a separate process, gives its window the foreground,
then injects F14 with SendInput.

If the child logs F14, NOLEGACY only suppresses legacy input inside the
registering process (and is useless for blocking other apps).
If the child logs nothing, NOLEGACY is global.

Run: python tools\\probe_crossproc.py
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import threading
import time
from ctypes import POINTER, byref, sizeof
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
RIDEV_INPUTSINK = 0x00000100
RIDEV_NOLEGACY = 0x00000030
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
VK_F14 = 0x7D
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
MAGIC = 0x4B424D50
ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wt.USHORT),
        ("usUsage", wt.USHORT),
        ("dwFlags", wt.DWORD),
        ("hwndTarget", wt.HWND),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wt.DWORD),
        ("dwSize", wt.DWORD),
        ("hDevice", wt.HANDLE),
        ("wParam", wt.WPARAM),
    ]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [
        ("MakeCode", wt.USHORT),
        ("Flags", wt.USHORT),
        ("Reserved", wt.USHORT),
        ("VKey", wt.USHORT),
        ("Message", wt.UINT),
        ("ExtraInformation", wt.ULONG),
    ]


class RAWINPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("keyboard", RAWKEYBOARD)]

    _anonymous_ = ("u",)
    _fields_ = [("header", RAWINPUTHEADER), ("u", _U)]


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


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _U)]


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
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.RegisterRawInputDevices.argtypes = [POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT]
user32.RegisterRawInputDevices.restype = wt.BOOL
user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT), wt.UINT]
user32.GetRawInputData.restype = wt.UINT
user32.SendInput.argtypes = [wt.UINT, POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.GetForegroundWindow.restype = wt.HWND
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE

LOG = Path(__file__).with_name("keysink.log")
T0 = time.perf_counter_ns()


def log(msg: str) -> None:
    print(f"{(time.perf_counter_ns() - T0) / 1e6:9.3f} ms  PARENT  {msg}", flush=True)


class NolegacyWindow(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.hwnd = None
        self.ready = threading.Event()
        self._proc = WNDPROC(self._wndproc)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            size = wt.UINT(0)
            user32.GetRawInputData(lparam, RID_INPUT, None, byref(size), sizeof(RAWINPUTHEADER))
            if size.value:
                buf = ctypes.create_string_buffer(size.value)
                user32.GetRawInputData(lparam, RID_INPUT, buf, byref(size), sizeof(RAWINPUTHEADER))
                raw = ctypes.cast(buf, POINTER(RAWINPUT)).contents
                if raw.header.dwType == 1:
                    kb = raw.keyboard
                    log(
                        f"RAW {'DOWN' if not (kb.Flags & 1) else 'UP'} "
                        f"vk=0x{kb.VKey:02X} hDevice=0x{(raw.header.hDevice or 0):X}"
                    )
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "DSHNoLegacyProbe"
        user32.RegisterClassW(byref(wc))
        self.hwnd = user32.CreateWindowExW(
            0, "DSHNoLegacyProbe", "probe", 0, 0, 0, 0, 0,
            HWND_MESSAGE, None, hinst, None,
        )
        rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK | RIDEV_NOLEGACY, self.hwnd)
        ok = user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE))
        log(f"register NOLEGACY -> {bool(ok)} err={ctypes.get_last_error()}")
        self.ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))


def send_vk(vk: int, down: bool) -> None:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(0, 0, 0 if down else KEYEVENTF_KEYUP, 0, MAGIC)
    inp.ki.wVk = vk
    n = user32.SendInput(1, byref(inp), sizeof(INPUT))
    log(f"SEND {'DOWN' if down else 'UP'} vk=0x{vk:02X} sent={n}")


def main() -> None:
    if LOG.exists():
        LOG.unlink()
    nolegacy = NolegacyWindow()
    nolegacy.start()
    nolegacy.ready.wait(3)
    if not nolegacy.hwnd:
        log("no hidden window; abort")
        return

    child = subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("key_sink.py")), str(LOG)],
        stdout=subprocess.PIPE,
        text=True,
    )
    hwnd = None
    for _ in range(100):
        time.sleep(0.05)
        hwnd = user32.FindWindowW("DSHKeySink", None)
        if hwnd:
            break
    if not hwnd:
        log("key sink window not found")
        child.terminate()
        return
    log(f"child hwnd=0x{hwnd:X}")
    user32.SetForegroundWindow(hwnd)
    log(f"foreground=0x{user32.GetForegroundWindow():X}")
    time.sleep(0.8)

    send_vk(VK_F14, True)
    time.sleep(0.2)
    send_vk(VK_F14, False)
    time.sleep(0.8)

    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    try:
        child.wait(timeout=3)
    except subprocess.TimeoutExpired:
        child.terminate()
    user32.PostMessageW(nolegacy.hwnd, WM_QUIT, 0, 0)

    log("--- keysink.log ---")
    if LOG.exists():
        print(LOG.read_text(encoding="utf-8"), flush=True)
    else:
        log("no log")
    log("done")


if __name__ == "__main__":
    main()
