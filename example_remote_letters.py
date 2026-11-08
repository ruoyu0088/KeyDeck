"""Example: a remote keyboard's digits 1..5 become letters a..e.

This is the "sticky device mode" prototype:

  * Raw Input identifies which keyboard sent the last key.
  * The first key from the remote only switches the mode; it is not remapped.
  * While the remote is active, 1..5 are swallowed and replaced by a..e.
  * Any key from the normal keyboard switches the mode back.
  * The physical key-up is deliberately allowed through, so Raw Input can see
    the device even when the key-down was swallowed.  (The target receives a
    harmless key-up without a key-down.)
  * A timeout (default 5 s) is a fallback in case a key-up is not reported.

Run it from a console:

    C:\\pixi_env\\.pixi\\envs\\default\\python.exe example_remote_letters.py

Then:
  1. Press a harmless key on the remote (e.g. Home) to enter remote mode.
  2. Press 1 2 3 4 5 on the remote -> should type a b c d e.
  3. Press Shift or a letter on the normal keyboard to return.
  4. Press 1 2 3 4 5 on the normal keyboard -> should type 1 2 3 4 5.

No GUI and no driver: a hidden message-only window receives WM_INPUT, and a
WH_KEYBOARD_LL hook does the swallowing/replacement.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import queue
import sys
import threading
import time
from ctypes import POINTER, byref, sizeof
from dataclasses import dataclass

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
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
MAGIC = 0x4B424D50  # "KBMP"
ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

VK_1, VK_2, VK_3, VK_4, VK_5 = 0x31, 0x32, 0x33, 0x34, 0x35
VK_A, VK_B, VK_C, VK_D, VK_E = 0x41, 0x42, 0x43, 0x44, 0x45
DIGIT_TO_LETTER = {
    VK_1: VK_A,
    VK_2: VK_B,
    VK_3: VK_C,
    VK_4: VK_D,
    VK_5: VK_E,
}

DEFAULT_REMOTE_MATCH = "VID_4842&PID_0001"

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

T0 = time.perf_counter_ns()
_log_lock = threading.Lock()


def log(source: str, msg: str) -> None:
    ms = (time.perf_counter_ns() - T0) / 1_000_000
    with _log_lock:
        print(f"{ms:9.3f} ms  {source:<5} {msg}", flush=True)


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
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD


@dataclass(frozen=True)
class RawKey:
    vk: int
    scan: int
    down: bool
    hdevice: int
    name: str
    extra: int


@dataclass(frozen=True)
class HookKey:
    vk: int
    scan: int
    flags: int
    down: bool
    extra: int

    @property
    def injected(self) -> bool:
        return bool(self.flags & LLKHF_INJECTED)


class RawListener(threading.Thread):
    def __init__(self, on_key) -> None:
        super().__init__(name="raw-input", daemon=True)
        self.on_key = on_key
        self.hwnd = None
        self.ready = threading.Event()
        self.device_names: dict[int, str] = {}
        self._wndproc = WNDPROC(self._wndproc_impl)

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                self._read(lparam)
            except Exception as exc:  # never let an exception escape a ctypes callback
                log("RAW!", f"read failed: {exc!r}")
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _device_name(self, hdevice: int) -> str:
        if hdevice in self.device_names:
            return self.device_names[hdevice]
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
        self.device_names[hdevice] = name
        return name

    def _read(self, lparam) -> None:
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
        hdevice = int(raw.header.hDevice or 0)
        event = RawKey(
            vk=kb.VKey,
            scan=kb.MakeCode,
            down=not bool(kb.Flags & 0x01),
            hdevice=hdevice,
            name=self._device_name(hdevice) if hdevice else "",
            extra=kb.ExtraInformation,
        )
        try:
            self.on_key(event)
        except Exception as exc:  # never kill the message pump
            log("RAW!", f"callback failed: {exc!r}")

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"KbRemapExampleRaw_{id(self)}"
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

    def stop(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_QUIT, 0, 0)


class KeyboardHook(threading.Thread):
    def __init__(self, on_key) -> None:
        super().__init__(name="keyboard-hook", daemon=True)
        self.on_key = on_key
        self.ready = threading.Event()
        self.thread_id = 0
        self.hook = None
        self._proc = HOOKPROC(self._hook_impl)

    def _hook_impl(self, ncode, wparam, lparam):
        if ncode == HC_ACTION:
            kb = ctypes.cast(lparam, POINTER(KBDLLHOOKSTRUCT)).contents
            event = HookKey(
                vk=kb.vkCode,
                scan=kb.scanCode,
                flags=kb.flags,
                down=wparam in (0x100, 0x104),
                extra=int(kb.dwExtraInfo),
            )
            try:
                if self.on_key(event):
                    return 1
            except Exception as exc:
                log("HOOK!", f"callback failed: {exc!r}")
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


def send_key(vk: int) -> None:
    events = (INPUT * 2)()
    for i, down in enumerate((True, False)):
        events[i].type = INPUT_KEYBOARD
        events[i].ki = KEYBDINPUT(
            wVk=vk,
            wScan=0,
            dwFlags=0 if down else KEYEVENTF_KEYUP,
            time=0,
            dwExtraInfo=MAGIC,
        )
    sent = user32.SendInput(2, events, sizeof(INPUT))
    log("SEND", f"vk=0x{vk:02X} sent={sent}")


class StickyMode:
    """The previous Raw Input event decides how the next hook event is treated."""

    def __init__(self, remote_match: str, timeout: float) -> None:
        self.remote_match = remote_match.casefold()
        self.timeout = timeout
        self._lock = threading.RLock()
        self._remote = False
        self._deadline = 0.0

    def name_is_remote(self, name: str) -> bool:
        return bool(self.remote_match) and self.remote_match in name.casefold()

    def note_raw(self, event: RawKey) -> str | None:
        """Update mode from a physical key event; return 'remote'/'local' on change."""
        if not event.hdevice:
            return None  # synthetic SendInput key
        if event.extra == MAGIC:
            return None
        with self._lock:
            old = self._remote
            if self.name_is_remote(event.name):
                self._remote = True
                self._deadline = time.monotonic() + self.timeout if self.timeout else 0.0
            else:
                self._remote = False
            if old != self._remote:
                return "remote" if self._remote else "local"
        return None

    def is_remote(self) -> bool:
        with self._lock:
            if self._remote and self.timeout and time.monotonic() > self._deadline:
                self._remote = False
            return self._remote

    def reset(self) -> None:
        with self._lock:
            self._remote = False


def main() -> None:
    parser = argparse.ArgumentParser(description="Remote digits 1..5 -> letters a..e")
    parser.add_argument(
        "--remote", default=DEFAULT_REMOTE_MATCH,
        help=f"substring in the remote's Raw Input device path (default: {DEFAULT_REMOTE_MATCH})",
    )
    parser.add_argument(
        "--timeout", type=float, default=5.0,
        help="seconds of remote inactivity before falling back to local mode (0 = never)",
    )
    parser.add_argument(
        "--duration", type=float, default=0.0,
        help="run for N seconds, then exit (useful for automated tests)",
    )
    parser.add_argument("--verbose", action="store_true", help="log every key")
    args = parser.parse_args()

    mode = StickyMode(args.remote, args.timeout)
    blocked_down: set[int] = set()
    replacements: queue.Queue[int | None] = queue.Queue()

    def sender() -> None:
        while True:
            vk = replacements.get()
            if vk is None:
                return
            send_key(vk)

    sender_thread = threading.Thread(target=sender, name="sender", daemon=True)
    sender_thread.start()

    def on_raw(event: RawKey) -> None:
        if event.hdevice:
            log(
                "RAW",
                f"{'DOWN' if event.down else 'UP  '} vk=0x{event.vk:02X} "
                f"scan=0x{event.scan:02X} dev={event.name}",
            )
        change = mode.note_raw(event)
        if change:
            log("MODE", f"-> {change} (from raw device)")

    def on_key(event: HookKey) -> bool:
        # Never touch our own synthetic letters.
        if event.injected or event.extra == MAGIC:
            return False

        if event.down:
            if mode.is_remote() and event.vk in DIGIT_TO_LETTER:
                blocked_down.add(event.vk)
                target = DIGIT_TO_LETTER[event.vk]
                log("REMAP", f"vk=0x{event.vk:02X} -> 0x{target:02X} (swallow down)")
                replacements.put(target)
                return True
            if args.verbose:
                log(
                    "HOOK",
                    f"pass DOWN vk=0x{event.vk:02X} mode={'remote' if mode.is_remote() else 'local'}",
                )
            return False

        # Key-up: always let it through.  Raw Input then sees the device even
        # when the matching key-down was swallowed, so the mode can switch back.
        if event.vk in blocked_down:
            blocked_down.discard(event.vk)
            log("HOOK", f"pass UP   vk=0x{event.vk:02X} (for Raw Input)")
        elif args.verbose:
            log("HOOK", f"pass UP   vk=0x{event.vk:02X}")
        return False

    raw = RawListener(on_raw)
    hook = KeyboardHook(on_key)
    raw.start()
    raw.ready.wait(3)
    hook.start()
    hook.ready.wait(3)
    time.sleep(0.3)

    log("MAIN", f"remote match: {args.remote!r}")
    log("MAIN", "remote digits: 1->a 2->b 3->c 4->d 5->e")
    log("MAIN", "press any remote key to enter remote mode; any normal key returns")
    log("MAIN", "console commands: r=reset, s=status, q=quit")
    if args.duration:
        log("MAIN", f"test window: {args.duration:.0f}s")
        time.sleep(args.duration)
    else:
        try:
            for line in sys.stdin:
                cmd = line.strip().lower()
                if cmd in ("q", "quit", "exit"):
                    break
                if cmd in ("r", "reset"):
                    mode.reset()
                    blocked_down.clear()
                    log("MAIN", "mode reset to local")
                elif cmd in ("s", "status"):
                    log("MAIN", f"mode={'remote' if mode.is_remote() else 'local'}")
        except (KeyboardInterrupt, EOFError):
            pass

    hook.stop()
    raw.stop()
    replacements.put(None)
    sender_thread.join(timeout=1)
    time.sleep(0.2)
    log("MAIN", "done")


if __name__ == "__main__":
    main()
