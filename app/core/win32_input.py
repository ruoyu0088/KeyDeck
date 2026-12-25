"""Pure Win32 (ctypes) Raw Input listener, WH_KEYBOARD_LL hook, SendInput sender,
foreground window reader, and device enumerator."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import queue
import re
import subprocess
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
WH_MOUSE_LL = 14
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
HC_ACTION = 0
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
RIM_TYPEKEYBOARD = 1
RIM_TYPEHID = 2
RIDI_DEVICENAME = 0x20000007
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

_EXTENDED_VKS = frozenset({
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,  # PgUp..Down
    0x2D, 0x2E,                                      # Ins, Del
    0x5B, 0x5C, 0x5D,                                # LWin, RWin, Apps
    0x6F, 0xA3, 0xA5,                                # NumpadDiv, RCtrl, RAlt
})
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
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
user32.PeekMessageW.argtypes = [POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.PeekMessageW.restype = wt.BOOL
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
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
user32.MapVirtualKeyW.restype = wt.UINT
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
        # Force creation of this thread's Win32 message queue BEFORE installing WH_KEYBOARD_LL (matches pynput)
        msg = wt.MSG()
        user32.PeekMessageW(byref(msg), None, 0x0400, 0x0400, 0)
        self.hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, None, 0
        )
        self.ok = bool(self.hook)
        self._log("ok" if self.ok else "err", "HOOK", f"低级键盘钩子安装 -> {self.ok}")
        self.ready.set()
        if not self.ok:
            return
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def stop(self) -> None:
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)


class UnifiedInputThread(threading.Thread):
    """Single Win32 message-loop thread hosting BOTH WH_KEYBOARD_LL and Raw Input (WM_INPUT).

    Running both on one message loop avoids multi-thread Win32 input queue contention
    that can delay WH_KEYBOARD_LL delivery for several seconds after startup.
    """

    def __init__(
        self,
        *,
        on_hook_key: Callable[[HookKey], bool],
        on_raw_key: Callable[[RawKey], None],
        on_raw_consumer: Callable[[str, bytes], None] | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        super().__init__(name="win32-input", daemon=True)
        self.on_hook_key = on_hook_key
        self.on_raw_key = on_raw_key
        self.on_raw_consumer = on_raw_consumer
        self.on_log = on_log

        self.hwnd = None
        self.hook = None
        self.thread_id = 0
        self.hook_ok = False
        self.raw_ok = False
        self.consumer_ok = False
        self.ready = threading.Event()
        self.device_names: dict[int, str] = {}
        self._wndproc = WNDPROC(self._wndproc_impl)
        self._hook_proc = HOOKPROC(self._hook_impl)

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    def _device_name(self, hdevice: int) -> str:
        if hdevice in self.device_names:
            return self.device_names[hdevice]
        name = _query_device_name(hdevice)
        self.device_names[hdevice] = name
        return name

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                self._read_raw(lparam)
            except Exception as exc:
                self._log("err", "RAW!", f"读取失败: {exc!r}")
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _read_raw(self, lparam) -> None:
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
                name=self._device_name(hdevice) if hdevice else "",
                extra=kb.ExtraInformation,
            )
            self.on_raw_key(event)
        elif raw.header.dwType == RIM_TYPEHID and self.on_raw_consumer is not None:
            hid = RAWHID.from_buffer(buf, sizeof(RAWINPUTHEADER))
            data_off = sizeof(RAWINPUTHEADER) + sizeof(RAWHID)
            avail = max(0, size.value - data_off)
            data_len = min(hid.dwSizeHid * hid.dwCount, avail)
            data = bytes(buf[data_off : data_off + data_len])
            self.on_raw_consumer(self._device_name(hdevice) if hdevice else "", data)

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
                if self.on_hook_key(event):
                    return 1
            except Exception as exc:
                self._log("err", "HOOK!", f"回调异常: {exc!r}")
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    def run(self) -> None:
        self.thread_id = kernel32.GetCurrentThreadId()
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"KbStudioInput_{id(self)}"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls

        if user32.RegisterClassW(byref(wc)):
            self.hwnd = user32.CreateWindowExW(
                0, cls, "kb_input", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None
            )

        # Install WH_KEYBOARD_LL FIRST on this thread's message queue
        self.hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc, None, 0)
        self.hook_ok = bool(self.hook)
        self._log("ok" if self.hook_ok else "err", "HOOK", f"低级键盘钩子安装 -> {self.hook_ok}")

        # Register Raw Input (keyboard + consumer HID) on the same message-only window
        if self.hwnd:
            rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, self.hwnd)
            ctypes.set_last_error(0)
            self.raw_ok = bool(user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE)))
            self._log("ok" if self.raw_ok else "err", "RAW", f"键盘 Raw Input 注册 -> {self.raw_ok}")

            consumer = RAWINPUTDEVICE(0x0C, 0x01, RIDEV_INPUTSINK, self.hwnd)
            ctypes.set_last_error(0)
            self.consumer_ok = bool(
                user32.RegisterRawInputDevices(byref(consumer), 1, sizeof(RAWINPUTDEVICE))
            )
            self._log("ok" if self.consumer_ok else "warn", "RAW", f"Consumer HID 注册 -> {self.consumer_ok}")

        self.ready.set()
        if not (self.hook_ok or self.raw_ok):
            return

        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def stop(self) -> None:
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_QUIT, 0, 0)
        elif self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)


def _key_input(vk: int, up: bool) -> INPUT:
    flags = KEYEVENTF_KEYUP if up else 0
    if vk in _EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = int(user32.MapVirtualKeyW(vk, 0))
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.ki = KEYBDINPUT(
        wVk=vk,
        wScan=scan,
        dwFlags=flags,
        time=0,
        dwExtraInfo=MAGIC,
    )
    return item


def _unicode_input(ch: str, up: bool) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.ki = KEYBDINPUT(
        wVk=0,
        wScan=ord(ch),
        dwFlags=KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0),
        time=0,
        dwExtraInfo=MAGIC,
    )
    return item


def _scan_input(scan: int, up: bool) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.ki = KEYBDINPUT(
        wVk=0,
        wScan=scan,
        dwFlags=KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0),
        time=0,
        dwExtraInfo=MAGIC,
    )
    return item


def _mouse_input(flags: int) -> INPUT:
    item = INPUT()
    item.type = INPUT_MOUSE
    item.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=MAGIC)
    return item


_RICH_TOKEN_RE = re.compile(r"\{(left|right|up|down|enter|tab|backspace)(?:\s+(\d+))?\}", re.IGNORECASE)
_RICH_VK_MAP = {
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "enter": 0x0D,
    "tab": 0x09,
    "backspace": 0x08,
}


class MouseHook(threading.Thread):
    """Lightweight WH_MOUSE_LL hook used only for middle-button app shortcuts (e.g. VS Code)."""

    def __init__(
        self,
        on_mbutton: Callable[[bool], bool],
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        super().__init__(name="mouse-hook", daemon=True)
        self.on_mbutton = on_mbutton
        self.on_log = on_log
        self.ok = False
        self.ready = threading.Event()
        self.thread_id = 0
        self.hook = None
        self._proc = HOOKPROC(self._hook_impl)

    def _hook_impl(self, ncode, wparam, lparam):
        if ncode == HC_ACTION and wparam in (WM_MBUTTONDOWN, WM_MBUTTONUP):
            try:
                if self.on_mbutton(wparam == WM_MBUTTONDOWN):
                    return 1
            except Exception as exc:
                if self.on_log:
                    self.on_log("err", "MOUSE!", f"回调异常: {exc!r}")
        return user32.CallNextHookEx(None, ncode, wparam, lparam)

    def run(self) -> None:
        self.thread_id = kernel32.GetCurrentThreadId()
        self.hook = user32.SetWindowsHookExW(
            WH_MOUSE_LL, self._proc, kernel32.GetModuleHandleW(None), 0
        )
        self.ok = bool(self.hook)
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


_MOD_GROUPS: tuple[tuple[int, ...], ...] = (
    (0xA0, 0xA1),  # LShift, RShift
    (0xA2, 0xA3),  # LCtrl, RCtrl
    (0xA4, 0xA5),  # LAlt, RAlt
    (0x5B, 0x5C),  # LWin, RWin
)
_ALL_MOD_VKS = frozenset(m for grp in _MOD_GROUPS for m in grp)


def _build_chord_sequence(
    action: KeyAction,
    is_down_fn: Callable[[int], bool] = is_vk_down,
) -> list[tuple[int, bool]]:
    """Build (vk, is_up) sequence, temporarily releasing unwanted physically held modifiers."""
    if action.vk in _ALL_MOD_VKS and not action.mods:
        return [(action.vk, False), (action.vk, True)]

    wanted = set(action.mods)
    unwanted_held: list[int] = []
    for grp in _MOD_GROUPS:
        if any(m in wanted for m in grp):
            continue
        for m in grp:
            if is_down_fn(m):
                unwanted_held.append(m)

    need_press: list[int] = [mod for mod in action.mods if not is_down_fn(mod)]

    seq: list[tuple[int, bool]] = []
    # Temporarily release physically held modifiers not part of target chord (e.g. Shift on Shift+Space -> End)
    seq.extend((m, True) for m in unwanted_held)
    seq.extend((m, False) for m in need_press)
    seq.append((action.vk, False))
    seq.append((action.vk, True))
    seq.extend((m, True) for m in reversed(need_press))
    # Restore physically held modifiers so user can keep holding them
    seq.extend((m, False) for m in reversed(unwanted_held))
    return seq


class ActionSender:
    """Dedicated thread for sending synthetic key chords, Unicode text, macros, and mouse clicks."""

    def __init__(self, on_log: Callable[[str, str, str], None] | None = None) -> None:
        self.on_log = on_log
        self.q: queue.Queue[object] = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="sender", daemon=True)
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._started = True
            self.thread.start()

    def submit(self, action: object) -> None:
        self.q.put(action)

    def submit_text(self, text: str) -> None:
        self.q.put(("text", text))

    def submit_rich(self, template: str) -> None:
        self.q.put(("rich", template))

    def submit_backspaces(self, count: int) -> None:
        if count > 0:
            self.q.put(("backspaces", int(count)))

    def submit_scancode(self, scan: int, mods: tuple[int, ...] = ()) -> None:
        self.q.put(("scancode", int(scan), tuple(mods)))

    def submit_sleep_ms(self, ms: int) -> None:
        if ms > 0:
            self.q.put(("sleep_ms", int(ms)))

    def submit_mouse_dblclick(self) -> None:
        self.q.put(("mouse_dblclick",))

    def submit_fn(self, fn: Callable[[], None]) -> None:
        self.q.put(("fn", fn))

    def submit_launch(self, cmdline: str) -> None:
        cmd = cmdline.strip()
        if cmd:
            self.q.put(("launch", cmd))

    def stop(self) -> None:
        if self._started:
            self.q.put(None)
            self.thread.join(timeout=1.0)
            self._started = False

    def _run(self) -> None:
        import time

        while True:
            item = self.q.get()
            if item is None:
                return
            try:
                if isinstance(item, KeyAction):
                    self._send_chord(item)
                elif isinstance(item, tuple) and item:
                    kind = item[0]
                    if kind == "text":
                        self._send_unicode(item[1])
                    elif kind == "rich":
                        self._send_rich(item[1])
                    elif kind == "backspaces":
                        self._send_vk_repeat(0x08, item[1])
                    elif kind == "scancode":
                        self._send_scancode(item[1], item[2])
                    elif kind == "sleep_ms":
                        time.sleep(item[1] / 1000.0)
                    elif kind == "mouse_dblclick":
                        self._send_mouse_dblclick()
                    elif kind == "fn":
                        item[1]()
                    elif kind == "launch":
                        self._launch_program(item[1])
            except Exception as exc:
                if self.on_log:
                    self.on_log("err", "SEND!", f"{item!r}: {exc!r}")

    def _launch_program(self, cmdline: str) -> None:
        flags = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
        try:
            subprocess.Popen(cmdline, creationflags=flags, close_fds=True)
            if self.on_log:
                self.on_log("ok", "LAUNCH", f"启动程序: {cmdline}")
        except OSError:
            # Fallback for .lnk / URLs / shell verbs without explicit .exe
            try:
                os.startfile(cmdline)  # type: ignore[attr-defined]
                if self.on_log:
                    self.on_log("ok", "LAUNCH", f"打开目标: {cmdline}")
            except Exception as exc:
                if self.on_log:
                    self.on_log("err", "LAUNCH!", f"启动失败 {cmdline!r}: {exc}")

    def _send_inputs(self, inputs: list[INPUT]) -> None:
        if not inputs:
            return
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, sizeof(INPUT))

    def _send_chord(self, action: KeyAction) -> None:
        seq = _build_chord_sequence(action, is_vk_down)
        self._send_inputs([_key_input(vk, up) for vk, up in seq])

    def _send_vk_repeat(self, vk: int, count: int) -> None:
        inputs: list[INPUT] = []
        for _ in range(count):
            inputs.append(_key_input(vk, False))
            inputs.append(_key_input(vk, True))
        self._send_inputs(inputs)

    def _send_unicode(self, text: str) -> None:
        inputs: list[INPUT] = []
        for ch in text:
            if ch == "\n":
                inputs.append(_key_input(0x0D, False))
                inputs.append(_key_input(0x0D, True))
            else:
                inputs.append(_unicode_input(ch, False))
                inputs.append(_unicode_input(ch, True))
        self._send_inputs(inputs)

    def _send_rich(self, template: str) -> None:
        pos = 0
        for m in _RICH_TOKEN_RE.finditer(template):
            if m.start() > pos:
                self._send_unicode(template[pos : m.start()])
            vk = _RICH_VK_MAP[m.group(1).lower()]
            cnt = int(m.group(2) or 1)
            self._send_vk_repeat(vk, cnt)
            pos = m.end()
        if pos < len(template):
            self._send_unicode(template[pos:])

    def _send_scancode(self, scan: int, mods: tuple[int, ...]) -> None:
        held = [m for m in mods if not is_vk_down(m)]
        inputs: list[INPUT] = []
        inputs.extend(_key_input(m, False) for m in held)
        inputs.append(_scan_input(scan, False))
        inputs.append(_scan_input(scan, True))
        inputs.extend(_key_input(m, True) for m in reversed(held))
        self._send_inputs(inputs)

    def _send_mouse_dblclick(self) -> None:
        self._send_inputs([
            _mouse_input(MOUSEEVENTF_LEFTDOWN),
            _mouse_input(MOUSEEVENTF_LEFTUP),
            _mouse_input(MOUSEEVENTF_LEFTDOWN),
            _mouse_input(MOUSEEVENTF_LEFTUP),
        ])
