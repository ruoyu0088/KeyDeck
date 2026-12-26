"""Dedicated persistent WS_EX_TOOLWINDOW popup process for KeyDeck Quick Launcher.

Because this window is created hidden (GLFW_VISIBLE=False) and receives
``WS_EX_TOOLWINDOW | WS_EX_TOPMOST`` (and strips ``WS_EX_APPWINDOW``) BEFORE
its very first ``ShowWindow``, tiling window managers such as Astur, GlazeWM,
and Komorebi completely ignore it — it always appears centered on the active
monitor of the current workspace without switching workspaces or disturbing
tiled layouts.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import sys
import threading
import time
from ctypes import byref, sizeof
from pathlib import Path

from imgui_bundle import hello_imgui, imgui
from imgui_kit import DesktopApp, default_settings_path, set_ui_context

from ..core.keymap import WindowInfo
from ..ui.launcher_view import LauncherOverlayView
from .provider import LauncherEngine

_u32 = ctypes.WinDLL("user32", use_last_error=True)

_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000

_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_SWP_SHOWWINDOW = 0x0040

_SW_HIDE = 0
_SW_SHOW = 5
_WM_NULL = 0x0000
_MONITOR_DEFAULTTONEAREST = 2

_LAUNCHER_W = 760
_LAUNCHER_H = 500


class _MONINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


_u32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
_u32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
_u32.MonitorFromPoint.restype = wt.HMONITOR
_u32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(_MONINFO)]
_u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
_u32.GetWindowLongW.restype = ctypes.c_long
_u32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
_u32.SetWindowLongW.restype = ctypes.c_long
_u32.SetWindowPos.argtypes = [
    wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT
]
_u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
_u32.IsWindowVisible.argtypes = [wt.HWND]
_u32.GetForegroundWindow.restype = wt.HWND
_u32.SetForegroundWindow.argtypes = [wt.HWND]
_u32.SetActiveWindow.argtypes = [wt.HWND]
_u32.SetFocus.argtypes = [wt.HWND]
_u32.BringWindowToTop.argtypes = [wt.HWND]
_u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_u32.GetWindowThreadProcessId.restype = wt.DWORD
_u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetCurrentThreadId.restype = wt.DWORD


def _active_monitor_work_rect() -> tuple[int, int, int, int]:
    pt = wt.POINT()
    _u32.GetCursorPos(byref(pt))
    hmon = _u32.MonitorFromPoint(pt, _MONITOR_DEFAULTTONEAREST)
    if hmon:
        mi = _MONINFO()
        mi.cbSize = sizeof(_MONINFO)
        if _u32.GetMonitorInfoW(hmon, byref(mi)):
            r = mi.rcWork
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    return 0, 0, 1920, 1080


def _apply_toolwindow_style(hwnd: int) -> None:
    """Mark HWND as a topmost tool window so tiling WMs & taskbar ignore it."""
    if not hwnd:
        return
    ex = int(_u32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
    new_ex = (ex | _WS_EX_TOOLWINDOW | _WS_EX_TOPMOST) & ~_WS_EX_APPWINDOW
    if new_ex != ex:
        _u32.SetWindowLongW(hwnd, _GWL_EXSTYLE, new_ex)
    _u32.SetWindowPos(
        hwnd,
        _HWND_TOPMOST,
        0,
        0,
        0,
        0,
        _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
    )


def _force_focus_window(hwnd: int) -> None:
    """Reliably bring the popup to foreground and give it keyboard focus."""
    if not hwnd:
        return
    fg = int(_u32.GetForegroundWindow() or 0)
    cur_tid = int(_k32.GetCurrentThreadId())
    fg_tid = int(_u32.GetWindowThreadProcessId(fg, None)) if fg else 0
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(_u32.AttachThreadInput(fg_tid, cur_tid, True))
    try:
        _u32.BringWindowToTop(hwnd)
        _u32.SetForegroundWindow(hwnd)
        _u32.SetActiveWindow(hwnd)
        _u32.SetFocus(hwnd)
    finally:
        if attached:
            _u32.AttachThreadInput(fg_tid, cur_tid, False)


def _emit(payload: dict) -> None:
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


class LauncherPopupApp(DesktopApp):
    """Frameless, always-on-top WS_EX_TOOLWINDOW Quick Launcher popup."""

    def __init__(self, configs_dir: Path, initial_theme: str) -> None:
        self.configs_dir = configs_dir.resolve()
        self._cmd_q: queue.Queue[dict] = queue.Queue()
        self._visible: bool = False
        self._opened_ts: float = 0.0
        self._focus_retry_until: float = 0.0
        self._prev_hwnd: int = 0
        self._own_pid: int = os.getpid()

        self.launcher = LauncherEngine(
            self.configs_dir,
            on_log=lambda lvl, src, msg: _emit({"event": "log", "level": lvl, "msg": f"[{src}] {msg}"}),
        )
        self.launcher_view = LauncherOverlayView(
            launcher=self.launcher,
            on_open_full_ui=self._on_open_full_ui,
            on_dismiss=self._hide_popup,
            toast=self._toast_proxy,
        )

        super().__init__(
            title="KeyDeck Launcher",
            app_id="KeyDeck.LauncherPopup",
            window_title="KeyDeck Launcher",
            size=(_LAUNCHER_W, _LAUNCHER_H),
            min_size=(620, 360),
            default_theme=initial_theme or "dark",
            settings_path=default_settings_path("KeyboardStudio"),
            borderless=True,
            restore_geometry=False,
            single_instance=False,
            minimize_to_tray=False,
            close_to_tray=False,
            fps_idle=2.0,
            fps_max=60.0,
            show_theme_button=False,
            show_font_button=False,
        )
        if initial_theme:
            self.request_theme(initial_theme)

    def _toast_proxy(self, msg: str, level: str = "info") -> None:
        self.toast(msg, level)
        _emit({"event": "log", "level": level, "msg": msg})

    def build_runner_params(self, **kwargs) -> hello_imgui.RunnerParams:
        rp = super().build_runner_params(**kwargs)
        # Create GLFW window hidden from birth so WS_EX_TOOLWINDOW is applied
        # BEFORE its first ShowWindow (zero flicker, invisible to Astur/tiling WMs).
        rp.app_window_params.hidden = True
        rp.ini_disable = True
        return rp

    def on_post_init(self) -> None:
        if self._hwnd:
            _apply_toolwindow_style(self._hwnd)
        self._start_stdin_reader()
        _emit({"event": "ready", "pid": self._own_pid, "hwnd": int(self._hwnd or 0)})

    def _start_stdin_reader(self) -> None:
        def _reader() -> None:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    self._cmd_q.put(msg)
                    if self._hwnd:
                        try:
                            _u32.PostMessageW(self._hwnd, _WM_NULL, 0, 0)
                        except Exception:
                            pass
            # Parent closed stdin -> exit cleanly
            self._cmd_q.put({"cmd": "quit"})
            if self._hwnd:
                try:
                    _u32.PostMessageW(self._hwnd, _WM_NULL, 0, 0)
                except Exception:
                    pass

        threading.Thread(target=_reader, daemon=True, name="LauncherStdinReader").start()

    def _show_popup(self, target_win: WindowInfo | None) -> None:
        self._prev_hwnd = target_win.hwnd if target_win else 0
        self.launcher_view.reset_for_open(target_win)
        self._visible = True
        self._opened_ts = time.perf_counter()
        self._focus_retry_until = self._opened_ts + 0.25

        if self._hwnd:
            _apply_toolwindow_style(self._hwnd)
            ml, mt, mw, mh = _active_monitor_work_rect()
            lx = ml + (mw - _LAUNCHER_W) // 2
            ly = mt + max(36, int(mh * 0.16))
            _u32.SetWindowPos(
                self._hwnd,
                _HWND_TOPMOST,
                lx,
                ly,
                _LAUNCHER_W,
                _LAUNCHER_H,
                _SWP_SHOWWINDOW | _SWP_FRAMECHANGED,
            )
            _u32.ShowWindow(self._hwnd, _SW_SHOW)
            _force_focus_window(self._hwnd)

    def _hide_popup(self, restore_prev_focus: bool = True) -> None:
        was_visible = self._visible
        self._visible = False
        if self._hwnd:
            _u32.ShowWindow(self._hwnd, _SW_HIDE)
        if was_visible and restore_prev_focus and self._prev_hwnd:
            try:
                _u32.SetForegroundWindow(self._prev_hwnd)
            except Exception:
                pass

    def _on_open_full_ui(self) -> None:
        self._hide_popup(restore_prev_focus=False)
        _emit({"event": "open_full_ui"})

    def _parse_win(self, data: dict | None) -> WindowInfo | None:
        if not isinstance(data, dict):
            return None
        return WindowInfo(
            hwnd=int(data.get("hwnd", 0) or 0),
            pid=int(data.get("pid", 0) or 0),
            title=str(data.get("title", "") or ""),
            process=str(data.get("process", "") or ""),
            class_name=str(data.get("class_name", "") or ""),
        )

    def on_pre_new_frame(self) -> None:
        while True:
            try:
                msg = self._cmd_q.get_nowait()
            except queue.Empty:
                break
            cmd = str(msg.get("cmd", ""))
            if cmd == "quit":
                self.request_exit()
                return
            elif cmd == "toggle":
                if self._visible:
                    self._hide_popup(True)
                else:
                    self._show_popup(self._parse_win(msg.get("target_win")))
            elif cmd == "open":
                self._show_popup(self._parse_win(msg.get("target_win")))
            elif cmd == "hide":
                self._hide_popup(bool(msg.get("restore_focus", False)))
            elif cmd == "reload":
                self.launcher.reload_all()
            elif cmd == "theme":
                name = str(msg.get("name", "")).strip()
                if name:
                    self.request_theme(name)
            elif cmd == "fonts":
                ui_path = str(msg.get("ui_path", "") or "")
                mono_path = str(msg.get("mono_path", "") or "")
                ui_size = float(msg.get("ui_size", self.fonts.ui_size) or self.fonts.ui_size)
                mono_size = float(msg.get("mono_size", self.fonts.mono_size) or self.fonts.mono_size)
                if ui_path:
                    self.fonts.ui_path = ui_path
                if mono_path:
                    self.fonts.mono_path = mono_path
                self.fonts.ui_size = max(11.0, min(32.0, ui_size))
                self.fonts.mono_size = max(11.0, min(32.0, mono_size))
                self.fonts._pending_reload = True

        now = time.perf_counter()
        # Re-assert OS focus during the first 250ms after opening to beat WM/hotkey races
        if self._visible and now < self._focus_retry_until and self._hwnd:
            fg = int(_u32.GetForegroundWindow() or 0)
            if fg != self._hwnd:
                _force_focus_window(self._hwnd)

        # Auto-hide when clicking outside the popup
        if (
            self._visible
            and self.launcher.config.auto_hide_on_blur
            and (now - self._opened_ts) > 0.45
        ):
            fg = int(_u32.GetForegroundWindow() or 0)
            if self._hwnd and fg and fg != self._hwnd:
                self._hide_popup(False)

    def is_busy(self) -> bool:
        return self._visible

    def _internal_render_gui(self) -> None:
        set_ui_context(
            theme=self.theme,
            lang="zh",
            fonts=self.fonts,
            dialogs=self.dialogs,
        )
        vp = imgui.get_main_viewport()
        imgui.set_next_window_pos(vp.work_pos)
        imgui.set_next_window_size(vp.work_size)
        root_flags = (
            imgui.WindowFlags_.no_title_bar
            | imgui.WindowFlags_.no_resize
            | imgui.WindowFlags_.no_move
            | imgui.WindowFlags_.no_collapse
            | imgui.WindowFlags_.no_bring_to_front_on_focus
            | imgui.WindowFlags_.no_nav_focus
            | imgui.WindowFlags_.no_scrollbar
            | imgui.WindowFlags_.no_scroll_with_mouse
        )
        imgui.push_style_var(imgui.StyleVar_.window_padding, imgui.ImVec2(14.0, 12.0))
        imgui.begin("##keydeck_launcher_popup", None, root_flags)
        if self._visible:
            self.launcher_view.render(self.theme, self.fonts)
        self.toasts.render(theme=self.theme)
        imgui.end()
        imgui.pop_style_var()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="KeyDeck Launcher Popup Worker")
    parser.add_argument("--configs", required=True, help="Path to KeyDeck configs directory")
    parser.add_argument("--theme", default="midnight", help="Initial theme name")
    args = parser.parse_args(argv)

    app = LauncherPopupApp(Path(args.configs), args.theme)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
