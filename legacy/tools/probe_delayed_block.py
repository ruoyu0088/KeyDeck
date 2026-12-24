"""Probe: can a low-level hook wait for Raw Input, then still swallow the key?

The hook sleeps DELAY_MS, giving the Raw Input listener time to see the key and
identify the device.  Then it returns 1 for '1'.  A Tk window logs whether the
key still arrives as a normal WM_KEYDOWN.

Run:
    python tools\\probe_delayed_block.py

Press 1 on K1, then 1 on K2.  If TK logs a KeyPress for 1, delaying the hook
does not help.  If TK stays silent while RAW logs the key, we can identify the
device first and still swallow the original.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
import tkinter as tk
from ctypes import POINTER, byref, sizeof

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
WH_KEYBOARD_LL = 13
HC_ACTION = 0
LLKHF_INJECTED = 0x10
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
RIM_TYPEKEYBOARD = 1
RIDI_DEVICENAME = 0x20000007
ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

DELAY_MS = 400
BLOCK_VK = 0x7C  # F13, synthetic test key
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
MAGIC = 0x4B424D50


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
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
user32.RegisterRawInputDevices.argtypes = [POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT]
user32.RegisterRawInputDevices.restype = wt.BOOL
user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT), wt.UINT]
user32.GetRawInputData.restype = wt.UINT
user32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT)]
user32.GetRawInputDeviceInfoW.restype = wt.UINT
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.SendInput.argtypes = [wt.UINT, POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.GetForegroundWindow.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD

T0 = time.perf_counter_ns()


def log(source: str, msg: str) -> None:
    ms = (time.perf_counter_ns() - T0) / 1_000_000
    print(f"{ms:9.3f} ms  {source:<5} {msg}", flush=True)


class RawListener(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="probe-raw", daemon=True)
        self.hwnd = None
        self.ready = threading.Event()
        self.names: dict[int, str] = {}
        self._wndproc = WNDPROC(self._wndproc_impl)

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            self._on_input(lparam)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _device_name(self, hdevice: int) -> str:
        if hdevice in self.names:
            return self.names[hdevice]
        size = wt.UINT(0)
        user32.GetRawInputDeviceInfoW(hdevice, RIDI_DEVICENAME, None, byref(size))
        name = "?"
        if size.value:
            buf = ctypes.create_unicode_buffer(size.value + 1)
            got = user32.GetRawInputDeviceInfoW(hdevice, RIDI_DEVICENAME, buf, byref(size))
            if got not in (0, 0xFFFFFFFF):
                name = buf.value
        self.names[hdevice] = name
        return name

    def _on_input(self, lparam) -> None:
        size = wt.UINT(0)
        user32.GetRawInputData(lparam, RID_INPUT, None, byref(size), sizeof(RAWINPUTHEADER))
        if not size.value:
            return
        buf = ctypes.create_string_buffer(size.value)
        if user32.GetRawInputData(
            lparam, RID_INPUT, buf, byref(size), sizeof(RAWINPUTHEADER)
        ) != size.value:
            return
        raw = ctypes.cast(buf, POINTER(RAWINPUT)).contents
        if raw.header.dwType != RIM_TYPEKEYBOARD:
            return
        kb = raw.keyboard
        down = not bool(kb.Flags & 0x01)
        name = self._device_name(raw.header.hDevice or 0)
        log(
            "RAW",
            f"{'DOWN' if down else 'UP  '} vk=0x{kb.VKey:02X} "
            f"scan=0x{kb.MakeCode:02X} hDevice=0x{(raw.header.hDevice or 0):X} {name}",
        )

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"ProbeDelayedRaw_{id(self)}"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls
        if not user32.RegisterClassW(byref(wc)):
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
        rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, self.hwnd)
        ok = user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE))
        log("RAW", f"register -> {bool(ok)} err={ctypes.get_last_error()}")
        self.ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))


class Hook(threading.Thread):
    def __init__(self, delay_ms: int) -> None:
        super().__init__(name="probe-hook", daemon=True)
        self.delay_ms = delay_ms
        self.ready = threading.Event()
        self.thread_id = 0
        self.hook = None
        self._proc = HOOKPROC(self._hook_impl)

    def _hook_impl(self, ncode, wparam, lparam):
        if ncode == HC_ACTION:
            kb = ctypes.cast(lparam, POINTER(KBDLLHOOKSTRUCT)).contents
            injected = bool(kb.flags & LLKHF_INJECTED)
            down = wparam in (0x100, 0x104)
            log(
                "HOOK",
                f"{'DOWN' if down else 'UP  '} vk=0x{kb.vkCode:02X} inj={injected}",
            )
            # Give Raw Input time to deliver the same key.  Delay injected
            # keys too, so the synthetic test exercises the same path.
            log("HOOK", f"  wait {self.delay_ms}ms for RAW")
            time.sleep(self.delay_ms / 1000)
            log("HOOK", "  wake and decide")
            if kb.vkCode == BLOCK_VK:
                log("HOOK", f"  -> BLOCK vk=0x{kb.vkCode:02X}")
                return 1
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    def run(self) -> None:
        self.thread_id = kernel32.GetCurrentThreadId()
        self.hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        log("HOOK", f"install -> {bool(self.hook)} err={ctypes.get_last_error()}")
        self.ready.set()

        def heartbeat() -> None:
            while True:
                time.sleep(1.0)
                log("HOOK", "thread alive")

        threading.Thread(target=heartbeat, daemon=True).start()
        msg = wt.MSG()
        while True:
            ret = user32.GetMessageW(byref(msg), None, 0, 0)
            log("HOOK", f"GetMessage -> {ret}")
            if ret <= 0:
                break
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def stop(self) -> None:
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)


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
    raw = RawListener()
    hook = Hook(DELAY_MS)
    raw.start()
    raw.ready.wait(3)

    root = tk.Tk()
    root.title("delayed-block probe")
    root.geometry("760x260")
    root.attributes("-topmost", True)
    label = tk.Label(
        root,
        text=(
            f"Hook waits {DELAY_MS} ms, then blocks F13.\n"
            "A synthetic F13 will be sent automatically.\n"
            "If TK logs F13, the delayed block did not suppress it."
        ),
        font=("Segoe UI", 12),
        justify="left",
    )
    label.pack(padx=20, pady=20)
    counts = {"down": 0, "up": 0}

    def on_key(event):
        counts["down"] += 1
        log("TK", f"KeyPress keysym={event.keysym!r} keycode={event.keycode}")
        label.config(text=f"TK: {counts['down']} down / {counts['up']} up")

    def on_key_up(event):
        counts["up"] += 1
        log("TK", f"KeyRelease keysym={event.keysym!r} keycode={event.keycode}")
        label.config(text=f"TK: {counts['down']} down / {counts['up']} up")

    root.bind("<KeyPress>", on_key)
    root.bind("<KeyRelease>", on_key_up)

    def focus() -> None:
        top = user32.GetAncestor(root.winfo_id(), 2)
        user32.SetForegroundWindow(top)
        root.focus_force()
        log("MAIN", f"focus top=0x{top:X} fg=0x{user32.GetForegroundWindow():X}")

    root.after(400, focus)
    root.after(800, hook.start)
    root.after(2500, lambda: send_vk(BLOCK_VK, True))
    root.after(2600, lambda: send_vk(BLOCK_VK, False))
    root.after(7000, root.destroy)
    try:
        root.mainloop()
    finally:
        hook.stop()
        if raw.hwnd:
            user32.PostMessageW(raw.hwnd, WM_QUIT, 0, 0)
        time.sleep(0.2)
        log("MAIN", "done")


if __name__ == "__main__":
    main()
