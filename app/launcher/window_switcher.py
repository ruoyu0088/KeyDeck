"""Win32 open-window enumeration and activation for KeyDeck Launcher Window Switcher."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass
from pathlib import Path

from .commander.action_engine import activate_window

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:
    _dwmapi = None

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_DWMWA_CLOAKED = 14
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SKIP_CLASSES = frozenset({"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"})

_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

_u32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
_u32.EnumWindows.restype = wt.BOOL
_u32.IsWindowVisible.argtypes = [wt.HWND]
_u32.IsWindowVisible.restype = wt.BOOL
_u32.IsIconic.argtypes = [wt.HWND]
_u32.IsIconic.restype = wt.BOOL
_u32.GetWindowTextLengthW.argtypes = [wt.HWND]
_u32.GetWindowTextLengthW.restype = ctypes.c_int
_u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_u32.GetWindowTextW.restype = ctypes.c_int
_u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_u32.GetClassNameW.restype = ctypes.c_int
_u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
_u32.GetWindowLongW.restype = ctypes.c_long
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_u32.GetWindowThreadProcessId.restype = wt.DWORD
_u32.GetWindow.argtypes = [wt.HWND, wt.UINT]
_u32.GetWindow.restype = wt.HWND

_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.OpenProcess.restype = wt.HANDLE
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.CloseHandle.restype = wt.BOOL
_k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
_k32.QueryFullProcessImageNameW.restype = wt.BOOL


@dataclass
class OpenWindowInfo:
    hwnd: int
    pid: int
    title: str
    process: str
    exe_path: str
    is_minimized: bool = False


def _is_cloaked(hwnd: int) -> bool:
    if _dwmapi is None:
        return False
    cloaked = wt.DWORD(0)
    try:
        hr = _dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd),
            wt.DWORD(_DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _get_process_path(pid: int) -> str:
    h = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        sz = wt.DWORD(len(buf))
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return buf.value
        return ""
    finally:
        _k32.CloseHandle(h)


def list_open_windows(*, exclude_pid: int = 0) -> list[OpenWindowInfo]:
    """Enumerate visible, non-cloaked top-level user windows in Z-order (most recent first)."""
    out: list[OpenWindowInfo] = []
    pid_cache: dict[int, str] = {}
    cls_buf = ctypes.create_unicode_buffer(128)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not _u32.IsWindowVisible(hwnd):
            return True
        ex = _u32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        if (ex & _WS_EX_TOOLWINDOW) and not (ex & _WS_EX_APPWINDOW):
            return True
        # Skip owned popups unless explicitly marked as AppWindow
        if _u32.GetWindow(hwnd, 4) and not (ex & _WS_EX_APPWINDOW):  # GW_OWNER = 4
            return True

        tlen = _u32.GetWindowTextLengthW(hwnd)
        if tlen <= 0:
            return True
        tbuf = ctypes.create_unicode_buffer(tlen + 1)
        _u32.GetWindowTextW(hwnd, tbuf, tlen + 1)
        title = tbuf.value.strip()
        if not title:
            return True

        _u32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
        if cls_buf.value in _SKIP_CLASSES:
            return True
        if _is_cloaked(hwnd):
            return True

        pid = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_val = int(pid.value)
        if exclude_pid and pid_val == exclude_pid:
            return True

        exe_path = pid_cache.get(pid_val)
        if exe_path is None:
            exe_path = _get_process_path(pid_val)
            pid_cache[pid_val] = exe_path
        proc = Path(exe_path).name if exe_path else ""

        out.append(
            OpenWindowInfo(
                hwnd=int(hwnd),
                pid=pid_val,
                title=title,
                process=proc,
                exe_path=exe_path,
                is_minimized=bool(_u32.IsIconic(hwnd)),
            )
        )
        return True

    cb_ref = _WNDENUMPROC(_cb)
    _u32.EnumWindows(cb_ref, 0)
    return out


def activate_switched_window(hwnd: int) -> bool:
    """Restore (if minimized) and bring *hwnd* to the foreground."""
    if not hwnd:
        return False
    return bool(activate_window(int(hwnd)))
