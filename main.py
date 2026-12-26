"""Keyboard Studio — unified G20S PRO remote configurator & main-keyboard debouncer."""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

APP_ID = "KeyDeck.DesktopApp"
APP_TITLE = "KeyDeck · 键盘助手"


def fast_wake_if_running(app_id: str, window_title: str = "") -> bool:
    """Wake an existing instance in ~130ms without importing imgui_bundle."""
    spec = importlib.util.find_spec("imgui_kit")
    if not spec or not spec.submodule_search_locations:
        return False
    win32_path = Path(spec.submodule_search_locations[0]) / "win32.py"
    w_spec = importlib.util.spec_from_file_location("_imgui_kit_win32", win32_path)
    if w_spec is None or w_spec.loader is None:
        return False
    mod = importlib.util.module_from_spec(w_spec)
    w_spec.loader.exec_module(mod)
    return bool(mod.activate_existing_instance(app_id, window_title=window_title))


def main() -> None:
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--theme", default=None, help="强制指定启动主题名")
    parser.add_argument("--tray", action="store_true", help="启动后直接隐藏到系统托盘")
    parser.add_argument("--no-listener", action="store_true", help="禁用全局键盘钩子（仅界面预览）")
    parser.add_argument("--no-ime", action="store_true", help="禁用输入法悬浮指示器")
    args = parser.parse_args()

    if not args.no_listener and fast_wake_if_running(APP_ID, window_title=APP_TITLE):
        return

    from app.ui.main_window import KeyboardStudioApp

    app = KeyboardStudioApp(
        initial_theme=args.theme,
        start_listener=not args.no_listener,
        start_in_tray=args.tray,
        single_instance=not args.no_listener,
        enable_ime_thread=not args.no_ime,
    )
    app.run(force_theme=args.theme)
    if getattr(app, "restart_requested", False):
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(
            [sys.executable, *sys.argv],
            cwd=str(Path(__file__).resolve().parent),
            creationflags=flags,
            close_fds=True,
        )


if __name__ == "__main__":
    main()
