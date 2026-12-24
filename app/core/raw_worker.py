"""Isolated Raw Input (Keyboard + Consumer HID) subprocess worker.

Running RegisterRawInputDevices in its own lightweight process avoids any conflict
with GLFW's in-process Raw Input registration and keeps WH_KEYBOARD_LL in the main
process 100% instantaneous from the very first millisecond.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import sys
import threading
from ctypes import POINTER, byref, sizeof

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
RIM_TYPEKEYBOARD = 1
RIM_TYPEHID = 2
RIDI_DEVICENAME = 0x20000007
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


class RAWHID(ctypes.Structure):
    _fields_ = [("dwSizeHid", wt.DWORD), ("dwCount", wt.DWORD)]


class RAWINPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("keyboard", RAWKEYBOARD), ("hid", RAWHID)]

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
user32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT)]
user32.GetRawInputDeviceInfoW.restype = wt.UINT
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    device_names: dict[int, str] = {}
    hwnd_box: list[int] = [0]

    def dev_name(hdevice: int) -> str:
        if hdevice in device_names:
            return device_names[hdevice]
        size = wt.UINT(0)
        user32.GetRawInputDeviceInfoW(hdevice, RIDI_DEVICENAME, None, byref(size))
        name = "?"
        if size.value:
            buf = ctypes.create_unicode_buffer(size.value + 1)
            got = user32.GetRawInputDeviceInfoW(hdevice, RIDI_DEVICENAME, buf, byref(size))
            if got not in (0, 0xFFFFFFFF):
                name = buf.value
        device_names[hdevice] = name
        return name

    def wndproc_impl(hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            size = wt.UINT(0)
            user32.GetRawInputData(lparam, RID_INPUT, None, byref(size), sizeof(RAWINPUTHEADER))
            if size.value:
                buf = ctypes.create_string_buffer(size.value)
                if user32.GetRawInputData(
                    lparam, RID_INPUT, buf, byref(size), sizeof(RAWINPUTHEADER)
                ) == size.value:
                    raw = ctypes.cast(buf, POINTER(RAWINPUT)).contents
                    hdevice = int(raw.header.hDevice or 0)
                    if raw.header.dwType == RIM_TYPEKEYBOARD:
                        kb = raw.keyboard
                        _emit({
                            "t": "k",
                            "vk": int(kb.VKey),
                            "scan": int(kb.MakeCode),
                            "down": not bool(kb.Flags & 0x01),
                            "h": hdevice,
                            "dev": dev_name(hdevice) if hdevice else "",
                            "ex": int(kb.ExtraInformation),
                        })
                    elif raw.header.dwType == RIM_TYPEHID:
                        hid = RAWHID.from_buffer(buf, sizeof(RAWINPUTHEADER))
                        off = sizeof(RAWINPUTHEADER) + sizeof(RAWHID)
                        avail = max(0, size.value - off)
                        dlen = min(hid.dwSizeHid * hid.dwCount, avail)
                        data = bytes(buf[off : off + dlen])
                        _emit({
                            "t": "c",
                            "dev": dev_name(hdevice) if hdevice else "",
                            "hex": data.hex(),
                        })
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # Watch stdin EOF so worker exits immediately if parent dies
    def _stdin_watch() -> None:
        try:
            sys.stdin.read()
        except Exception:
            pass
        if hwnd_box[0]:
            user32.PostMessageW(hwnd_box[0], WM_QUIT, 0, 0)

    threading.Thread(target=_stdin_watch, daemon=True).start()

    wndproc = WNDPROC(wndproc_impl)
    hinst = kernel32.GetModuleHandleW(None)
    cls = "KbStudioRawWorker"
    wc = WNDCLASSW()
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinst
    wc.lpszClassName = cls
    if not user32.RegisterClassW(byref(wc)):
        _emit({"t": "ready", "raw_ok": False, "consumer_ok": False})
        return 1

    hwnd = user32.CreateWindowExW(0, cls, "raw", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
    hwnd_box[0] = int(hwnd or 0)
    if not hwnd:
        _emit({"t": "ready", "raw_ok": False, "consumer_ok": False})
        return 1

    rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, hwnd)
    raw_ok = bool(user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE)))
    consumer = RAWINPUTDEVICE(0x0C, 0x01, RIDEV_INPUTSINK, hwnd)
    consumer_ok = bool(user32.RegisterRawInputDevices(byref(consumer), 1, sizeof(RAWINPUTDEVICE)))
    _emit({"t": "ready", "raw_ok": raw_ok, "consumer_ok": consumer_ok})

    if not raw_ok:
        return 1

    msg = wt.MSG()
    while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(byref(msg))
        user32.DispatchMessageW(byref(msg))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
