"""Device-aware keyboard remapper (pure Python, no driver).

The trick
---------
Windows gives us two different views of a key:

  * WH_KEYBOARD_LL can *block* a key, but cannot tell which keyboard sent it.
  * Raw Input (WM_INPUT) can tell which keyboard sent it, but arrives after the
    key has already been delivered to the foreground application.

Waiting inside the hook for Raw Input does not work: the application receives
the key before Raw Input arrives.  See tools/probe_delayed_console.py.

This program therefore uses a *sticky device mode*:

  1. Raw Input continuously reports which device sent the last key.
  2. The first key from the remote only switches the mode; that one key leaks.
  3. While the mode is "remote", configured keys are swallowed and replaced.
  4. Key-up is allowed through, so Raw Input can still see the device even when
     the key-down was swallowed.  A key from the normal keyboard switches the
     mode back.  A timeout is a fallback if a key-up is not reported.

No driver, no GUI, no third-party packages.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import importlib
import json
import queue
import sys
import threading
import time
from ctypes import POINTER, byref, sizeof
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------------------------------------------------------------------
# Win32 constants
# ---------------------------------------------------------------------------

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
WH_KEYBOARD_LL = 13
HC_ACTION = 0
LLKHF_INJECTED = 0x10
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
HWND_MESSAGE = -3
RIM_TYPEKEYBOARD = 1
RIM_TYPEHID = 2
RIDI_DEVICENAME = 0x20000007
# Media keys arrive at WH_KEYBOARD_LL as injected VKs (Windows translates the
# HID consumer report first), so they need an explicit exception below.
MEDIA_VKS = frozenset(range(0xAD, 0xB8))
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
ERROR_ALREADY_EXISTS = 183
MAGIC = 0x4B424D50  # "KBMP", marks our own synthetic input

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

VK_LCONTROL = 0xA2
VK_LSHIFT = 0xA0
VK_LMENU = 0xA4
VK_LWIN = 0x5B

# ---------------------------------------------------------------------------
# Key-name parsing
# ---------------------------------------------------------------------------

MODIFIERS: dict[str, int] = {
    "ctrl": VK_LCONTROL,
    "control": VK_LCONTROL,
    "lctrl": VK_LCONTROL,
    "rctrl": 0xA3,
    "shift": VK_LSHIFT,
    "lshift": VK_LSHIFT,
    "rshift": 0xA1,
    "alt": VK_LMENU,
    "lalt": VK_LMENU,
    "ralt": 0xA5,
    "win": VK_LWIN,
    "lwin": VK_LWIN,
    "rwin": 0x5C,
    "cmd": VK_LWIN,
}

KEY_NAMES: dict[str, int] = {
    "backspace": 0x08,
    "back": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": VK_LSHIFT,
    "ctrl": VK_LCONTROL,
    "control": VK_LCONTROL,
    "alt": VK_LMENU,
    "menu": VK_LMENU,
    "pause": 0x13,
    "capslock": 0x14,
    "caps": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "page_up": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "page_down": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": VK_LWIN,
    "lwin": VK_LWIN,
    "rwin": 0x5C,
    "apps": 0x5D,
    "appkey": 0x5D,
    "applications": 0x5D,
    "contextmenu": 0x5D,
    "sleep": 0x5F,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "scroll": 0x91,
    "multiply": 0x6A,
    "add": 0x6B,
    "separator": 0x6C,
    "subtract": 0x6D,
    "decimal": 0x6E,
    "divide": 0x6F,
    "backtick": 0xC0,
    "grave": 0xC0,
    "semicolon": 0xBA,
    "equals": 0xBB,
    "comma": 0xBC,
    "minus": 0xBD,
    "period": 0xBE,
    "slash": 0xBF,
    "lbracket": 0xDB,
    "backslash": 0xDC,
    "rbracket": 0xDD,
    "quote": 0xDE,
}
for _c in "abcdefghijklmnopqrstuvwxyz":
    KEY_NAMES[_c] = ord(_c.upper())
for _d in "0123456789":
    KEY_NAMES[_d] = ord(_d)
for _i in range(1, 25):
    KEY_NAMES[f"f{_i}"] = 0x70 + _i - 1
for _i in range(10):
    KEY_NAMES[f"num{_i}"] = 0x60 + _i
    KEY_NAMES[f"numpad{_i}"] = 0x60 + _i
KEY_NAMES.update(
    {
        "+": 0x6B,
        "-": 0x6D,
        "*": 0x6A,
        "/": 0x6F,
        ".": 0x6E,
        # Multimedia / browser keys.  Windows may synthesize these VKs from a
        # HID consumer report; such events reach WH_KEYBOARD_LL with
        # LLKHF_INJECTED set, which on_key() explicitly allows for MEDIA_VKS.
        "volume_mute": 0xAD,
        "mute": 0xAD,
        "volume_down": 0xAE,
        "volumedown": 0xAE,
        "voldown": 0xAE,
        "volume_up": 0xAF,
        "volumeup": 0xAF,
        "volup": 0xAF,
        "media_next": 0xB0,
        "nexttrack": 0xB0,
        "media_prev": 0xB1,
        "prevtrack": 0xB1,
        "media_stop": 0xB2,
        "media_play_pause": 0xB3,
        "playpause": 0xB3,
        "media_play": 0xB3,
        "play": 0xB3,
        "launch_mail": 0xB4,
        "launch_media": 0xB5,
        "launch_app1": 0xB6,
        "launch_app2": 0xB7,
        "browser_back": 0xA6,
        "browser_forward": 0xA7,
        "browser_refresh": 0xA8,
        "browser_stop": 0xA9,
        "browser_search": 0xAA,
        "browser_favorites": 0xAB,
        "browser_home": 0xAC,
    }
)

# Canonical name for a VK, for KeyContext.name.  The first alias inserted above
# wins; a few names are overridden to the spelling the config uses.
VK_TO_NAME: dict[int, str] = {}
for _name, _vk in KEY_NAMES.items():
    VK_TO_NAME.setdefault(_vk, _name)
VK_TO_NAME[0x5D] = "appkey"


def key_name(vk: int) -> str:
    return VK_TO_NAME.get(vk, f"0x{vk:02X}")


# Consumer-control usages are not virtual-key codes.  K2's OK button is HID
# consumer usage 0x41 ("Menu Pick") and its Voice button is 0xCF ("Voice
# Command"); Windows does not turn them into keyboard VKs, so they must be
# mapped from the HID report instead.
CONSUMER_NAMES: dict[str, int] = {
    "ok": 0x41,
    "menu_pick": 0x41,
    "menupick": 0x41,
    "select": 0x41,
    "voice": 0xCF,
    "voice_command": 0xCF,
    "voicecommand": 0xCF,
}


def parse_consumer_key(token: str) -> int:
    t = token.strip().lower()
    if not t:
        raise ConfigError("empty consumer usage")
    if t in CONSUMER_NAMES:
        return CONSUMER_NAMES[t]
    try:
        value = int(t, 16) if t.startswith("0x") else int(t, 10)
    except ValueError as exc:
        raise ConfigError(f"unknown consumer usage: {token!r}") from exc
    if 0 < value <= 0xFFFF:
        return value
    raise ConfigError(f"consumer usage out of range: {token!r}")


def consumer_usage(data: bytes) -> int:
    """Decode a one-usage consumer report.

    Reports observed from K2 are ``03 41 00``: report id 03, then a little-
    endian 16-bit usage.  Two-byte reports without a report id are accepted too.
    """
    if len(data) >= 3:
        return data[1] | (data[2] << 8)
    if len(data) == 2:
        return data[0] | (data[1] << 8)
    if len(data) == 1:
        return data[0]
    return 0


def consumer_usage_name(usage: int) -> str:
    return {0x41: "ok", 0xCF: "voice"}.get(usage, f"0x{usage:04X}")


class ConfigError(ValueError):
    pass


def parse_key(token: str) -> int:
    t = token.strip().lower()
    if not t:
        raise ConfigError("empty key name")
    if t in KEY_NAMES:
        return KEY_NAMES[t]
    if t.startswith("0x"):
        try:
            value = int(t, 16)
        except ValueError as exc:
            raise ConfigError(f"bad hex key {token!r}") from exc
        if 0 < value <= 0xFE:
            return value
        raise ConfigError(f"key out of range: {token!r}")
    if len(t) == 1:
        return ord(t.upper())
    raise ConfigError(f"unknown key name: {token!r}")


def parse_action(spec: str, base_dir: Path | None = None) -> "Action":
    """Parse an action string.

    Special values:
      none / block     -> swallow the physical key, send nothing
      self / pass      -> let the physical key through unchanged
      py:module.func   -> call a Python function for every key-down
    """
    raw = spec.strip()
    if not raw:
        raise ConfigError("empty action")
    low = raw.lower()
    if low in {"none", "block", "nothing", "null"}:
        return NoAction()
    if low in {"self", "same", "pass", "passthrough"}:
        return SelfAction()
    if low.startswith("py:"):
        return _load_python_action(raw[3:].strip(), base_dir)
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ConfigError(f"bad action: {spec!r}")
    mods: list[int] = []
    for p in parts[:-1]:
        vk = MODIFIERS.get(p.lower())
        if vk is None:
            raise ConfigError(
                f"unknown modifier {p!r} in {spec!r}; use ctrl/shift/alt/win"
            )
        if vk not in mods:
            mods.append(vk)
    key = parse_key(parts[-1])
    if key in mods:
        raise ConfigError(f"action {spec!r} uses its key as a modifier")
    return KeyAction(vk=key, mods=tuple(mods), label=raw)


def _load_python_action(spec: str, base_dir: Path | None) -> "PythonAction":
    """Resolve ``module.function`` (or ``module:function``) from the config dir.

    Config files are executable trusted input: importing a handler runs Python
    code.  Keep this in mind when sharing a config with someone else.
    """
    if not spec:
        raise ConfigError("py: action needs module.function")
    if ":" in spec:
        module_name, func_name = spec.rsplit(":", 1)
    elif "." in spec:
        module_name, func_name = spec.rsplit(".", 1)
    else:
        raise ConfigError(
            f"bad Python action {spec!r}; use py:module.function"
        )
    module_name = module_name.strip()
    func_name = func_name.strip()
    if not module_name or not func_name:
        raise ConfigError(f"bad Python action {spec!r}")

    if base_dir is not None:
        base = str(base_dir)
        if base not in sys.path:
            sys.path.insert(0, base)
    importlib.invalidate_caches()
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise ConfigError(
            f"cannot import Python handler module {module_name!r}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ConfigError(
            f"Python handler {module_name}.{func_name} not found or not callable"
        )
    return PythonAction(func=func, label=f"py:{module_name}.{func_name}")


@dataclass(frozen=True)
class KeyAction:
    vk: int
    mods: tuple[int, ...]
    label: str


@dataclass(frozen=True)
class NoAction:
    """Swallow the physical key and send nothing."""

    label: str = "none"


@dataclass(frozen=True)
class SelfAction:
    """Let the physical key through unchanged."""

    label: str = "self"


@dataclass(frozen=True)
class PythonAction:
    """Call a user function to decide what to send for this key-down."""

    func: Callable[..., Any]
    label: str


Action = KeyAction | NoAction | SelfAction | PythonAction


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


@dataclass(frozen=True)
class WindowInfo:
    """The foreground window at the moment a key was pressed."""

    hwnd: int
    title: str
    class_name: str
    pid: int
    process: str


@dataclass(frozen=True)
class KeyContext:
    """Passed to a ``py:module.function`` handler.

    ``name`` is the canonical key name from ``VK_TO_NAME`` (for example
    ``"1"``, ``"browser_back"``, ``"appkey"``).  For a handler reached through
    ``consumer_mappings`` it is the consumer name (for example ``"ok"``) and
    ``vk`` is 0.  ``device`` is the last device Raw Input reported; in sticky
    mode it is the best available guess, not a per-event guarantee.
    ``foreground`` is captured immediately before the handler runs.
    """

    vk: int
    name: str
    scan: int
    device: str
    remote: bool
    foreground: WindowInfo


def foreground_info() -> WindowInfo:
    """Read the current foreground window without third-party packages."""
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
        handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED
        if handle:
            try:
                path_buf = ctypes.create_unicode_buffer(1024)
                size = wt.DWORD(len(path_buf))
                if kernel32.QueryFullProcessImageNameW(
                    handle, 0, path_buf, byref(size)
                ):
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


# ---------------------------------------------------------------------------
# Win32 structures
# ---------------------------------------------------------------------------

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
    # Variable-length payload follows this header; read it by offset.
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


# ---------------------------------------------------------------------------
# Win32 prototypes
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
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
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

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_T0 = time.perf_counter_ns()
_log_lock = threading.Lock()
_VERBOSE = False


def set_verbose(on: bool) -> None:
    """Enable or disable per-key diagnostic logging."""
    global _VERBOSE
    _VERBOSE = bool(on)


def log(source: str, msg: str, verbose: bool = False) -> None:
    """Print a log line.

    ``verbose=True`` lines are swallowed unless ``--verbose`` was passed on the
    command line.  Startup, status and error lines always print.
    """
    if verbose and not _VERBOSE:
        return
    ms = (time.perf_counter_ns() - _T0) / 1_000_000
    with _log_lock:
        print(f"{ms:9.3f} ms  {source:<6} {msg}", flush=True)


def vlog(source: str, msg: str) -> None:
    """Per-key diagnostic log line; suppressed unless --verbose."""
    log(source, msg, verbose=True)


# ---------------------------------------------------------------------------
# Raw Input listener
# ---------------------------------------------------------------------------

class RawListener(threading.Thread):
    def __init__(self, on_key, on_consumer=None) -> None:
        super().__init__(name="raw-input", daemon=True)
        self.on_key = on_key
        self.on_consumer = on_consumer
        self.hwnd = None
        self.ok = False
        self.ready = threading.Event()
        self.device_names: dict[int, str] = {}
        self._wndproc = WNDPROC(self._wndproc_impl)

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                self._read(lparam)
            except Exception as exc:  # never let an exception escape a callback
                log("RAW!", f"read failed: {exc!r}")
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def device_name(self, hdevice: int) -> str:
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
        user32.GetRawInputData(
            lparam, RID_INPUT, None, byref(size), sizeof(RAWINPUTHEADER)
        )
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
            try:
                self.on_key(event)
            except Exception as exc:
                log("RAW!", f"key callback failed: {exc!r}")
                return
        elif raw.header.dwType == RIM_TYPEHID and self.on_consumer is not None:
            hid = RAWHID.from_buffer(buf, sizeof(RAWINPUTHEADER))
            data_off = sizeof(RAWINPUTHEADER) + sizeof(RAWHID)
            avail = max(0, size.value - data_off)
            data_len = min(hid.dwSizeHid * hid.dwCount, avail)
            data = bytes(buf[data_off:data_off + data_len])
            try:
                self.on_consumer(
                    self.device_name(hdevice) if hdevice else "",
                    data,
                )
            except Exception as exc:
                log("RAW!", f"consumer callback failed: {exc!r}")

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"KbRemapRaw_{id(self)}"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls
        if not user32.RegisterClassW(byref(wc)):
            log("RAW", f"RegisterClassW failed err={ctypes.get_last_error()}")
            self.ready.set()
            return
        self.hwnd = user32.CreateWindowExW(
            0, cls, "raw", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None
        )
        if not self.hwnd:
            log("RAW", f"CreateWindowExW failed err={ctypes.get_last_error()}")
            self.ready.set()
            return
        rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, self.hwnd)
        ctypes.set_last_error(0)
        self.ok = bool(
            user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE))
        )
        err = 0 if self.ok else ctypes.get_last_error()
        log("RAW", f"keyboard register -> {self.ok} err={err}")

        consumer = RAWINPUTDEVICE(0x0C, 0x01, RIDEV_INPUTSINK, self.hwnd)
        ctypes.set_last_error(0)
        consumer_ok = bool(
            user32.RegisterRawInputDevices(
                byref(consumer), 1, sizeof(RAWINPUTDEVICE)
            )
        )
        err = 0 if consumer_ok else ctypes.get_last_error()
        log(
            "RAW",
            f"consumer register -> {consumer_ok} err={err}",
        )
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


def list_raw_keyboards() -> list[tuple[int, str]]:
    count = wt.UINT(0)
    if user32.GetRawInputDeviceList(
        None, byref(count), sizeof(RAWINPUTDEVICELIST)
    ) == 0xFFFFFFFF:
        return []
    devices = (RAWINPUTDEVICELIST * count.value)()
    if user32.GetRawInputDeviceList(
        devices, byref(count), sizeof(RAWINPUTDEVICELIST)
    ) == 0xFFFFFFFF:
        return []
    helper = RawListener(lambda e: None)
    result: list[tuple[int, str]] = []
    for i in range(count.value):
        if devices[i].dwType != RIM_TYPEKEYBOARD:
            continue
        h = int(devices[i].hDevice or 0)
        if h:
            result.append((h, helper.device_name(h)))
    return result


# ---------------------------------------------------------------------------
# Keyboard hook
# ---------------------------------------------------------------------------

class KeyboardHook(threading.Thread):
    def __init__(self, on_key) -> None:
        super().__init__(name="keyboard-hook", daemon=True)
        self.on_key = on_key
        self.ok = False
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
        self.ok = bool(self.hook)
        log("HOOK", f"install -> {self.ok} err={ctypes.get_last_error()}")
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


# ---------------------------------------------------------------------------
# Sending replacement keys
# ---------------------------------------------------------------------------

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
    def __init__(self) -> None:
        self.q: queue.Queue[KeyAction | None] = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="sender", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def submit(self, action: KeyAction) -> None:
        self.q.put(action)

    def stop(self) -> None:
        self.q.put(None)
        self.thread.join(timeout=1)

    def _run(self) -> None:
        while True:
            action = self.q.get()
            if action is None:
                return
            try:
                self._send(action)
            except Exception as exc:
                log("SEND!", f"{action.label}: {exc!r}")

    def _send(self, action: KeyAction) -> None:
        # Do not release modifiers the user is already physically holding.
        held: list[int] = []
        for mod in action.mods:
            if not (user32.GetAsyncKeyState(mod) & 0x8000):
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
        if sent != len(seq):
            log(
                "SEND!",
                f"{action.label}: SendInput {sent}/{len(seq)} err={ctypes.get_last_error()}",
            )
        else:
            vlog("SEND", f"{action.label} (vk=0x{action.vk:02X})")


# ---------------------------------------------------------------------------
# Sticky device mode
# ---------------------------------------------------------------------------

class StickyMode:
    def __init__(self, remote_matches: tuple[str, ...], timeout: float) -> None:
        self.remote_matches = tuple(m.casefold() for m in remote_matches)
        self.timeout = timeout
        self._lock = threading.RLock()
        self._remote = False
        self._deadline = 0.0

    def name_is_remote(self, name: str) -> bool:
        folded = name.casefold()
        return any(m in folded for m in self.remote_matches)

    def note_raw(self, event: RawKey) -> str | None:
        if not event.hdevice or event.extra == MAGIC:
            return None
        with self._lock:
            old = self._remote
            if self.name_is_remote(event.name):
                self._remote = True
                self._deadline = (
                    time.monotonic() + self.timeout if self.timeout else 0.0
                )
            else:
                self._remote = False
            if old != self._remote:
                return "remote" if self._remote else "local"
        return None

    def note_consumer(self, name: str, data: bytes) -> str | None:
        """A consumer-control report from the remote also enters remote mode.

        Media keys never appear as keyboard Raw Input (hDevice is 0), so this is
        the only device signal for them.  Only non-zero payloads count; release
        reports are all zero and must not extend the mode forever.
        """
        if not data or not any(data[1:]):
            return None
        if not self.name_is_remote(name):
            return None
        with self._lock:
            old = self._remote
            self._remote = True
            self._deadline = (
                time.monotonic() + self.timeout if self.timeout else 0.0
            )
            return "remote" if not old else None

    def is_remote(self) -> bool:
        with self._lock:
            if self._remote and self.timeout and time.monotonic() > self._deadline:
                self._remote = False
            return self._remote

    def reset(self) -> None:
        with self._lock:
            self._remote = False


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class Config:
    remote_match: tuple[str, ...]
    mappings: dict[int, Action]
    timeout: float = 5.0
    suppress_unmapped: bool = False
    ignore_repeat: bool = True
    log_keys: bool = True
    default_action: Action | None = None
    media_action: Action | None = None
    consumer_mappings: dict[int, Action] = field(default_factory=dict)

    def action_for(self, vk: int) -> Action | None:
        """Explicit mapping first, then the media/default fallbacks."""
        action = self.mappings.get(vk)
        if action is not None:
            return action
        if vk in MEDIA_VKS and self.media_action is not None:
            return self.media_action
        return self.default_action

    def action_for_consumer(self, usage: int) -> Action | None:
        return self.consumer_mappings.get(usage)

    @classmethod
    def load(cls, path: Path) -> "Config":
        try:
            data: Any = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigError(f"config not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ConfigError(f"invalid JSON in {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError("config root must be a JSON object")

        remote = data.get("remote_match", data.get("remote", []))
        if isinstance(remote, str):
            remote = [remote]
        if not isinstance(remote, list) or not remote:
            raise ConfigError("remote_match must be a non-empty string or list")
        remote_match = tuple(str(x).strip() for x in remote if str(x).strip())
        if not remote_match:
            raise ConfigError("remote_match is empty")

        raw_mappings = data.get("mappings")
        if not isinstance(raw_mappings, dict) or not raw_mappings:
            raise ConfigError("mappings must be a non-empty object")
        mappings: dict[int, Action] = {}
        for source, target in raw_mappings.items():
            if not isinstance(target, str):
                raise ConfigError(f"mapping {source!r}: target must be a string")
            vk = parse_key(str(source))
            if vk in mappings:
                raise ConfigError(f"duplicate source key: {source!r}")
            mappings[vk] = parse_action(target, base_dir=path.parent)

        raw_consumer = data.get("consumer_mappings", {})
        if raw_consumer is None:
            raw_consumer = {}
        if not isinstance(raw_consumer, dict):
            raise ConfigError("consumer_mappings must be an object")
        consumer_mappings: dict[int, Action] = {}
        for source, target in raw_consumer.items():
            if not isinstance(target, str):
                raise ConfigError(
                    f"consumer mapping {source!r}: target must be a string"
                )
            usage = parse_consumer_key(str(source))
            if usage in consumer_mappings:
                raise ConfigError(f"duplicate consumer usage: {source!r}")
            consumer_mappings[usage] = parse_action(target, base_dir=path.parent)

        def optional_action(key: str) -> Action | None:
            value = data.get(key)
            if value is None:
                return None
            if not isinstance(value, str):
                raise ConfigError(f"{key} must be a string")
            return parse_action(value, base_dir=path.parent)

        try:
            timeout = float(data.get("mode_timeout_sec", 5.0))
        except (TypeError, ValueError) as exc:
            raise ConfigError("mode_timeout_sec must be a number") from exc
        if timeout < 0:
            raise ConfigError("mode_timeout_sec must be >= 0")
        return cls(
            remote_match=remote_match,
            mappings=mappings,
            timeout=timeout,
            suppress_unmapped=bool(data.get("suppress_unmapped", False)),
            ignore_repeat=bool(data.get("ignore_repeat", True)),
            log_keys=bool(data.get("log_keys", True)),
            default_action=optional_action("default_action"),
            media_action=optional_action("media_action"),
            consumer_mappings=consumer_mappings,
        )


# ---------------------------------------------------------------------------
# Remap engine
# ---------------------------------------------------------------------------

def _parse_handler_action(text: str) -> Action:
    """Parse a handler result without allowing recursive ``py:`` actions."""
    if text.strip().lower().startswith("py:"):
        raise ConfigError("a Python handler cannot return another py: action")
    return parse_action(text)


def coerce_handler_result(result: Any) -> list[Action]:
    """Normalize what a Python handler returned into a list of actions.

    Accepted: None/"" (block, send nothing), an action string, a KeyAction /
    NoAction / SelfAction, or a list/tuple of those.  Nested py: actions are
    rejected so a handler cannot recurse into another handler.
    """
    if result is None:
        return []
    if isinstance(result, str):
        text = result.strip()
        return [_parse_handler_action(text)] if text else []
    if isinstance(result, (KeyAction, NoAction, SelfAction)):
        return [result]
    if isinstance(result, (list, tuple)):
        actions: list[Action] = []
        for item in result:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    actions.append(_parse_handler_action(text))
            elif isinstance(item, (KeyAction, NoAction, SelfAction)):
                actions.append(item)
            else:
                raise ConfigError(
                    f"handler returned unsupported item {item!r}"
                )
        return actions
    raise ConfigError(
        f"handler returned unsupported type {type(result).__name__}"
    )


class RemapEngine:
    def __init__(
        self,
        config: Config,
        sender: ActionSender,
        foreground_provider: Callable[[], WindowInfo] | None = None,
    ) -> None:
        self.config = config
        self.sender = sender
        self.mode = StickyMode(config.remote_match, config.timeout)
        self.blocked_down: set[int] = set()
        self.consumer_down: set[tuple[str, int]] = set()
        self.foreground_provider = foreground_provider or foreground_info
        self.last_device = ""

    def on_raw(self, event: RawKey) -> None:
        if event.hdevice and event.extra != MAGIC:
            self.last_device = event.name
            vlog(
                "RAW",
                f"{'DOWN' if event.down else 'UP  '} vk=0x{event.vk:02X} "
                f"scan=0x{event.scan:02X} dev={event.name}",
            )
            change = self.mode.note_raw(event)
            if change:
                if change == "local":
                    # A key-up may have been lost; don't leave a key stuck in
                    # blocked_down and then swallow its next real press.
                    self.blocked_down.clear()
                vlog("MODE", f"-> {change} (from raw device)")
        else:
            # Synthetic keys have hDevice == 0; nothing to learn from them.
            self.mode.note_raw(event)

    def on_consumer(self, name: str, data: bytes) -> None:
        if name:
            self.last_device = name
        usage = consumer_usage(data)
        vlog(
            "CONSUMER",
            f"data={data.hex(' ')} usage=0x{usage:04X} "
            f"({consumer_usage_name(usage)}) dev={name}",
        )
        change = self.mode.note_consumer(name, data)
        if change:
            vlog("MODE", f"-> {change} (from consumer device)")

        if not usage:
            owner = name.casefold()
            self.consumer_down = {
                item for item in self.consumer_down if item[0] != owner
            }
            return
        consumer_key = (name.casefold(), usage)
        if consumer_key in self.consumer_down:
            return
        self.consumer_down.add(consumer_key)
        if not self.mode.is_remote():
            return

        action = self.config.action_for_consumer(usage)
        if action is None:
            return
        # Fake HookKey: consumer buttons have no VK.  The name override gives
        # Python handlers ctx.name == "ok" and keeps logs readable.
        event = HookKey(vk=0, scan=0, flags=0, down=True, extra=0)
        self._apply_action(event, action, consumer_usage_name(usage))

    def _context(self, event: HookKey, name_override: str | None = None) -> KeyContext:
        return KeyContext(
            vk=event.vk,
            name=name_override or key_name(event.vk),
            scan=event.scan,
            device=self.last_device,
            remote=self.mode.is_remote(),
            foreground=self.foreground_provider(),
        )

    def _call_python(
        self,
        action: PythonAction,
        event: HookKey,
        name_override: str | None = None,
    ) -> list[Action] | None:
        """Return actions, or None on handler failure (fail-open)."""
        try:
            ctx = self._context(event, name_override)
            started = time.perf_counter()
            raw_result = action.func(ctx)
            elapsed_ms = (time.perf_counter() - started) * 1000
            if elapsed_ms > 50:
                vlog("PY", f"{action.label} slow: {elapsed_ms:.1f} ms")
            return coerce_handler_result(raw_result)
        except Exception as exc:
            log(
                "PY!",
                f"{action.label} failed: {type(exc).__name__}: {exc}",
            )
            return None

    def _apply_action(
        self,
        event: HookKey,
        action: Action,
        name_override: str | None = None,
    ) -> bool:
        label = name_override or f"vk=0x{event.vk:02X}"
        if isinstance(action, SelfAction):
            vlog("PASS", f"{label} self")
            return False

        if isinstance(action, NoAction):
            if event.vk:
                self.blocked_down.add(event.vk)
            vlog("BLOCK", f"{label} -> none")
            return True

        if isinstance(action, PythonAction):
            actions = self._call_python(action, event, name_override)
            if actions is None:
                # A broken handler must not make the keyboard unusable.
                self.blocked_down.discard(event.vk)
                vlog("PASS", f"{label} handler failed, fail-open")
                return False
            if not actions:
                actions = [NoAction()]
            if any(isinstance(a, SelfAction) for a in actions):
                if len(actions) != 1:
                    log(
                        "PY!",
                        f"{action.label}: 'self' cannot be mixed with other actions",
                    )
                    self.blocked_down.discard(event.vk)
                    return False
                vlog("PASS", f"{label} self (python)")
                return False
            if any(isinstance(a, PythonAction) for a in actions):
                log("PY!", f"{action.label}: nested py: action is not allowed")
                self.blocked_down.discard(event.vk)
                return False
            if event.vk:
                self.blocked_down.add(event.vk)
            for item in actions:
                if isinstance(item, NoAction):
                    vlog("BLOCK", f"{label} -> none (python)")
                elif isinstance(item, KeyAction):
                    vlog(
                        "REMAP",
                        f"{label} -> {item.label} (python)",
                    )
                    self.sender.submit(item)
                else:
                    log("PY!", f"{action.label}: unsupported action {item!r}")
            return True

        if isinstance(action, KeyAction):
            if event.vk:
                self.blocked_down.add(event.vk)
            vlog(
                "REMAP",
                f"{label} -> {action.label} (swallow down)",
            )
            self.sender.submit(action)
            return True

        log("PY!", f"unsupported action type {type(action).__name__}")
        return False

    def on_key(self, event: HookKey) -> bool:
        # Our own synthesized input must never be remapped again.
        if event.extra == MAGIC:
            return False
        # Media keys are injected by Windows after it decodes the HID consumer
        # report.  They are still physical user input for our purposes.
        if event.injected and event.vk not in MEDIA_VKS:
            return False

        if event.down:
            if not self.mode.is_remote() and self.blocked_down:
                # Mode timed out; discard stale key-down bookkeeping.
                self.blocked_down.clear()
            if self.mode.is_remote():
                action = self.config.action_for(event.vk)
                if action is not None:
                    if (
                        self.config.ignore_repeat
                        and event.vk in self.blocked_down
                    ):
                        return True
                    return self._apply_action(event, action)
                if self.config.suppress_unmapped:
                    self.blocked_down.add(event.vk)
                    if self.config.log_keys:
                        vlog("BLOCK", f"vk=0x{event.vk:02X} (unmapped remote key)")
                        return True
            vlog(
                "HOOK",
                f"pass DOWN vk=0x{event.vk:02X} "
                f"mode={'remote' if self.mode.is_remote() else 'local'}",
            )
            return False

        # Media keys have no keyboard Raw Input device to learn from, so their
        # key-up can simply be swallowed as well.  Normal keys must pass their
        # key-up through: that is how Raw Input learns the device after we
        # swallowed the key-down, and how sticky mode switches back.
        if event.vk in MEDIA_VKS and event.vk in self.blocked_down:
            self.blocked_down.discard(event.vk)
            vlog("HOOK", f"swallow UP vk=0x{event.vk:02X} (media)")
            return True
        if event.vk in self.blocked_down:
            self.blocked_down.discard(event.vk)
            vlog("HOOK", f"pass UP   vk=0x{event.vk:02X} (for Raw Input)")
        else:
            vlog("HOOK", f"pass UP   vk=0x{event.vk:02X}")
        return False

    def reset(self) -> None:
        self.mode.reset()
        self.blocked_down.clear()


# ---------------------------------------------------------------------------
# Single instance / privilege helpers
# ---------------------------------------------------------------------------

def acquire_single_instance(name: str = "Local\\KeyboardRemapper") -> int | None:
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _print_devices() -> None:
    devices = list_raw_keyboards()
    if not devices:
        print("No Raw Input keyboard devices found.")
        return
    for handle, name in devices:
        print(f"0x{handle:08X}  {name}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Device-aware keyboard remapper")
    parser.add_argument(
        "--config",
        default=str(Path(__file__).with_name("config.json")),
        help="JSON config path (default: config.json next to this script)",
    )
    parser.add_argument(
        "--duration", type=float, default=0.0,
        help="run for N seconds, then exit (0 = interactive console)",
    )
    parser.add_argument(
        "--list-devices", action="store_true",
        help="print Raw Input keyboard device paths and exit",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="print a diagnostic line for every key event (default: quiet)",
    )
    args = parser.parse_args()

    if args.list_devices:
        _print_devices()
        return 0

    try:
        config = Config.load(Path(args.config).expanduser().resolve())
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    set_verbose(args.verbose)

    if not is_admin():
        log("MAIN", "warning: not elevated; elevated foreground windows will bypass the hook")

    mutex = acquire_single_instance()
    if mutex is None:
        log("MAIN", "another instance is already running")
        return 2

    sender = ActionSender()
    sender.start()
    engine = RemapEngine(config, sender)
    raw = RawListener(engine.on_raw, engine.on_consumer)
    hook = KeyboardHook(engine.on_key)

    raw.start()
    raw.ready.wait(3)
    hook.start()
    hook.ready.wait(3)
    time.sleep(0.3)

    if not raw.ok or not hook.ok:
        log("MAIN", "startup failed (raw input or hook)")
        hook.stop()
        raw.stop()
        sender.stop()
        kernel32.CloseHandle(mutex)
        return 3

    log("MAIN", f"remote match: {', '.join(config.remote_match)}")
    if config.default_action is not None:
        log("MAIN", f"default action -> {config.default_action.label}")
    if config.media_action is not None:
        log("MAIN", f"media action   -> {config.media_action.label}")
    for usage, action in sorted(config.consumer_mappings.items()):
        log(
            "MAIN",
            f"consumer 0x{usage:04X} ({consumer_usage_name(usage)}) "
            f"-> {action.label}",
        )
    for vk, action in sorted(config.mappings.items()):
        log("MAIN", f"map 0x{vk:02X} -> {action.label}")
    log("MAIN", "press a remote key once to enter remote mode")
    log("MAIN", "any normal-keyboard key returns to local mode")
    log("MAIN", "commands: r=reset s=status l=list-devices q=quit")

    try:
        if args.duration:
            log("MAIN", f"test window: {args.duration:.0f}s")
            time.sleep(args.duration)
        else:
            for line in sys.stdin:
                cmd = line.strip().lower()
                if cmd in ("q", "quit", "exit"):
                    break
                if cmd in ("r", "reset"):
                    engine.reset()
                    log("MAIN", "mode reset to local")
                elif cmd in ("s", "status"):
                    log(
                        "MAIN",
                        f"mode={'remote' if engine.mode.is_remote() else 'local'}",
                    )
                elif cmd in ("l", "list-devices"):
                    _print_devices()
    except (KeyboardInterrupt, EOFError):
        pass

    hook.stop()
    raw.stop()
    sender.stop()
    kernel32.CloseHandle(mutex)
    log("MAIN", "done")
    return 0


if __name__ == "__main__":
    # Let a handler module do ``from keyboard_remapper import KeyContext`` even
    # when this file is launched as a script (module name __main__).
    sys.modules.setdefault("keyboard_remapper", sys.modules[__name__])
    raise SystemExit(main())
