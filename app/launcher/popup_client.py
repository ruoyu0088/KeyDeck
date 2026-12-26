"""Subprocess client managing KeyDeck's independent WS_EX_TOOLWINDOW Launcher popup."""

from __future__ import annotations

import ctypes
import json
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from ..core.keymap import WindowInfo

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_u32.AllowSetForegroundWindow.argtypes = [ctypes.c_uint32]


class LauncherPopupClient:
    """Spawns and communicates with ``app.launcher.popup_worker`` over stdio JSON lines."""

    def __init__(
        self,
        configs_dir: Path,
        theme: str = "midnight",
        *,
        on_open_full_ui: Callable[[], None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
    ) -> None:
        self.configs_dir = configs_dir.resolve()
        self._theme = theme
        self.on_open_full_ui = on_open_full_ui
        self.on_log = on_log

        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._stopped = False
        self._events: queue.Queue[dict] = queue.Queue()

    def start(self) -> None:
        with self._lock:
            if self._stopped:
                return
            if self._proc is not None and self._proc.poll() is None:
                return
            self._spawn_locked()

    def _spawn_locked(self) -> None:
        cmd = [
            sys.executable,
            "-m",
            "app.launcher.popup_worker",
            "--configs",
            str(self.configs_dir),
            "--theme",
            self._theme,
        ]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        root_dir = Path(__file__).resolve().parents[2]
        self._proc = subprocess.Popen(
            cmd,
            cwd=str(root_dir),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=flags,
        )
        proc = self._proc
        threading.Thread(
            target=self._read_stdout,
            args=(proc,),
            daemon=True,
            name="LauncherPopupClientReader",
        ).start()

    def _read_stdout(self, proc: subprocess.Popen[str]) -> None:
        if proc.stdout is None:
            return
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    self._events.put(msg)
        except Exception:
            pass

    def poll_events(self) -> None:
        """Drain popup events on the GUI thread."""
        while True:
            try:
                evt = self._events.get_nowait()
            except queue.Empty:
                break
            kind = evt.get("event")
            if kind == "open_full_ui" and self.on_open_full_ui is not None:
                self.on_open_full_ui()
            elif kind == "log" and self.on_log is not None:
                self.on_log(str(evt.get("level", "info")), str(evt.get("msg", "")))

    def _send(self, payload: dict, *, allow_foreground: bool = False) -> bool:
        with self._lock:
            if self._stopped:
                return False
            if self._proc is None or self._proc.poll() is not None:
                self._spawn_locked()
            proc = self._proc
            if proc is None or proc.stdin is None:
                return False
            if allow_foreground:
                try:
                    _u32.AllowSetForegroundWindow(proc.pid)
                except Exception:
                    pass
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                return True
            except Exception:
                return False

    @staticmethod
    def _win_dict(win: WindowInfo | None) -> dict | None:
        if win is None:
            return None
        return {
            "hwnd": int(win.hwnd),
            "pid": int(win.pid),
            "title": win.title,
            "process": win.process,
            "class_name": win.class_name,
        }

    def toggle(self, target_win: WindowInfo | None) -> bool:
        return self._send(
            {"cmd": "toggle", "target_win": self._win_dict(target_win)},
            allow_foreground=True,
        )

    def open(self, target_win: WindowInfo | None) -> bool:
        return self._send(
            {"cmd": "open", "target_win": self._win_dict(target_win)},
            allow_foreground=True,
        )

    def hide(self, restore_focus: bool = False) -> None:
        self._send({"cmd": "hide", "restore_focus": restore_focus})

    def reload(self) -> None:
        self._send({"cmd": "reload"})

    def set_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self._send({"cmd": "theme", "name": theme_name})

    def set_fonts(self, ui_path: str, ui_size: float, mono_path: str, mono_size: float) -> None:
        self._send(
            {
                "cmd": "fonts",
                "ui_path": ui_path,
                "ui_size": float(ui_size),
                "mono_path": mono_path,
                "mono_size": float(mono_size),
            }
        )

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.write('{"cmd":"quit"}\n')
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
