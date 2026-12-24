"""Throw-away diagnostic probe.

Answers two questions before building the real remapper:

1. Does a WM_INPUT raw-input event still arrive when the key is swallowed by
   a WH_KEYBOARD_LL hook?
2. Which layer sees the key first: the low-level hook or raw input?

It synthesises F13 (blocked by the hook for the duration of the probe) and
F14 (never blocked), and logs both layers to stdout.

Run:
    C:\\pixi_env\\.pixi\\envs\\default\\python.exe tools\\probe_pipeline.py

The probe never touches any key other than F13/F14 and exits by itself after
a few seconds.  Do not use this as a production component.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import sys
import threading
import time
from ctypes import POINTER, byref, sizeof, wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------------------------------------------------------------------
# Win32 constants / types
# ---------------------------------------------------------------------------
WM_INPUT = 0x00FF
WM_QUIT = 0x0012
WH_KEYBOARD_LL = 13
HC_ACTION = 0
LLKHF_INJECTED = 0x10
RIDEV_INPUTSINK = 0x00000100
RIDEV_NOLEGACY = 0x00000030
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
RIM_TYPEKEYBOARD = 1
VK_F13 = 0x7C
VK_F14 = 0x7D
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
INPUT_KEYBOARD = 1
MAGIC = 0x4B424D50  # "KBMP"
ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)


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


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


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
        _fields_ = [
            ("ki", KEYBDINPUT),
            ("mi", MOUSEINPUT),
            ("hi", HARDWAREINPUT),
        ]

    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _U)]


# ---------------------------------------------------------------------------
# Prototypes
# ---------------------------------------------------------------------------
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
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
user32.RegisterRawInputDevices.argtypes = [
    POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT,
]
user32.RegisterRawInputDevices.restype = wt.BOOL
user32.GetRawInputData.argtypes = [
    wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT), wt.UINT,
]
user32.GetRawInputData.restype = wt.UINT
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.SendInput.argtypes = [wt.UINT, POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD


# ---------------------------------------------------------------------------
# Shared log
# ---------------------------------------------------------------------------
T0 = time.perf_counter_ns()
_log_lock = threading.Lock()


def log(source: str, msg: str) -> None:
    ms = (time.perf_counter_ns() - T0) / 1_000_000
    line = f"{ms:9.3f} ms  {source:<8} {msg}"
    with _log_lock:
        print(line, flush=True)


# ---------------------------------------------------------------------------
# Raw input listener
# ---------------------------------------------------------------------------
class RawListener(threading.Thread):
    def __init__(self, flags: int = RIDEV_INPUTSINK) -> None:
        super().__init__(name="probe-raw", daemon=True)
        self.flags = flags
        self.hwnd = None
        self.ready = threading.Event()
        self._wndproc = WNDPROC(self._wndproc_impl)
        self._class_atom = None

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            self._on_input(lparam)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _on_input(self, lparam) -> None:
        size = wt.UINT(0)
        user32.GetRawInputData(lparam, RID_INPUT, None, byref(size), sizeof(RAWINPUTHEADER))
        if size.value == 0:
            return
        buf = ctypes.create_string_buffer(size.value)
        got = user32.GetRawInputData(
            lparam, RID_INPUT, buf, byref(size), sizeof(RAWINPUTHEADER)
        )
        if got != size.value:
            return
        raw = ctypes.cast(buf, POINTER(RAWINPUT)).contents
        if raw.header.dwType != RIM_TYPEKEYBOARD:
            return
        kb = raw.keyboard
        down = not bool(kb.Flags & 0x01)
        log(
            "RAW",
            f"{'DOWN' if down else 'UP  '} vk=0x{kb.VKey:02X} scan=0x{kb.MakeCode:02X} "
            f"flags=0x{kb.Flags:X} hDevice=0x{raw.header.hDevice or 0:X}",
        )

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"KbRemapProbeRaw_{id(self)}"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls
        self._class_atom = user32.RegisterClassW(byref(wc))
        if not self._class_atom:
            log("RAW", f"RegisterClassW failed err={ctypes.get_last_error()}")
            self.ready.set()
            return
        self.hwnd = user32.CreateWindowExW(
            0, cls, "probe", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None
        )
        if not self.hwnd:
            log("RAW", f"CreateWindowExW failed err={ctypes.get_last_error()}")
            self.ready.set()
            return
        rid = RAWINPUTDEVICE(1, 6, self.flags, self.hwnd)
        ok = user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE))
        log(
            "RAW",
            f"register keyboard raw input flags=0x{self.flags:X} -> {bool(ok)} "
            f"err={ctypes.get_last_error()}",
        )
        self.ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def stop(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_QUIT, 0, 0)


# ---------------------------------------------------------------------------
# Low-level hook
# ---------------------------------------------------------------------------
class HookListener(threading.Thread):
    def __init__(self, delay_ms: int = 0) -> None:
        super().__init__(name="probe-hook", daemon=True)
        self.blocked_vks: set[int] = set()
        self.delay_ms = delay_ms
        self.ready = threading.Event()
        self.thread_id = None
        self.hook = None
        self._proc = HOOKPROC(self._hook_impl)

    def _hook_impl(self, ncode, wparam, lparam):
        if ncode == HC_ACTION:
            kb = ctypes.cast(lparam, POINTER(KBDLLHOOKSTRUCT)).contents
            injected = bool(kb.flags & LLKHF_INJECTED)
            log(
                "HOOK",
                f"{'DOWN' if wparam in (0x100, 0x104) else 'UP  '} "
                f"vk=0x{kb.vkCode:02X} scan=0x{kb.scanCode:02X} flags=0x{kb.flags:X} "
                f"inj={injected} extra=0x{kb.dwExtraInfo:X}",
            )
            if self.delay_ms:
                log("HOOK", f"  -> WAIT {self.delay_ms}ms before deciding")
                time.sleep(self.delay_ms / 1000)
                log("HOOK", "  -> WAKE, deciding now")
            if kb.vkCode in self.blocked_vks:
                log("HOOK", f"  -> SWALLOW vk=0x{kb.vkCode:02X}")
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
            self.hook = None
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)


# ---------------------------------------------------------------------------
# Synthetic keys
# ---------------------------------------------------------------------------
def send_vk(vk: int, down: bool) -> None:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(
        wVk=vk,
        wScan=0,
        dwFlags=0 if down else KEYEVENTF_KEYUP,
        time=0,
        dwExtraInfo=MAGIC,
    )
    n = user32.SendInput(1, byref(inp), sizeof(INPUT))
    log("SEND", f"{'DOWN' if down else 'UP  '} vk=0x{vk:02X} sent={n}")


def main() -> None:
    nolegacy = "--nolegacy" in sys.argv[1:]
    delay_ms = 0
    for arg in sys.argv[1:]:
        if arg.startswith("--delay="):
            delay_ms = int(arg.split("=", 1)[1])
    flags = RIDEV_INPUTSINK | (RIDEV_NOLEGACY if nolegacy else 0)
    log("MAIN", f"start nolegacy={nolegacy} flags=0x{flags:X} delay={delay_ms}ms")
    raw = RawListener(flags=flags)
    hook = HookListener(delay_ms=delay_ms)
    hook.blocked_vks.add(VK_F13)
    raw.start()
    raw.ready.wait(3)
    hook.start()
    hook.ready.wait(3)
    time.sleep(0.3)

    log("MAIN", "test A: F14 (not blocked)")
    threading.Thread(target=send_vk, args=(VK_F14, True), daemon=True).start()
    time.sleep(0.15)
    threading.Thread(target=send_vk, args=(VK_F14, False), daemon=True).start()
    time.sleep(1.5)

    log("MAIN", "test B: F13 (hook returns 1)")
    threading.Thread(target=send_vk, args=(VK_F13, True), daemon=True).start()
    time.sleep(0.15)
    threading.Thread(target=send_vk, args=(VK_F13, False), daemon=True).start()
    time.sleep(1.5)

    log("MAIN", "done")
    hook.stop()
    raw.stop()
    time.sleep(0.3)


if __name__ == "__main__":
    main()
