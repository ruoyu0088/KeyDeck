"""Probe: does RIDEV_NOLEGACY really suppress legacy keyboard messages?

Run this, then press a key on each keyboard while the window is focused.

What it does:
  * registers keyboard raw input with RIDEV_INPUTSINK | RIDEV_NOLEGACY, which
    asks Windows to stop delivering WM_KEYDOWN/WM_CHAR for *physical* keyboards;
  * opens a normal Tk window and logs every <KeyPress> it receives;
  * synthesises F14 with SendInput to check whether re-synthesised keys still
    reach normal applications while NOLEGACY is active;
  * polls GetAsyncKeyState('1') to see whether key state is still updated when
    legacy messages are suppressed.

Expected if NOLEGACY works as documented:
  * physical keys: RAW lines appear, TK lines do NOT;
  * synthetic F14: both RAW (hDevice=0) and TK lines appear;
  * GetAsyncKeyState sees physical '1' go down/up.

The registration is removed on exit; if the process is killed, Windows removes
it when the process dies.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import queue
import sys
import threading
import time
import tkinter as tk
from ctypes import POINTER, byref, sizeof

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
WH_KEYBOARD_LL = 13
RIDEV_REMOVE = 0x00000001
RIDEV_INPUTSINK = 0x00000100
RIDEV_NOLEGACY = 0x00000030
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
RIM_TYPEKEYBOARD = 1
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
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
user32.RegisterRawInputDevices.argtypes = [POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT]
user32.RegisterRawInputDevices.restype = wt.BOOL
user32.GetRawInputData.argtypes = [
    wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT), wt.UINT,
]
user32.GetRawInputData.restype = wt.UINT
user32.GetRawInputDeviceInfoW.argtypes = [
    wt.HANDLE, wt.UINT, wt.LPVOID, POINTER(wt.UINT),
]
user32.GetRawInputDeviceInfoW.restype = wt.UINT
user32.SendInput.argtypes = [wt.UINT, POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD

RIDI_DEVICENAME = 0x20000007
T0 = time.perf_counter_ns()
EVENTS: "queue.Queue[tuple[str, str]]" = queue.Queue()


def log(source: str, msg: str) -> None:
    ms = (time.perf_counter_ns() - T0) / 1_000_000
    print(f"{ms:9.3f} ms  {source:<5} {msg}", flush=True)


class RawListener(threading.Thread):
    def __init__(self, nolegacy: bool = True) -> None:
        super().__init__(name="probe-raw", daemon=True)
        self.nolegacy = nolegacy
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
            got = user32.GetRawInputDeviceInfoW(
                hdevice, RIDI_DEVICENAME, buf, byref(size)
            )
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
            f"{'DOWN' if down else 'UP  '} vk=0x{kb.VKey:02X} scan=0x{kb.MakeCode:02X} "
            f"flags=0x{kb.Flags:X} hDevice=0x{(raw.header.hDevice or 0):X} {name}",
        )
        EVENTS.put(("raw", f"{'D' if down else 'U'} 0x{kb.VKey:02X}"))

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"ProbeNoLegacyRaw_{id(self)}"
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
        flags = RIDEV_INPUTSINK | (RIDEV_NOLEGACY if self.nolegacy else 0)
        rid = RAWINPUTDEVICE(1, 6, flags, self.hwnd)
        ok = user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE))
        log("RAW", f"register flags=0x{flags:X} -> {bool(ok)} err={ctypes.get_last_error()}")
        self.ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def cleanup(self) -> None:
        rid = RAWINPUTDEVICE(1, 6, RIDEV_REMOVE, None)
        ok = user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE))
        log("RAW", f"unregister -> {bool(ok)} err={ctypes.get_last_error()}")
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_QUIT, 0, 0)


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
    nolegacy = "--control" not in sys.argv[1:]
    raw = RawListener(nolegacy=nolegacy)
    raw.start()
    raw.ready.wait(3)

    root = tk.Tk()
    root.title("NOLEGACY probe - press keys on K1 and K2 now")
    root.geometry("760x300")
    root.attributes("-topmost", True)
    label = tk.Label(
        root,
        text=("NOLEGACY is ON: press 1 on K1, then 1 on K2.\n"
              "RAW should appear; TK should stay 0.")
        if nolegacy else
        ("CONTROL: NOLEGACY is OFF. The window needs focus.\n"
         "Synthetic F14 should appear here as a TK KeyPress."),
        font=("Segoe UI", 11),
        justify="left",
    )
    label.pack(padx=18, pady=18)

    state = {"down": 0, "up": 0, "q": 0}

    def on_key(event):
        state["down"] += 1
        log("TK", f"KeyPress keysym={event.keysym!r} keycode={event.keycode} state={event.state}")
        label.config(text=f"TK key events: {state['down']} down / {state['up']} up")

    def on_key_up(event):
        state["up"] += 1
        log("TK", f"KeyRelease keysym={event.keysym!r} keycode={event.keycode}")

    root.bind("<KeyPress>", on_key)
    root.bind("<KeyRelease>", on_key_up)

    def focus_check():
        hwnd = root.winfo_id()
        top = user32.GetAncestor(hwnd, 2)  # GA_ROOT
        fg = user32.GetForegroundWindow()
        log(
            "MAIN",
            f"focus: tk_hwnd=0x{hwnd:X} top=0x{top:X} foreground=0x{fg:X} "
            f"tk_is_fg={top == fg} focus_get={root.focus_get()!r}",
        )
        root.focus_force()
        root.lift()
        user32.SetForegroundWindow(top)
        log("MAIN", f"after force: foreground=0x{user32.GetForegroundWindow():X}")

    root.after(300, focus_check)

    def synth():
        hwnd = root.winfo_id()
        top = user32.GetAncestor(hwnd, 2)
        log(
            "MAIN",
            f"sending synthetic F14, fg=0x{user32.GetForegroundWindow():X} "
            f"tk_top=0x{top:X}",
        )
        send_vk(VK_F14, True)
        root.after(80, lambda: send_vk(VK_F14, False))

    root.after(1500, synth)

    # Poll '1' state: does NOLEGACY still update the async key state?
    last = 0

    def poll():
        nonlocal last
        st = user32.GetAsyncKeyState(0x31) & 0x8000
        if bool(st) != bool(last):
            log("STATE", f"async '1' {'DOWN' if st else 'UP'}")
            last = st
        root.after(25, poll)

    root.after(100, poll)
    root.after(12000, root.destroy)
    try:
        root.mainloop()
    finally:
        raw.cleanup()
        time.sleep(0.2)
        log("MAIN", "done")


if __name__ == "__main__":
    main()
