"""Probe: read keyboard HID reports directly while a low-level hook blocks all
physical keys.

If this works, the design becomes:
  * WH_KEYBOARD_LL swallows every physical key (injected keys pass);
  * we read each keyboard's HID input reports ourselves, so we know exactly
    which device sent which usage;
  * SendInput re-creates the key: original for K1, mapped for K2.

This probe only *observes*: it blocks all physical keys for ~15 s, reads HID
reports, and prints them.  Press 1 on K1, then 1 on K2, then a few other keys.

Run: python tools\\probe_hid_read.py
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
from ctypes import POINTER, byref, sizeof

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
hid = ctypes.WinDLL("hid", use_last_error=True)

WH_KEYBOARD_LL = 13
HC_ACTION = 0
LLKHF_INJECTED = 0x10
WM_QUIT = 0x0012
GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
RIM_TYPEKEYBOARD = 1
RIDI_DEVICENAME = 0x20000007
VK_F14 = 0x7D
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
MAGIC = 0x4B424D50
ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [("hDevice", wt.HANDLE), ("dwType", wt.DWORD)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("NumberLinkCollectionNodes", wt.USHORT),
        ("NumberInputButtonCaps", wt.USHORT),
        ("NumberInputValueCaps", wt.USHORT),
        ("NumberInputDataIndices", wt.USHORT),
        ("NumberOutputButtonCaps", wt.USHORT),
        ("NumberOutputValueCaps", wt.USHORT),
        ("NumberOutputDataIndices", wt.USHORT),
        ("NumberFeatureButtonCaps", wt.USHORT),
        ("NumberFeatureValueCaps", wt.USHORT),
        ("NumberFeatureDataIndices", wt.USHORT),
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


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.GetMessageW.argtypes = [POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [POINTER(wt.MSG)]
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
user32.SendInput.argtypes = [wt.UINT, POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.GetRawInputDeviceList.argtypes = [POINTER(RAWINPUTDEVICELIST), POINTER(wt.UINT), wt.UINT]
user32.GetRawInputDeviceList.restype = wt.UINT
user32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT)]
user32.GetRawInputDeviceInfoW.restype = wt.UINT
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE,
]
kernel32.CreateFileW.restype = wt.HANDLE
kernel32.ReadFile.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, POINTER(wt.DWORD), ctypes.c_void_p]
kernel32.ReadFile.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, POINTER(ctypes.c_void_p)]
hid.HidD_GetPreparsedData.restype = wt.BOOL
hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid.HidD_FreePreparsedData.restype = wt.BOOL
hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, POINTER(HIDP_CAPS)]
hid.HidP_GetCaps.restype = ctypes.c_int

T0 = time.perf_counter_ns()


def log(source: str, msg: str) -> None:
    ms = (time.perf_counter_ns() - T0) / 1e6
    print(f"{ms:9.3f} ms  {source:<5} {msg}", flush=True)


def keyboard_paths() -> list[str]:
    count = wt.UINT(0)
    user32.GetRawInputDeviceList(None, byref(count), sizeof(RAWINPUTDEVICELIST))
    if not count.value:
        return []
    arr = (RAWINPUTDEVICELIST * count.value)()
    got = user32.GetRawInputDeviceList(arr, byref(count), sizeof(RAWINPUTDEVICELIST))
    out = []
    for i in range(got):
        if arr[i].dwType != RIM_TYPEKEYBOARD:
            continue
        size = wt.UINT(0)
        user32.GetRawInputDeviceInfoW(arr[i].hDevice, RIDI_DEVICENAME, None, byref(size))
        if not size.value:
            continue
        buf = ctypes.create_unicode_buffer(size.value + 1)
        user32.GetRawInputDeviceInfoW(arr[i].hDevice, RIDI_DEVICENAME, buf, byref(size))
        out.append(buf.value)
    return out


def open_hid(path: str):
    h = kernel32.CreateFileW(
        path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
        None, OPEN_EXISTING, 0, None,
    )
    if h == INVALID_HANDLE_VALUE or not h:
        return None, ctypes.get_last_error()
    return h, 0


def report_len(h) -> int:
    prep = ctypes.c_void_p()
    if not hid.HidD_GetPreparsedData(h, byref(prep)):
        return 0
    try:
        caps = HIDP_CAPS()
        if hid.HidP_GetCaps(prep, byref(caps)) < 0:
            return 0
        return caps.InputReportByteLength
    finally:
        hid.HidD_FreePreparsedData(prep)


def reader(path: str, h, length: int) -> None:
    buf = ctypes.create_string_buffer(length)
    n = wt.DWORD(0)
    while True:
        if not kernel32.ReadFile(h, buf, length, byref(n), None):
            log("HID", f"ReadFile failed err={ctypes.get_last_error()} {short(path)}")
            return
        data = bytes(buf.raw[: n.value])
        log("HID", f"{short(path)} len={n.value} {data.hex(' ')}")
        EVENTS.put((path, data))


EVENTS: "list[tuple[str, bytes]]" = []
_events_lock = threading.Lock()


def short(path: str) -> str:
    # Show just the stable part of the interface path.
    p = path.replace("\\\\?\\", "")
    if "VID_4842" in p.upper():
        return "K2(4842)"
    if "000205AC" in p.upper():
        return "K1(05AC)"
    return p[:60]


def send_vk(vk: int, down: bool) -> None:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(vk, 0, 0 if down else KEYEVENTF_KEYUP, 0, MAGIC)
    n = user32.SendInput(1, byref(inp), sizeof(INPUT))
    log("SEND", f"{'DOWN' if down else 'UP'} vk=0x{vk:02X} sent={n}")


class Hook(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.ready = threading.Event()
        self.thread_id = 0
        self.hook = None
        self._proc = HOOKPROC(self._hook)

    def _hook(self, ncode, wparam, lparam):
        if ncode == HC_ACTION:
            kb = ctypes.cast(lparam, POINTER(KBDLLHOOKSTRUCT)).contents
            injected = bool(kb.flags & LLKHF_INJECTED)
            log(
                "HOOK",
                f"{'DOWN' if wparam in (0x100, 0x104) else 'UP'} vk=0x{kb.vkCode:02X} "
                f"scan=0x{kb.scanCode:02X} inj={injected}",
            )
            if not injected:
                return 1
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    def run(self) -> None:
        self.thread_id = kernel32.GetCurrentThreadId()
        self.hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        log("HOOK", f"install -> {bool(self.hook)} err={ctypes.get_last_error()}")
        self.ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def stop(self) -> None:
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)


def main() -> None:
    hook = Hook()
    hook.start()
    hook.ready.wait(3)
    time.sleep(0.2)

    handles = []
    for path in keyboard_paths():
        h, err = open_hid(path)
        if not h:
            log("HID", f"open failed err={err} {short(path)}")
            continue
        length = report_len(h)
        log("HID", f"open ok len={length} {short(path)}")
        if length:
            t = threading.Thread(target=reader, args=(path, h, length), daemon=True)
            t.start()
            handles.append(h)

    log("MAIN", "all physical keys are now blocked; press 1 on K1 and K2")
    time.sleep(2)
    log("MAIN", "sending synthetic F14 (hook must pass it; HID should not see it)")
    send_vk(VK_F14, True)
    time.sleep(0.1)
    send_vk(VK_F14, False)

    time.sleep(12)
    log("MAIN", "done; restoring keyboard")
    hook.stop()
    for h in handles:
        kernel32.CloseHandle(h)
    time.sleep(0.3)


if __name__ == "__main__":
    main()
