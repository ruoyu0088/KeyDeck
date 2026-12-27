"""Win32 open-window enumeration and activation for KeyDeck Launcher Window Switcher.

Supports:
- Standard visible top-level windows (Z-order)
- Astur tiling WM multi-workspace windows (reads ``~/.astur/window-state.lst`` so
  windows hidden by Astur on other workspaces are listed with their workspace number
  and restored cleanly on switch)
- Windows Virtual Desktop cloaked windows (``DWM_CLOAKED_SHELL``)
"""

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
_DWM_CLOAKED_SHELL = 2
_SW_SHOW = 5
_SW_RESTORE = 9
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SKIP_CLASSES = frozenset({
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
})

_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

_u32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
_u32.EnumWindows.restype = wt.BOOL
_u32.IsWindow.argtypes = [wt.HWND]
_u32.IsWindow.restype = wt.BOOL
_u32.IsWindowVisible.argtypes = [wt.HWND]
_u32.IsWindowVisible.restype = wt.BOOL
_u32.IsIconic.argtypes = [wt.HWND]
_u32.IsIconic.restype = wt.BOOL
_u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
_u32.ShowWindow.restype = wt.BOOL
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
    workspace: int | None = None  # 1-based workspace number (e.g. Astur), or None


def _cloak_flags(hwnd: int) -> int:
    if _dwmapi is None:
        return 0
    cloaked = wt.DWORD(0)
    try:
        hr = _dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd),
            wt.DWORD(_DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return int(cloaked.value) if hr == 0 else 0
    except Exception:
        return 0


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


def _get_window_title(hwnd: int) -> str:
    tlen = _u32.GetWindowTextLengthW(hwnd)
    if tlen <= 0:
        return ""
    tbuf = ctypes.create_unicode_buffer(tlen + 1)
    _u32.GetWindowTextW(hwnd, tbuf, tlen + 1)
    return tbuf.value.strip()


def read_astur_window_map(state_path: Path | None = None) -> dict[int, tuple[int, int]]:
    """Read Astur's ``window-state.lst`` -> ``{hwnd: (pid, workspace_1based)}``.

    Format per line: ``hwnd pid monitor ws order floating left top right bottom class``
    """
    path = state_path if state_path is not None else (Path.home() / ".astur" / "window-state.lst")
    if not path.exists():
        return {}
    out: dict[int, tuple[int, int]] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.strip().split(None, 10)
            if len(parts) < 4:
                continue
            try:
                hwnd = int(parts[0])
                pid = int(parts[1])
                ws_zero = int(parts[3])
            except ValueError:
                continue
            out[hwnd] = (pid, ws_zero + 1)
    except OSError:
        return {}
    return out


def list_open_windows(
    *,
    exclude_pid: int = 0,
    astur_state_path: Path | None = None,
) -> list[OpenWindowInfo]:
    """Enumerate visible top-level user windows plus Astur/VirtualDesktop workspace windows."""
    astur_map = read_astur_window_map(astur_state_path)
    out: list[OpenWindowInfo] = []
    seen_hwnds: set[int] = set()
    pid_cache: dict[int, str] = {}
    cls_buf = ctypes.create_unicode_buffer(128)

    def _resolve_proc(pid_val: int) -> tuple[str, str]:
        exe_path = pid_cache.get(pid_val)
        if exe_path is None:
            exe_path = _get_process_path(pid_val)
            pid_cache[pid_val] = exe_path
        proc = Path(exe_path).name if exe_path else ""
        return proc, exe_path

    # 1. EnumWindows in Z-order: visible windows + Astur-managed windows (even if SW_HIDE on another workspace)
    def _cb(hwnd: int, _lparam: int) -> bool:
        h_int = int(hwnd)
        in_astur = h_int in astur_map
        is_vis = bool(_u32.IsWindowVisible(hwnd))

        if not is_vis and not in_astur:
            return True

        if not in_astur:
            ex = _u32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
            if (ex & _WS_EX_TOOLWINDOW) and not (ex & _WS_EX_APPWINDOW):
                return True
            if _u32.GetWindow(hwnd, 4) and not (ex & _WS_EX_APPWINDOW):  # GW_OWNER = 4
                return True
            _u32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
            if cls_buf.value in _SKIP_CLASSES:
                return True
            clk = _cloak_flags(hwnd)
            # Skip non-shell-cloaked (background UWP) windows; keep uncloaked windows
            if clk != 0:
                return True

        title = _get_window_title(hwnd)
        if not title:
            return True

        pid = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_val = int(pid.value)
        if exclude_pid and pid_val == exclude_pid:
            return True

        ws_num: int | None = None
        if in_astur:
            expected_pid, ws_1 = astur_map[h_int]
            if expected_pid == pid_val:
                ws_num = ws_1
            elif not is_vis:
                # Stale hwnd reused by another process
                return True

        proc, exe_path = _resolve_proc(pid_val)
        seen_hwnds.add(h_int)
        out.append(
            OpenWindowInfo(
                hwnd=h_int,
                pid=pid_val,
                title=title,
                process=proc,
                exe_path=exe_path,
                is_minimized=bool(_u32.IsIconic(hwnd)),
                workspace=ws_num,
            )
        )
        return True

    cb_ref = _WNDENUMPROC(_cb)
    _u32.EnumWindows(cb_ref, 0)

    # 2. Fallback: any live Astur-managed hwnd not visited above
    for h_int, (expected_pid, ws_1) in astur_map.items():
        if h_int in seen_hwnds or not _u32.IsWindow(h_int):
            continue
        pid = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(h_int, ctypes.byref(pid))
        pid_val = int(pid.value)
        if pid_val != expected_pid or (exclude_pid and pid_val == exclude_pid):
            continue
        title = _get_window_title(h_int)
        if not title:
            continue
        proc, exe_path = _resolve_proc(pid_val)
        seen_hwnds.add(h_int)
        out.append(
            OpenWindowInfo(
                hwnd=h_int,
                pid=pid_val,
                title=title,
                process=proc,
                exe_path=exe_path,
                is_minimized=bool(_u32.IsIconic(h_int)),
                workspace=ws_1,
            )
        )

    return out


def _try_astur_ipc_switch(workspace_1based: int) -> bool:
    """If Astur IPC pipe is enabled, ask Astur directly to switch to *workspace_1based*."""
    try:
        with open(r"\\.\pipe\astur", "r+b", buffering=0) as pipe:
            pipe.write(f"switch {workspace_1based}\n".encode("utf-8"))
            resp = pipe.readline().decode("utf-8", errors="ignore").strip()
            return resp.startswith("ok")
    except OSError:
        return False


def activate_switched_window(hwnd: int, *, workspace: int | None = None) -> bool:
    """Restore/show (including across Astur workspaces) and bring *hwnd* to foreground."""
    if not hwnd or not _u32.IsWindow(int(hwnd)):
        return False
    h = int(hwnd)
    is_hidden = not bool(_u32.IsWindowVisible(h))
    if is_hidden and workspace is not None:
        _try_astur_ipc_switch(workspace)
    if is_hidden:
        _u32.ShowWindow(h, _SW_RESTORE if _u32.IsIconic(h) else _SW_SHOW)
    return bool(activate_window(h))
