"""Console-only probe: delay the low-level hook, wait for Raw Input, then block.

No Tk, no visible window in this process.  A hidden message-only window receives
WM_INPUT; a separate console-less child process (key_sink.py) owns a normal
window and records whether the key survived the hook.

Expected result if the idea works:
  * HOOK sees F13 down and sleeps.
  * RAW sees F13 down while the hook is still asleep.
  * HOOK wakes, finds the matching RAW event, returns 1.
  * The child key sink's log contains no F13 WM_KEYDOWN.

Run:
    C:\\pixi_env\\.pixi\\envs\\default\\python.exe tools\\probe_delayed_console.py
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
VK_F13 = 0x7C
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
MAGIC = 0x4B424D50  # "KBMP"
ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

DELAY_MS = 400
T0 = time.perf_counter_ns()
_log_lock = threading.Lock()


def log(source: str, msg: str) -> None:
    ms = (time.perf_counter_ns() - T0) / 1_000_000
    with _log_lock:
        print(f"{ms:9.3f} ms  {source:<6} {msg}", flush=True)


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
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.GetForegroundWindow.restype = wt.HWND
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD


class RawListener(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="probe-raw", daemon=True)
        self.hwnd = None
        self.ready = threading.Event()
        self.seq = 0
        self.events: list[dict] = []
        self._lock = threading.Lock()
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
        with self._lock:
            self.seq += 1
            seq = self.seq
            self.events.append(
                {
                    "seq": seq,
                    "down": down,
                    "vk": kb.VKey,
                    "scan": kb.MakeCode,
                    "hdevice": int(raw.header.hDevice or 0),
                    "name": name,
                    "time": time.perf_counter_ns(),
                }
            )
        log(
            "RAW",
            f"#{seq} {'DOWN' if down else 'UP  '} vk=0x{kb.VKey:02X} "
            f"scan=0x{kb.MakeCode:02X} hDevice=0x{(raw.header.hDevice or 0):X} {name}",
        )

    def find_after(self, seq: int, vk: int, down: bool) -> dict | None:
        with self._lock:
            for ev in self.events:
                if ev["seq"] > seq and ev["vk"] == vk and ev["down"] == down:
                    return ev
        return None

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"ProbeConsoleRaw_{id(self)}"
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


class HookListener(threading.Thread):
    def __init__(
        self, raw: RawListener, delay_ms: int, block_vk: int = VK_F13,
        pass_up: bool = False,
    ) -> None:
        super().__init__(name="probe-hook", daemon=True)
        self.raw = raw
        self.delay_ms = delay_ms
        self.block_vk = block_vk
        self.pass_up = pass_up
        self.ready = threading.Event()
        self.thread_id = None
        self.hook = None
        self.down_blocked: set[int] = set()
        self._proc = HOOKPROC(self._hook_impl)

    def _hook_impl(self, ncode, wparam, lparam):
        if ncode == HC_ACTION:
            kb = ctypes.cast(lparam, POINTER(KBDLLHOOKSTRUCT)).contents
            down = wparam in (0x100, 0x104)
            injected = bool(kb.flags & LLKHF_INJECTED)
            log(
                "HOOK",
                f"{'DOWN' if down else 'UP  '} vk=0x{kb.vkCode:02X} "
                f"scan=0x{kb.scanCode:02X} inj={injected}",
            )
            # Block keyup immediately if its keydown was swallowed.
            if not down and kb.vkCode in self.down_blocked:
                self.down_blocked.discard(kb.vkCode)
                if self.pass_up:
                    log("HOOK", f"  -> PASS UP vk=0x{kb.vkCode:02X} (for Raw Input)")
                else:
                    log("HOOK", f"  -> SWALLOW UP vk=0x{kb.vkCode:02X}")
                    return 1
            if down and kb.vkCode == self.block_vk:
                with self.raw._lock:
                    seq_before = self.raw.seq
                log("HOOK", f"  -> WAIT {self.delay_ms}ms for RAW (seq={seq_before})")
                time.sleep(self.delay_ms / 1000)
                match = self.raw.find_after(seq_before, kb.vkCode, True)
                if match is None:
                    log("HOOK", "  -> WAKE: no matching RAW, fail-open")
                    return user32.CallNextHookEx(None, ncode, wparam, lparam)
                log("HOOK", f"  -> WAKE: RAW seq={match['seq']} matched, SWALLOW")
                self.down_blocked.add(kb.vkCode)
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
    delay_ms = DELAY_MS
    block_vk = VK_F13
    physical = "--physical" in sys.argv[1:]
    pass_up = "--pass-up" in sys.argv[1:]
    seconds = 10.0
    for arg in sys.argv[1:]:
        if arg.startswith("--delay="):
            delay_ms = int(arg.split("=", 1)[1])
        elif arg.startswith("--key="):
            block_vk = int(arg.split("=", 1)[1], 0)
        elif arg.startswith("--seconds="):
            seconds = float(arg.split("=", 1)[1])
    log("MAIN", f"delay={delay_ms}ms block_vk=0x{block_vk:02X} physical={physical}")
    py = sys.executable
    here = os.path.dirname(os.path.abspath(__file__))
    sink_script = os.path.join(here, "key_sink.py")
    sink_log = os.path.join(here, "delayed_console_sink.log")
    open(sink_log, "w", encoding="utf-8").close()

    child = subprocess.Popen([py, sink_script, sink_log])
    log("MAIN", f"child pid={child.pid} log={sink_log}")
    try:
        hwnd = 0
        for _ in range(40):
            time.sleep(0.1)
            hwnd = user32.FindWindowW("DSHKeySink", None)
            if hwnd:
                break
        if not hwnd:
            log("MAIN", "child window not found")
            return
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.5)
        fg = user32.GetForegroundWindow()
        log("MAIN", f"child hwnd=0x{hwnd:X} fg=0x{fg:X} focused={fg == hwnd}")

        raw = RawListener()
        hook = HookListener(raw, delay_ms, block_vk, pass_up)
        raw.start()
        raw.ready.wait(3)
        hook.start()
        hook.ready.wait(3)
        time.sleep(0.5)

        if physical:
            log("MAIN", f"press vk=0x{block_vk:02X} on K1 now ({seconds:.0f}s window)")
            time.sleep(seconds)
        else:
            log("MAIN", f"send synthetic vk=0x{block_vk:02X} down/up")
            threading.Thread(target=send_vk, args=(block_vk, True), daemon=True).start()
            time.sleep(0.1)
            threading.Thread(target=send_vk, args=(block_vk, False), daemon=True).start()
            time.sleep(2.0)

        hook.stop()
        raw.stop()
        time.sleep(0.3)
    finally:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()

    log("MAIN", "---- child key sink log ----")
    with open(sink_log, encoding="utf-8") as fh:
        for line in fh:
            print(line.rstrip(), flush=True)
    log("MAIN", "done")


if __name__ == "__main__":
    main()
