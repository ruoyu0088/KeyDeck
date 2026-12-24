"""Pure Win32 (ctypes) Raw Input listener, WH_KEYBOARD_LL hook, SendInput sender,
foreground window reader, and device enumerator."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import queue
import re
import threading
from ctypes import POINTER, byref, sizeof
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .keymap import HookKey, KeyAction, RawKey, WindowInfo

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
WH_KEYBOARD_LL = 13
HC_ACTION = 0
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
RIM_TYPEKEYBOARD = 1
RIM_TYPEHID = 2
RIDI_DEVICENAME = 0x20000007
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
MAGIC = 0x4B424D50  # "KBMP" — marks our own synthetic SendInput events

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


class RAWHID(ctypes.Structure):
    _fields_ = [("dwSizeHid", wt.DWORD), ("dwCount", wt.DWORD)]


class RAWINPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("keyboard", RAWKEYBOARD), ("hid", RAWHID)]

    _anonymous_ = ("u",)
    _fields_ = [("header", RAWINPUTHEADER), ("u", _U)]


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


# Win32 function prototypes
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
user32.GetRawInputDeviceList.argtypes = [
    POINTER(RAWINPUTDEVICELIST), POINTER(wt.UINT), wt.UINT
]
user32.GetRawInputDeviceList.restype = wt.UINT
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.SendInput.argtypes = [wt.UINT, POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = wt.SHORT
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE, wt.DWORD, wt.LPWSTR, POINTER(wt.DWORD)
]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL


_VID_PID_RE = re.compile(r"(VID[_&][0-9A-Fa-f]{4,8}&PID[_&][0-9A-Fa-f]{4,8})", re.IGNORECASE)


def extract_vid_pid(device_path: str) -> str:
    """Extract a concise VID/PID match token from a Raw Input device path."""
    m = _VID_PID_RE.search(device_path or "")
    if m:
        return m.group(1).upper()
    parts = [p for p in (device_path or "").split("#") if p and not p.startswith("?")]
    return parts[1] if len(parts) >= 2 else (device_path or "")


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_vk_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def foreground_info() -> WindowInfo:
    """Read the current foreground window metadata without third-party packages."""
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return WindowInfo(0, "", "", 0, "")

    length = max(0, int(user32.GetWindowTextLengthW(hwnd)))
    title_buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, title_buf, length + 1)

    class_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, class_buf, 256)

    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, byref(pid))
    process = ""
    if pid.value:
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                path_buf = ctypes.create_unicode_buffer(1024)
                size = wt.DWORD(len(path_buf))
                if kernel32.QueryFullProcessImageNameW(handle, 0, path_buf, byref(size)):
                    process = Path(path_buf.value).name
            finally:
                kernel32.CloseHandle(handle)

    return WindowInfo(
        hwnd=hwnd,
        title=title_buf.value,
        class_name=class_buf.value,
        pid=int(pid.value),
        process=process,
    )


@dataclass(frozen=True)
class RawDeviceInfo:
    handle: int
    kind: str  # "keyboard" | "hid"
    vid_pid: str
    path: str


def _query_device_name(hdevice: int) -> str:
    size = wt.UINT(0)
    user32.GetRawInputDeviceInfoW(hdevice, RIDI_DEVICENAME, None, byref(size))
    if not size.value:
        return "?"
    buf = ctypes.create_unicode_buffer(size.value + 1)
    got = user32.GetRawInputDeviceInfoW(hdevice, RIDI_DEVICENAME, buf, byref(size))
    if got in (0, 0xFFFFFFFF):
        return "?"
    return buf.value


def list_raw_devices(include_hid: bool = True) -> list[RawDeviceInfo]:
    count = wt.UINT(0)
    if user32.GetRawInputDeviceList(None, byref(count), sizeof(RAWINPUTDEVICELIST)) == 0xFFFFFFFF:
        return []
    devices = (RAWINPUTDEVICELIST * count.value)()
    if user32.GetRawInputDeviceList(devices, byref(count), sizeof(RAWINPUTDEVICELIST)) == 0xFFFFFFFF:
        return []
    result: list[RawDeviceInfo] = []
    for i in range(count.value):
        dtype = devices[i].dwType
        if dtype == RIM_TYPEKEYBOARD:
            kind = "keyboard"
        elif include_hid and dtype == RIM_TYPEHID:
            kind = "hid"
        else:
            continue
        h = int(devices[i].hDevice or 0)
        if not h:
            continue
        path = _query_device_name(h)
        result.append(RawDeviceInfo(handle=h, kind=kind, vid_pid=extract_vid_pid(path), path=path))
    return result


class RawListener(threading.Thread):
    """Message-only window listening for Raw Input Keyboard and Consumer HID."""

    def __init__(
        self,
        on_key: Callable[[RawKey], None],
        on_consumer: Callable[[str, bytes], None] | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        super().__init__(name="raw-input", daemon=True)
        self.on_key = on_key
        self.on_consumer = on_consumer
        self.on_log = on_log
        self.hwnd = None
        self.ok = False
        self.consumer_ok = False
        self.ready = threading.Event()
        self.device_names: dict[int, str] = {}
        self._wndproc = WNDPROC(self._wndproc_impl)

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                self._read(lparam)
            except Exception as exc:
                self._log("err", "RAW!", f"读取失败: {exc!r}")
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def device_name(self, hdevice: int) -> str:
        if hdevice in self.device_names:
            return self.device_names[hdevice]
        name = _query_device_name(hdevice)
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
        hdevice = int(raw.header.hDevice or 0)
        if raw.header.dwType == RIM_TYPEKEYBOARD:
            kb = raw.keyboard
            event = RawKey(
                vk=kb.VKey,
                scan=kb.MakeCode,
                down=not bool(kb.Flags & 0x01),
                hdevice=hdevice,
                name=self.device_name(hdevice) if hdevice else "",
                extra=kb.ExtraInformation,
            )
            self.on_key(event)
        elif raw.header.dwType == RIM_TYPEHID and self.on_consumer is not None:
            hid = RAWHID.from_buffer(buf, sizeof(RAWINPUTHEADER))
            data_off = sizeof(RAWINPUTHEADER) + sizeof(RAWHID)
            avail = max(0, size.value - data_off)
            data_len = min(hid.dwSizeHid * hid.dwCount, avail)
            data = bytes(buf[data_off : data_off + data_len])
            self.on_consumer(self.device_name(hdevice) if hdevice else "", data)

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"KbStudioRaw_{id(self)}"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls
        if not user32.RegisterClassW(byref(wc)):
            self._log("err", "RAW", f"RegisterClassW 失败 err={ctypes.get_last_error()}")
            self.ready.set()
            return
        self.hwnd = user32.CreateWindowExW(
            0, cls, "raw", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None
        )
        if not self.hwnd:
            self._log("err", "RAW", f"CreateWindowExW 失败 err={ctypes.get_last_error()}")
            self.ready.set()
            return

        rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, self.hwnd)
        ctypes.set_last_error(0)
        self.ok = bool(user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE)))
        self._log("ok" if self.ok else "err", "RAW", f"键盘 Raw Input 注册 -> {self.ok}")

        consumer = RAWINPUTDEVICE(0x0C, 0x01, RIDEV_INPUTSINK, self.hwnd)
        ctypes.set_last_error(0)
        self.consumer_ok = bool(
            user32.RegisterRawInputDevices(byref(consumer), 1, sizeof(RAWINPUTDEVICE))
        )
        self._log("ok" if self.consumer_ok else "warn", "RAW", f"Consumer HID 注册 -> {self.consumer_ok}")
        self.ready.set()
        if not self.ok:
            return

        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def stop(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_QUIT, 0, 0)


class KeyboardHook(threading.Thread):
    """Single global WH_KEYBOARD_LL hook thread."""

    def __init__(
        self,
        on_key: Callable[[HookKey], bool],
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        super().__init__(name="keyboard-hook", daemon=True)
        self.on_key = on_key
        self.on_log = on_log
        self.ok = False
        self.ready = threading.Event()
        self.thread_id = 0
        self.hook = None
        self._proc = HOOKPROC(self._hook_impl)

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    def _hook_impl(self, ncode, wparam, lparam):
        if ncode == HC_ACTION:
            kb = ctypes.cast(lparam, POINTER(KBDLLHOOKSTRUCT)).contents
            event = HookKey(
                vk=int(kb.vkCode),
                scan=int(kb.scanCode),
                flags=int(kb.flags),
                down=wparam in (0x100, 0x104),
                extra=int(kb.dwExtraInfo),
            )
            try:
                if self.on_key(event):
                    return 1
            except Exception as exc:
                self._log("err", "HOOK!", f"回调异常: {exc!r}")
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    def run(self) -> None:
        self.thread_id = kernel32.GetCurrentThreadId()
        self.hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        self.ok = bool(self.hook)
        self._log("ok" if self.ok else "err", "HOOK", f"低级键盘钩子安装 -> {self.ok}")
        self.ready.set()
        if not self.ok:
            return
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


def _key_input(vk: int, up: bool) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.ki = KEYBDINPUT(
        wVk=vk,
        wScan=0,
        dwFlags=KEYEVENTF_KEYUP if up else 0,
        time=0,
        dwExtraInfo=MAGIC,
    )
    return item


class ActionSender:
    """Dedicated thread for sending synthetic key chords via SendInput."""

    def __init__(self, on_log: Callable[[str, str, str], None] | None = None) -> None:
        self.on_log = on_log
        self.q: queue.Queue[KeyAction | None] = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="sender", daemon=True)
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._started = True
            self.thread.start()

    def submit(self, action: KeyAction) -> None:
        self.q.put(action)

    def stop(self) -> None:
        if self._started:
            self.q.put(None)
            self.thread.join(timeout=1.0)
            self._started = False

    def _run(self) -> None:
        while True:
            action = self.q.get()
            if action is None:
                return
            try:
                self._send(action)
            except Exception as exc:
                if self.on_log:
                    self.on_log("err", "SEND!", f"{action.label}: {exc!r}")

    def _send(self, action: KeyAction) -> None:
        held: list[int] = []
        for mod in action.mods:
            if not is_vk_down(mod):
                held.append(mod)

        seq: list[tuple[int, bool]] = []
        seq.extend((mod, False) for mod in held)
        seq.append((action.vk, False))
        seq.append((action.vk, True))
        seq.extend((mod, True) for mod in reversed(held))

        events = (INPUT * len(seq))()
        for i, (vk, up) in enumerate(seq):
            events[i] = _key_input(vk, up)
        sent = user32.SendInput(len(seq), events, sizeof(INPUT))
        if sent != len(seq) and self.on_log:
            self.on_log("err", "SEND!", f"{action.label}: SendInput {sent}/{len(seq)}")
