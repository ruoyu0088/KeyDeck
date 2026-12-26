"""Main DesktopApp window for Keyboard Studio (imgui-kit)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import shutil
import time
from ctypes import byref, sizeof
from pathlib import Path

from imgui_bundle import ImVec2, imgui
from imgui_kit import (
    CommandItem,
    CommandPalette,
    DesktopApp,
    IconButton,
    LogConsole,
    MessageDialog,
    SplitPane,
    StatusBadge,
    StatusBar,
    TabControl,
    TabItem,
    Toolbar,
    ToolbarButton,
    default_settings_path,
)
from imgui_kit.win32 import get_window_rect, is_window_maximized

from ..core.engine import KeyboardEngine
from ..core.enhancements_config import (
    EnhancementsConfig,
    describe_enhancer_hotkeys,
    load_enhancements_toml,
    save_enhancements_toml,
)
from ..core.keymap import ConfigError, WindowInfo
from ..core.toml_config import (
    AppConfig,
    RemapperProfile,
    create_default_profile,
    import_legacy_json,
    load_app_config,
    load_profile_toml,
    parse_profile_toml_text,
    save_app_config,
    save_profile_toml,
)
from ..clipboard.engine import ClipboardEngine
from ..launcher.commander.matcher import MIN_SCORE
from ..launcher.pinyin_match import fuzzy_pinyin_score
from ..launcher.provider import LauncherEngine
from .clipboard_view import ClipboardOverlayView
from .launcher_view import LauncherOverlayView
from .tab_clipboard import ClipboardSettingsTab
from .tab_devices import DevicesAndMonitorTab
from .tab_enhancer import MainKbEnhancerTab
from .tab_hotstrings import HotstringsTab
from .tab_ime import ImeIndicatorTab
from .tab_launcher import LauncherSettingsTab
from .tab_remote import RemoteConfigTab
from .tab_tester import MainKeyboardTesterTab
from .toml_editor_panel import TomlEditorPanel

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_imm32 = ctypes.WinDLL("imm32", use_last_error=True)
_IACE_DEFAULT = 0x0010
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_SWP_SHOWWINDOW = 0x0040
_SW_SHOW = 5
_SW_RESTORE = 9
_MONITOR_DEFAULTTONEAREST = 2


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
_u32.IsIconic.argtypes = [wt.HWND]
_u32.IsIconic.restype = wt.BOOL
_u32.GetForegroundWindow.restype = wt.HWND
_u32.SetForegroundWindow.argtypes = [wt.HWND]
_u32.SetActiveWindow.argtypes = [wt.HWND]
_u32.SetFocus.argtypes = [wt.HWND]
_u32.BringWindowToTop.argtypes = [wt.HWND]
_u32.SwitchToThisWindow.argtypes = [wt.HWND, wt.BOOL]
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_u32.GetWindowThreadProcessId.restype = wt.DWORD
_u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
_k32.GetCurrentThreadId.restype = wt.DWORD
_imm32.ImmAssociateContextEx.argtypes = [wt.HWND, wt.HANDLE, wt.DWORD]
_imm32.ImmAssociateContextEx.restype = wt.BOOL


def _set_window_ime_enabled(hwnd: int, enabled: bool) -> None:
    """Enable or disable IME on *hwnd* via ImmAssociateContextEx.

    Detaching IME (flags=0) forces direct English WM_CHAR delivery for Launcher
    without corrupting TSF state or affecting other windows' IME state.
    Re-attaching (IACE_DEFAULT) restores normal Chinese/Japanese IME for full UI.
    """
    if not hwnd:
        return
    try:
        _imm32.ImmAssociateContextEx(hwnd, 0, _IACE_DEFAULT if enabled else 0)
    except Exception:
        pass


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


def _apply_toolwindow_style(hwnd: int, *, topmost: bool) -> None:
    """Keep KeyDeck's window as a WS_EX_TOOLWINDOW so Astur / tiling WMs ignore it."""
    if not hwnd:
        return
    ex = int(_u32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
    new_ex = (ex | _WS_EX_TOOLWINDOW) & ~_WS_EX_APPWINDOW
    if topmost:
        new_ex |= _WS_EX_TOPMOST
    else:
        new_ex &= ~_WS_EX_TOPMOST
    if new_ex != ex:
        _u32.SetWindowLongW(hwnd, _GWL_EXSTYLE, new_ex)
    _u32.SetWindowPos(
        hwnd,
        _HWND_TOPMOST if topmost else _HWND_NOTOPMOST,
        0,
        0,
        0,
        0,
        _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
    )


def _force_focus_window(hwnd: int) -> None:
    """Reliably bring the window to foreground and assign keyboard focus."""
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
    if int(_u32.GetForegroundWindow() or 0) != hwnd:
        try:
            _u32.SwitchToThisWindow(hwnd, True)
            _u32.SetForegroundWindow(hwnd)
            _u32.SetFocus(hwnd)
        except Exception:
            pass

APP_ID = "KeyDeck.DesktopApp"
APP_TITLE = "KeyDeck · 键盘助手"


class _PinyinCommandPalette(CommandPalette):
    """CommandPalette subclass supporting Chinese full-pinyin, initials, and fuzzy-pinyin filtering."""

    def filter_commands(self, query: str) -> list[CommandItem]:
        q = query.strip().lower()
        if not q:
            return list(self.commands)
        tokens = q.split()
        scored: list[tuple[int, int, CommandItem]] = []
        for idx, cmd in enumerate(self.commands):
            cat = cmd.category() if callable(cmd.category) else str(cmd.category)
            title = cmd.title() if callable(cmd.title) else str(cmd.title)
            hay = f"{cat} {title} {cmd.keywords} {cmd.shortcut}"
            hay_low = hay.lower()
            total = 0
            matched = True
            for tok in tokens:
                if tok in hay_low:
                    total += 100
                else:
                    sc = fuzzy_pinyin_score(tok, hay)
                    if sc >= MIN_SCORE:
                        total += sc
                    else:
                        matched = False
                        break
            if matched:
                scored.append((total, -idx, cmd))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        return [x[2] for x in scored]


class KeyboardStudioApp(DesktopApp):
    def __init__(
        self,
        *,
        configs_dir: Path | None = None,
        initial_theme: str | None = None,
        start_listener: bool = True,
        start_in_tray: bool = False,
        single_instance: bool = True,
        enable_ime_thread: bool = True,
    ) -> None:
        self.configs_dir = (configs_dir or (Path(__file__).resolve().parents[2] / "configs")).resolve()
        self.configs_dir.mkdir(parents=True, exist_ok=True)
        self.app_toml_path = self.configs_dir / "app.toml"
        self.enhancements_toml_path = self.configs_dir / "enhancements.toml"
        self.app_cfg: AppConfig = load_app_config(self.app_toml_path)
        self.enhancements_cfg: EnhancementsConfig = load_enhancements_toml(self.enhancements_toml_path)
        self._start_in_tray = start_in_tray
        self._tray_deferred_done = False
        self._want_listener = start_listener
        self._startup_frame = 0
        self._overlay_mode: str = "full"  # "full" | "launcher" | "clipboard"
        self._saved_full_rect: tuple[int, int, int, int] = (120, 90, 1360, 790)
        self._launcher_opened_ts: float = 0.0
        self._launcher_prev_hwnd: int = 0
        self.restart_requested: bool = False

        icon_png = Path(__file__).resolve().parents[2] / "assets" / "keyboard.png"
        super().__init__(
            app_id=APP_ID,
            title=APP_TITLE,
            window_title=APP_TITLE,
            size=(1360, 790),
            min_size=(940, 620),
            icon_path=str(icon_png) if icon_png.exists() else "",
            default_theme=initial_theme or "dark",
            settings_path=default_settings_path("KeyboardStudio"),
            single_instance=single_instance,
            minimize_to_tray=True,
            close_to_tray=False,
            tray_tooltip=APP_TITLE,
        )
        if initial_theme:
            self.request_theme(initial_theme)

        self.profile: RemapperProfile = self._load_initial_profile()
        self.engine = KeyboardEngine(
            self.profile,
            self.enhancements_cfg,
            remapper_enabled=self.app_cfg.remapper_enabled,
            debouncer_enabled=self.app_cfg.debouncer_enabled,
            debouncer_threshold_ms=self.app_cfg.debouncer_threshold_ms,
            enable_ime_thread=enable_ime_thread,
        )
        self.launcher = LauncherEngine(
            self.configs_dir,
            on_log=self.engine._emit_log,
        )
        self.engine.set_launcher_hotkey(self.launcher.config.enabled, self.launcher.config.hotkey)
        self.launcher_view = LauncherOverlayView(
            launcher=self.launcher,
            on_open_full_ui=self.exit_launcher_to_full,
            on_dismiss=self.dismiss_launcher,
            toast=self._toast_proxy,
        )
        self.clipboard = ClipboardEngine(
            self.configs_dir,
            self.configs_dir.parent / "data",
            on_log=self.engine._emit_log,
        )
        self.engine.set_clipboard_hotkey(self.clipboard.config.enabled, self.clipboard.config.hotkey)
        self.clipboard_view = ClipboardOverlayView(
            clipboard=self.clipboard,
            on_open_full_ui=lambda: self.exit_launcher_to_full(select_tab="clipboard"),
            on_dismiss=self.dismiss_launcher,
            on_focus_target=self.focus_clipboard_target,
            toast=self._toast_proxy,
        )

        # Widgets
        self.console = LogConsole(
            "##studio_log",
            title="运行日志（双击拦截 / 遥控器映射 / 模式切换）",
            selectable=False,
            auto_scroll=True,
            show_filter=True,
            max_lines=10000,
        )
        self.msg_dialog = MessageDialog("##studio_msg")

        self.tab_remote = RemoteConfigTab(
            get_profile=lambda: self.profile,
            get_profile_files=self._list_profile_files,
            on_switch_profile=self._switch_profile,
            on_new_profile=self._create_new_profile,
            on_duplicate_profile=self._duplicate_profile,
            on_delete_profile=self._delete_current_profile,
            on_import_json=self._open_import_json_dialog,
            on_profile_mutated=self._save_and_apply_profile,
            engine=self.engine,
            toast=self._toast_proxy,
        )
        self.tab_tester = MainKeyboardTesterTab(
            debouncer=self.engine.debouncer,
            on_debouncer_changed=self._on_debouncer_changed,
            toast=self._toast_proxy,
        )
        self.tab_devices = DevicesAndMonitorTab(
            engine=self.engine,
            get_profile=lambda: self.profile,
            on_bind_remote_token=self._bind_remote_token,
            on_apply_raw_toml=self._apply_raw_toml_profile,
            toast=self._toast_proxy,
        )
        self.tab_enhancer = MainKbEnhancerTab(
            get_config=lambda: self.enhancements_cfg,
            engine=self.engine,
            on_changed=self._save_and_apply_enhancements,
            toast=self._toast_proxy,
        )
        self.tab_hotstrings = HotstringsTab(
            get_config=lambda: self.enhancements_cfg,
            on_changed=self._save_and_apply_enhancements,
            toast=self._toast_proxy,
        )
        self.tab_ime = ImeIndicatorTab(
            get_config=lambda: self.enhancements_cfg,
            is_manual_hidden=lambda: self.engine.ime_indicator.manual_hidden,
            on_toggle_manual_hidden=self._toggle_ime_manual_hidden,
            on_changed=self._save_and_apply_enhancements,
        )
        self.tab_launcher = LauncherSettingsTab(
            launcher=self.launcher,
            on_hotkey_changed=self._sync_launcher_hotkey,
            on_open_launcher_now=lambda: self.open_launcher_mode(None),
            on_open_font_modal=self.fonts.open_modal,
            on_open_toml_file=self._open_all_toml_editor,
            get_hotkey_text=lambda: describe_enhancer_hotkeys(self.enhancements_cfg, "toggle_launcher"),
            on_open_enhancer=lambda: self.tabs.select("enhancer"),
            toast=self._toast_proxy,
        )
        self.tab_clipboard = ClipboardSettingsTab(
            clipboard=self.clipboard,
            on_hotkey_changed=self._sync_clipboard_hotkey,
            on_open_clipboard_now=lambda: self.open_clipboard_mode(None),
            on_open_toml_file=self._open_all_toml_editor,
            get_hotkey_text=lambda: describe_enhancer_hotkeys(self.enhancements_cfg, "toggle_clipboard"),
            on_open_enhancer=lambda: self.tabs.select("enhancer"),
            toast=self._toast_proxy,
        )
        self.toml_panel = TomlEditorPanel(
            configs_dir=self.configs_dir,
            on_saved=self._save_any_toml_file,
            toast=self._toast_proxy,
        )

        self.tabs = TabControl(
            "##main_tabs",
            [
                TabItem("remote", "遥控器", lambda: self.tab_remote.render(self.theme, self.fonts)),
                TabItem("tester", "防抖", lambda: self.tab_tester.render(self.theme, self.fonts)),
                TabItem("enhancer", "增强", lambda: self.tab_enhancer.render(self.theme)),
                TabItem("hotstrings", "短语", lambda: self.tab_hotstrings.render(self.theme)),
                TabItem("ime", "输入法", lambda: self.tab_ime.render(self.theme, self.fonts)),
                TabItem("launcher", "启动器", lambda: self.tab_launcher.render(self.theme)),
                TabItem("clipboard", "剪贴板", lambda: self.tab_clipboard.render(self.theme)),
                TabItem("toml", "TOML", lambda: self.toml_panel.render(self.theme)),
                TabItem("devices", "设备", lambda: self.tab_devices.render(self.theme)),
            ],
            active_key="remote",
        )

        self.split = SplitPane(
            "##main_vsplit",
            self.tabs.render_content,
            self.console,
            orientation="vertical",
            size=165.0,
            fixed_pane="second",
            min_size=100.0,
            max_size=360.0,
            collapsed=True,
        )

        self._btn_remap = ToolbarButton(
            "##tb_remap",
            lambda: "映射: 开" if self.engine.remapper.enabled else "映射: 关",
            self._toggle_remapper,
            variant="accent" if self.engine.remapper.enabled else "default",
            tooltip="总开关：启用或暂停遥控器按键重映射",
        )
        self._btn_deb = ToolbarButton(
            "##tb_deb",
            lambda: "防抖: 开" if self.engine.debouncer.suppress_enabled else "防抖: 关",
            self._toggle_debouncer,
            variant="accent" if self.engine.debouncer.suppress_enabled else "default",
            tooltip="总开关：启用或暂停主键盘双击拦截（仅作用于主键盘）",
        )
        self.topbar_toolbar = Toolbar([
            StatusBadge(self._mode_badge_text, tone=self._mode_badge_tone, tooltip="当前活跃输入设备模式"),
            self._btn_remap,
            self._btn_deb,
            IconButton(
                "##tb_log",
                "console",
                self.split.toggle_collapsed,
                active=lambda: not self.split.collapsed,
                tooltip="展开 / 折叠底部运行日志",
            ),
        ])

        self.status_bar = StatusBar(
            "##studio_sb",
            text=self._status_bar_text,
            tone=self._status_bar_tone,
            right_items=[
                lambda: f"方案: {self.profile.name}",
                "Esc 进托盘 · Ctrl+K 命令面板",
            ],
        )

        self.palette = _PinyinCommandPalette(
            "##studio_palette",
            [
                CommandItem("open_launcher", "呼出快速启动器 · Open Quick Launcher", lambda: self.open_launcher_mode(None), category="启动器 / Launcher", shortcut="Pause", keywords="search run"),
                CommandItem("open_clipboard", "呼出剪贴板侧边栏 · Open Clipboard Manager", lambda: self.open_clipboard_mode(None), category="剪贴板 / Clipboard", shortcut="j+Tab", keywords="ditto copy paste"),
                CommandItem("restart_app", "重启程序 · Restart KeyDeck", self.request_restart, category="窗口 / Window", keywords="reboot reload relaunch"),
                CommandItem("hide_tray", "隐藏到系统托盘 · Hide to Tray", self.hide_to_tray, category="窗口 / Window", shortcut="Esc", keywords="minimize"),
                CommandItem("reset_local", "重置为主键盘模式 · Reset to Local Keyboard", self._reset_local, category="遥控器 / Remote", keywords="local main"),
                CommandItem("toggle_remap", "切换遥控器映射开关 · Toggle Remote Remapper", self._toggle_remapper, category="遥控器 / Remote", keywords="remap"),
                CommandItem("toggle_deb", "切换主键盘双击拦截 · Toggle Key Debouncer", self._toggle_debouncer, category="主键盘 / Keyboard", keywords="chatter debounce"),
                CommandItem("toggle_j", "切换 j 键双角色宏层 · Toggle j-Key Macro Layer", self._toggle_j_macro, category="主键盘 / Keyboard", keywords="macro layer"),
                CommandItem("toggle_ime", "显示 / 隐藏输入法指示器 · Toggle IME Indicator", self._toggle_ime_manual_hidden, category="输入法 / IME", keywords="badge"),
                CommandItem("reset_tester", "重置主键盘按键统计 · Reset Key Stats", self.engine.debouncer.reset, category="主键盘 / Keyboard", keywords="clear tester"),
                CommandItem("edit_all_toml", "打开全部 TOML 编辑器 · Open All TOML Editor", self._open_all_toml_editor, category="配置 / Config", keywords="settings"),
                CommandItem("view_toml", "查看当前方案 TOML 源码 · View Profile TOML", self.tab_devices.open_toml_viewer, category="配置 / Config", keywords="source"),
                CommandItem("toggle_log", "展开 / 折叠运行日志 · Toggle Console Log", self.split.toggle_collapsed, category="视图 / View", keywords="console"),
                CommandItem("quit_app", "退出程序 · Quit KeyDeck", self.request_exit, category="窗口 / Window", keywords="exit close"),
            ],
            width=600.0,
        )

    # ---------------- Profile & settings management ----------------
    def _toast_proxy(self, message: str, tone: str = "info") -> None:
        self.toast(message, tone)  # type: ignore[arg-type]

    def _list_profile_files(self) -> list[Path]:
        non_profiles = {
            "app.toml",
            "enhancements.toml",
            "launcher.toml",
            "favorites.toml",
            "win_settings.toml",
            "launcher_mru.toml",
            "launcher_topmost.toml",
            "clipboard.toml",
            "clips.toml",
        }
        files = sorted(
            p for p in self.configs_dir.glob("*.toml")
            if p.name.lower() not in non_profiles
        )
        if not files:
            default_path = self.configs_dir / "default.toml"
            save_profile_toml(create_default_profile(default_path), default_path)
            files = [default_path]
        return files

    def _load_initial_profile(self) -> RemapperProfile:
        target = self.configs_dir / self.app_cfg.active_profile
        if not target.exists():
            files = self._list_profile_files()
            target = files[0]
            self.app_cfg.active_profile = target.name
            save_app_config(self.app_cfg, self.app_toml_path)
        try:
            return load_profile_toml(target)
        except ConfigError:
            prof = create_default_profile(self.configs_dir / "default.toml")
            save_profile_toml(prof)
            return prof

    def _save_and_apply_profile(self, message: str = "") -> None:
        try:
            save_profile_toml(self.profile)
            self.engine.apply_profile(self.profile, reload_handlers=True)
            if message:
                self.toast(message, "ok")
        except ConfigError as exc:
            self.toast(f"保存/应用配置失败: {exc}", "err")

    def _switch_profile(self, path: Path) -> None:
        try:
            prof = load_profile_toml(path)
            self.engine.apply_profile(prof, reload_handlers=True)
            self.profile = prof
            self.app_cfg.active_profile = path.name
            save_app_config(self.app_cfg, self.app_toml_path)
            self.toast(f"已切换到方案「{prof.name}」", "ok")
        except ConfigError as exc:
            self.toast(f"切换方案失败: {exc}", "err")

    def _create_new_profile(self, name: str) -> None:
        safe = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in name).strip("_") or "custom"
        path = self.configs_dir / f"{safe}.toml"
        if path.exists():
            self.toast(f"文件 {path.name} 已存在", "warn")
            return
        prof = RemapperProfile(
            name=name,
            remote_match=list(self.profile.remote_match),
            path=path,
        )
        save_profile_toml(prof, path)
        self._switch_profile(path)

    def _duplicate_profile(self) -> None:
        base = self.profile.path.stem if self.profile.path else "profile"
        idx = 1
        while (self.configs_dir / f"{base}_copy{idx}.toml").exists():
            idx += 1
        dst = self.configs_dir / f"{base}_copy{idx}.toml"
        if self.profile.path and self.profile.path.exists():
            shutil.copyfile(self.profile.path, dst)
        else:
            save_profile_toml(self.profile, dst)
        prof = load_profile_toml(dst)
        prof.name = f"{self.profile.name} 副本 {idx}"
        save_profile_toml(prof, dst)
        self._switch_profile(dst)
        self.tab_remote.sync_after_profile_change()

    def _delete_current_profile(self) -> None:
        files = self._list_profile_files()
        if len(files) <= 1 or self.profile.path is None:
            self.toast("至少需要保留一个配置方案", "warn")
            return
        target = self.profile.path

        def _do_delete() -> None:
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                self.toast(f"删除失败: {exc}", "err")
                return
            remaining = self._list_profile_files()
            self._switch_profile(remaining[0])
            self.tab_remote.sync_after_profile_change()
            self.toast(f"已删除方案 {target.name}", "info")

        self.msg_dialog.confirm(
            "删除方案",
            f"确定要删除方案「{self.profile.name}」({target.name}) 吗？",
            danger=True,
            confirm_label="删除",
            on_confirm=_do_delete,
        )

    def _open_import_json_dialog(self) -> None:
        legacy_dir = self.configs_dir.parent / "legacy"
        init_dir = str(legacy_dir if legacy_dir.exists() else self.configs_dir)
        self.dialogs.open_file(
            "选择要导入的旧 JSON 配置文件",
            initial_path=init_dir,
            filters=["JSON 配置 (*.json)", "*.json"],
            callback=self._on_json_picked,
        )

    def _on_json_picked(self, paths: str | list[str]) -> None:
        if not paths:
            return
        first = paths[0] if isinstance(paths, (list, tuple)) else str(paths)
        if not first:
            return
        src = Path(first)
        try:
            prof = import_legacy_json(src)
            dst = self.configs_dir / f"{src.stem}.toml"
            idx = 1
            while dst.exists():
                dst = self.configs_dir / f"{src.stem}_{idx}.toml"
                idx += 1
            save_profile_toml(prof, dst)
            self._switch_profile(dst)
            self.tab_remote.sync_after_profile_change()
            self.toast(f"已将 {src.name} 转换导入为 {dst.name}", "ok")
        except ConfigError as exc:
            self.toast(f"导入失败: {exc}", "err")

    def _bind_remote_token(self, token: str) -> None:
        if token not in self.profile.remote_match:
            self.profile.remote_match.append(token)
            self._save_and_apply_profile(f"已将 {token} 设为遥控器")
        else:
            self.toast(f"{token} 已在遥控器匹配列表中", "info")

    def _open_all_toml_editor(self, path: Path | None = None) -> None:
        self.toml_panel.refresh_file_list()
        if path is not None and path.exists():
            self.toml_panel.select_file(path)
        self.tabs.select("toml")

    def _save_any_toml_file(self, path: Path, text: str) -> tuple[bool, str]:
        resolved = path.resolve()
        try:
            # Special validation for remote profile files
            is_remote_profile = (
                resolved.parent == self.configs_dir
                and resolved.name
                not in (
                    "app.toml",
                    "enhancements.toml",
                    "launcher.toml",
                    "favorites.toml",
                    "win_settings.toml",
                    "launcher_mru.toml",
                    "launcher_topmost.toml",
                    "clipboard.toml",
                    "clips.toml",
                )
            )
            if is_remote_profile:
                parsed = parse_profile_toml_text(
                    text,
                    base_dir=resolved.parent,
                    default_name=resolved.stem,
                    path=resolved,
                )
                resolved.write_text(text, encoding="utf-8")
                if self.profile.path and self.profile.path.resolve() == resolved:
                    self.profile = parsed
                    self.engine.apply_profile(self.profile)
                    self.tab_remote.sync_after_profile_change()
                return True, f"遥控器方案 {resolved.name} 已保存并热生效"

            resolved.write_text(text, encoding="utf-8")

            if resolved == self.enhancements_toml_path.resolve():
                self.enhancements_cfg = load_enhancements_toml(self.enhancements_toml_path)
                self.engine.apply_enhancements(self.enhancements_cfg)
                return True, "主键盘增强配置 enhancements.toml 已保存并热生效"

            if resolved == self.app_toml_path.resolve():
                self.app_cfg = load_app_config(self.app_toml_path)
                self.engine.set_remapper_enabled(self.app_cfg.remapper_enabled)
                self.engine.set_debouncer_config(
                    self.app_cfg.debouncer_threshold_ms, self.app_cfg.debouncer_enabled
                )
                return True, "应用配置 app.toml 已保存并热生效"

            if resolved in (self.clipboard.config_path.resolve(), self.clipboard.clips_path.resolve()):
                msg = self.clipboard.reload_all()
                self._sync_clipboard_hotkey()
                return True, msg

            # Launcher / Favorites / Win Settings / Commander TOMLs
            msg = self.launcher.reload_all()
            self.tab_launcher._hotkey_buf = self.launcher.config.hotkey
            self._sync_launcher_hotkey()
            return True, f"已保存 {resolved.name} · {msg}"
        except Exception as exc:
            return False, f"保存/校验失败: {exc}"

    def _apply_raw_toml_profile(self, parsed: RemapperProfile) -> None:
        self.profile = parsed
        self._save_and_apply_profile()
        self.tab_remote.sync_after_profile_change()

    # ---------------- Quick toggles & status ----------------
    def _save_and_apply_enhancements(self, message: str = "") -> None:
        save_enhancements_toml(self.enhancements_cfg, self.enhancements_toml_path)
        self.engine.apply_enhancements(self.enhancements_cfg)
        if message:
            self.toast(message, "ok")

    def _toggle_j_macro(self) -> None:
        self.enhancements_cfg.j_macro_enabled = not self.enhancements_cfg.j_macro_enabled
        self._save_and_apply_enhancements(
            f"j 键宏层已{'开启' if self.enhancements_cfg.j_macro_enabled else '关闭'}"
        )

    def _toggle_ime_manual_hidden(self) -> None:
        hidden = self.engine.ime_indicator.toggle_manual_hidden()
        self.toast("输入法指示器已临时隐藏" if hidden else "输入法指示器已恢复显示", "info")

    # ---------------- Dual-mode Launcher / Full Window ----------------
    def build_runner_params(self, **kwargs):
        rp = super().build_runner_params(**kwargs)
        # Create GLFW window hidden so WS_EX_TOOLWINDOW is applied BEFORE its
        # very first ShowWindow -> Astur / tiling WMs never manage it or switch workspaces.
        if not kwargs.get("hidden", False):
            rp.app_window_params.hidden = True
        return rp

    def on_post_init(self) -> None:
        self._launcher_focus_retry_until: float = 0.0
        if self._hwnd and not self._hidden:
            _apply_toolwindow_style(self._hwnd, topmost=False)
            if self._start_in_tray:
                self._tray_deferred_done = True
                self.hide_to_tray()
            else:
                ml, mt, mw, mh = _active_monitor_work_rect()
                w, h = self.default_size
                x = ml + max(0, (mw - w) // 2)
                y = mt + max(0, (mh - h) // 2)
                self._saved_full_rect = (x, y, w, h)
                _u32.SetWindowPos(
                    self._hwnd,
                    _HWND_NOTOPMOST,
                    x,
                    y,
                    w,
                    h,
                    _SWP_SHOWWINDOW | _SWP_FRAMECHANGED,
                )
                _u32.ShowWindow(self._hwnd, _SW_SHOW)
                _force_focus_window(self._hwnd)

    @property
    def _launcher_mode(self) -> bool:
        return self._overlay_mode == "launcher"

    @_launcher_mode.setter
    def _launcher_mode(self, val: bool) -> None:
        self._overlay_mode = "launcher" if val else "full"

    def _sync_launcher_hotkey(self) -> None:
        self.engine.set_launcher_hotkey(self.launcher.config.enabled, self.launcher.config.hotkey)

    def _sync_clipboard_hotkey(self) -> None:
        self.engine.set_clipboard_hotkey(self.clipboard.config.enabled, self.clipboard.config.hotkey)

    def _save_full_rect_if_visible(self) -> None:
        if self._overlay_mode == "full" and self._hwnd and not self._hidden and not self.is_in_tray:
            if not is_window_maximized(self._hwnd):
                r = get_window_rect(self._hwnd)
                if r is not None and r[2] >= self.min_size[0]:
                    self._saved_full_rect = r

    def open_launcher_mode(self, target_win: WindowInfo | None) -> None:
        # Toggle off if Launcher is already visible
        if self._overlay_mode == "launcher" and not self.is_in_tray and not self._hidden:
            self.dismiss_launcher(True)
            return

        self._save_full_rect_if_visible()

        prev_win = target_win
        if prev_win is not None and prev_win.pid == self.engine.own_pid:
            prev_win = self.engine.recent_windows[0] if self.engine.recent_windows else None
        self._launcher_prev_hwnd = prev_win.hwnd if prev_win else 0

        self.launcher_view.reset_for_open(prev_win)
        self._overlay_mode = "launcher"
        self._launcher_opened_ts = time.perf_counter()
        self._launcher_focus_retry_until = self._launcher_opened_ts + 0.25
        try:
            io = imgui.get_io()
            io.clear_input_keys()
            io.clear_events_queue()
        except Exception:
            pass

        if self._hwnd and not self._hidden:
            if getattr(self, "_native_frameless", None) is not None:
                self._native_frameless.min_size = (560, 360)
            if _u32.IsIconic(self._hwnd):
                _u32.ShowWindow(self._hwnd, _SW_RESTORE)
            _set_window_ime_enabled(self._hwnd, False)
            _apply_toolwindow_style(self._hwnd, topmost=True)
            ml, mt, mw, mh = _active_monitor_work_rect()
            lw, lh = 760, 500
            lx = ml + (mw - lw) // 2
            ly = mt + max(36, int(mh * 0.16))
            self._in_tray = False
            _u32.SetWindowPos(
                self._hwnd,
                _HWND_TOPMOST,
                lx,
                ly,
                lw,
                lh,
                _SWP_SHOWWINDOW | _SWP_FRAMECHANGED,
            )
            _u32.ShowWindow(self._hwnd, _SW_SHOW)
            _force_focus_window(self._hwnd)

    def open_clipboard_mode(self, target_win: WindowInfo | None) -> None:
        # Toggle off if Clipboard sidebar is already visible
        if self._overlay_mode == "clipboard" and not self.is_in_tray and not self._hidden:
            self.dismiss_launcher(True)
            return

        self._save_full_rect_if_visible()

        prev_win = target_win
        if prev_win is not None and prev_win.pid == self.engine.own_pid:
            prev_win = self.engine.recent_windows[0] if self.engine.recent_windows else None
        self._launcher_prev_hwnd = prev_win.hwnd if prev_win else 0

        self.clipboard_view.reset_for_open()
        self._overlay_mode = "clipboard"
        self._launcher_opened_ts = time.perf_counter()
        self._launcher_focus_retry_until = self._launcher_opened_ts + 0.25
        try:
            io = imgui.get_io()
            io.clear_input_keys()
            io.clear_events_queue()
        except Exception:
            pass

        if self._hwnd and not self._hidden:
            if getattr(self, "_native_frameless", None) is not None:
                self._native_frameless.min_size = (300, 320)
            if _u32.IsIconic(self._hwnd):
                _u32.ShowWindow(self._hwnd, _SW_RESTORE)
            _set_window_ime_enabled(self._hwnd, False)
            _apply_toolwindow_style(self._hwnd, topmost=True)
            ml, mt, mw, mh = _active_monitor_work_rect()
            cfg = self.clipboard.config
            cw = max(320, min(cfg.width, mw - 24))
            ch = max(360, min(mh, int(mh * cfg.height_percent / 100.0)))
            cx = (ml + 6) if cfg.dock == "left" else (ml + mw - cw - 6)
            cy = mt + max(0, (mh - ch) // 2)
            self._in_tray = False
            _u32.SetWindowPos(
                self._hwnd,
                _HWND_TOPMOST,
                cx,
                cy,
                cw,
                ch,
                _SWP_SHOWWINDOW | _SWP_FRAMECHANGED,
            )
            _u32.ShowWindow(self._hwnd, _SW_SHOW)
            _force_focus_window(self._hwnd)

    def exit_launcher_to_full(self, *, select_tab: str | None = None) -> None:
        self._overlay_mode = "full"
        if select_tab:
            self.tabs.select(select_tab)
        if self._hwnd and not self._hidden:
            if getattr(self, "_native_frameless", None) is not None:
                self._native_frameless.min_size = (int(self.min_size[0]), int(self.min_size[1]))
            if _u32.IsIconic(self._hwnd):
                _u32.ShowWindow(self._hwnd, _SW_RESTORE)
            _set_window_ime_enabled(self._hwnd, True)
            _apply_toolwindow_style(self._hwnd, topmost=False)
            ml, mt, mw, mh = _active_monitor_work_rect()
            _, _, sw, sh = self._saved_full_rect
            w = max(self.min_size[0], min(sw, mw))
            h = max(self.min_size[1], min(sh, mh))
            x = ml + max(0, (mw - w) // 2)
            y = mt + max(0, (mh - h) // 2)
            self._saved_full_rect = (x, y, w, h)
            self._in_tray = False
            _u32.SetWindowPos(
                self._hwnd,
                _HWND_NOTOPMOST,
                x,
                y,
                w,
                h,
                _SWP_SHOWWINDOW | _SWP_FRAMECHANGED,
            )
            _u32.ShowWindow(self._hwnd, _SW_SHOW)
            _force_focus_window(self._hwnd)

    def restore_from_tray(self) -> None:
        self.exit_launcher_to_full()

    def focus_clipboard_target(self) -> None:
        """Focus the most recent external window while keeping a pinned Clipboard sidebar visible."""
        target_hwnd = 0
        for w in self.engine.recent_windows:
            if w.hwnd and w.pid != self.engine.own_pid and _u32.IsWindow(wt.HWND(w.hwnd)):
                target_hwnd = w.hwnd
                break
        if not target_hwnd and self._launcher_prev_hwnd and _u32.IsWindow(wt.HWND(self._launcher_prev_hwnd)):
            target_hwnd = self._launcher_prev_hwnd
        if target_hwnd:
            self._launcher_prev_hwnd = target_hwnd
            try:
                _force_focus_window(target_hwnd)
            except Exception:
                try:
                    _u32.SetForegroundWindow(wt.HWND(target_hwnd))
                except Exception:
                    pass

    def dismiss_launcher(self, restore_prev_focus: bool = True) -> None:
        self._overlay_mode = "full"
        try:
            io = imgui.get_io()
            io.clear_input_keys()
            io.clear_events_queue()
        except Exception:
            pass
        self.hide_to_tray()
        if restore_prev_focus and self._launcher_prev_hwnd:
            try:
                _u32.SetForegroundWindow(self._launcher_prev_hwnd)
            except Exception:
                pass

    def on_second_instance(self) -> None:
        self.exit_launcher_to_full()

    def _toggle_remapper(self) -> None:
        new_state = not self.engine.remapper.enabled
        self.engine.set_remapper_enabled(new_state)
        self.app_cfg.remapper_enabled = new_state
        save_app_config(self.app_cfg, self.app_toml_path)
        self.toast(f"遥控器映射已{'开启' if new_state else '暂停'}", "ok" if new_state else "info")

    def _toggle_debouncer(self) -> None:
        new_state = not self.engine.debouncer.suppress_enabled
        self._on_debouncer_changed(self.engine.debouncer.threshold_ms, new_state)
        self.toast(f"主键盘双击拦截已{'开启' if new_state else '暂停'}", "ok" if new_state else "info")

    def _on_debouncer_changed(self, threshold_ms: int, enabled: bool) -> None:
        self.engine.set_debouncer_config(threshold_ms, enabled)
        self.app_cfg.debouncer_threshold_ms = threshold_ms
        self.app_cfg.debouncer_enabled = enabled
        save_app_config(self.app_cfg, self.app_toml_path)

    def _reset_local(self) -> None:
        self.engine.remapper.reset()
        self.toast("已重置为主键盘 (Local) 模式", "info")

    def _mode_badge_text(self) -> str:
        if self.engine.remapper.mode.is_remote():
            rem = self.engine.remapper.mode.remaining_timeout()
            return f"遥控器 {rem:.1f}s" if rem > 0 else "遥控器模式"
        return "主键盘"

    def _mode_badge_tone(self) -> str:
        return "info" if self.engine.remapper.mode.is_remote() else "ok"

    def _status_bar_text(self) -> str:
        if not self.engine.running:
            return "预览模式（未启动全局钩子）"
        parts = [
            f"钩子:{'OK' if self.engine.hook_ok else 'FAIL'}",
            f"RawInput:{'OK' if self.engine.raw_ok else 'FAIL'}",
            f"HID:{'OK' if self.engine.consumer_ok else 'WARN'}",
        ]
        if not self.engine.admin:
            parts.append("标准权限")
        return " · ".join(parts)

    def _status_bar_tone(self) -> str:
        if not self.engine.running:
            return "muted"
        if not (self.engine.hook_ok and self.engine.raw_ok):
            return "err"
        return "ok" if self.engine.admin else "warn"

    # ---------------- DesktopApp lifecycle hooks ----------------
    def on_tray_menu_items(self) -> list[tuple[str, object]]:
        remap_lbl = "暂停遥控器映射" if self.engine.remapper.enabled else "启用遥控器映射"
        deb_lbl = "暂停主键盘防抖" if self.engine.debouncer.suppress_enabled else "启用主键盘防抖"
        j_lbl = "关闭 j 键宏层" if self.enhancements_cfg.j_macro_enabled else "开启 j 键宏层"
        return [
            ("呼出快速启动器 (Pause)", lambda: self.open_launcher_mode(None)),
            ("呼出剪贴板侧边栏 (j+Tab)", lambda: self.open_clipboard_mode(None)),
            ("显示完整设置窗口", self.exit_launcher_to_full),
            ("-", None),
            (remap_lbl, self._toggle_remapper),
            (deb_lbl, self._toggle_debouncer),
            (j_lbl, self._toggle_j_macro),
            ("切换输入法指示器 (F13)", self._toggle_ime_manual_hidden),
            ("重置为主键盘模式", self._reset_local),
            ("-", None),
            ("重启 KeyDeck", self.request_restart),
            ("-", None),
        ]

    def request_restart(self) -> None:
        self.restart_requested = True
        self.request_exit()

    def on_pre_new_frame(self) -> None:
        self._startup_frame += 1
        if self._want_listener and not self.engine.running and self._startup_frame >= 2:
            self.engine.start()
            self.clipboard.start()

        self._btn_remap.variant = "accent" if self.engine.remapper.enabled else "default"
        self._btn_deb.variant = "accent" if self.engine.debouncer.suppress_enabled else "default"
        if self._start_in_tray and not self._tray_deferred_done:
            self._tray_deferred_done = True
            self.hide_to_tray()

        self.engine.poll_foreground()
        for evt in self.engine.drain_events():
            if evt.kind == "log":
                level, text = evt.payload
                self.console.append(text, level)
            elif evt.kind == "remote_flash":
                kind, ktoken = evt.payload
                self.tab_remote.on_remote_button_flashed(kind, ktoken)
            elif evt.kind == "capture":
                self.tab_remote.on_capture_result(evt.payload)
            elif evt.kind == "show_window":
                self.exit_launcher_to_full()
            elif evt.kind == "toggle_launcher":
                self.open_launcher_mode(evt.payload)
            elif evt.kind == "toggle_clipboard":
                self.open_clipboard_mode(evt.payload)

        now = time.perf_counter()
        in_overlay = self._overlay_mode in ("launcher", "clipboard")
        # Re-assert OS focus during the first 250ms after opening overlay
        if (
            in_overlay
            and not self.is_in_tray
            and not self._hidden
            and now < getattr(self, "_launcher_focus_retry_until", 0.0)
            and self._hwnd
        ):
            fg_hwnd = int(_u32.GetForegroundWindow() or 0)
            if fg_hwnd != self._hwnd:
                _force_focus_window(self._hwnd)

        # Auto-hide Launcher / Clipboard overlay when user clicks another window
        allow_blur = (
            self.launcher.config.auto_hide_on_blur
            if self._overlay_mode == "launcher"
            else (self.clipboard.config.auto_hide_on_blur and not self.clipboard_view.pinned_open)
        )
        if (
            in_overlay
            and allow_blur
            and not self.is_in_tray
            and not self._hidden
            and (now - self._launcher_opened_ts) > 0.45
        ):
            fg_hwnd = int(_u32.GetForegroundWindow() or 0)
            if self._hwnd and fg_hwnd and fg_hwnd != self._hwnd:
                if self._overlay_mode == "clipboard":
                    self.clipboard_view._dbg("BLUR_HIDE", fg=fg_hwnd, self_hwnd=self._hwnd)
                self.dismiss_launcher(False)

    def is_busy(self) -> bool:
        return (
            (self._overlay_mode != "full" and (time.perf_counter() - self._launcher_opened_ts) < 0.6)
            or self.engine.is_visual_busy()
            or self.dialogs.is_active()
        )

    def on_before_exit(self) -> None:
        save_app_config(self.app_cfg, self.app_toml_path)
        self.launcher_view.destroy()
        self.clipboard_view.destroy()
        self.clipboard.stop()
        self.engine.stop()

    def get_topbar_title(self) -> str:
        return "KeyDeck"

    def measure_topbar_left(self) -> float:
        return self.tabs.measure_tabs("pills")

    def render_topbar_left(self) -> None:
        self.tabs.render_tabs("pills")

    def measure_topbar_extra(self) -> float:
        return self.topbar_toolbar.measure_width()

    def render_topbar_extra(self) -> None:
        self.topbar_toolbar.render()

    def render_body(self) -> None:
        # Esc hides to system tray ONLY when no modal/popup, text input, or capture is active
        if (
            imgui.is_key_pressed(imgui.Key.escape, False)
            and not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
            and not imgui.get_io().want_text_input
            and self.engine.capture_mode == "none"
        ):
            self.hide_to_tray()

        sb_h = self.status_bar.measure_height()
        body_h = max(140.0, imgui.get_content_region_avail().y - sb_h - imgui.get_style().item_spacing.y)
        self.split.render(0.0, body_h)
        self.status_bar.render(height=sb_h)

    def _internal_render_gui(self) -> None:
        if self._overlay_mode == "full":
            super()._internal_render_gui()
            return
        vp = imgui.get_main_viewport()
        imgui.set_next_window_pos(vp.work_pos)
        imgui.set_next_window_size(vp.work_size)
        flags = (
            imgui.WindowFlags_.no_title_bar
            | imgui.WindowFlags_.no_resize
            | imgui.WindowFlags_.no_move
            | imgui.WindowFlags_.no_collapse
            | imgui.WindowFlags_.no_scrollbar
            | imgui.WindowFlags_.no_scroll_with_mouse
            | imgui.WindowFlags_.no_nav_inputs
        )
        imgui.push_style_var(imgui.StyleVar_.window_padding, ImVec2(14.0, 12.0))
        imgui.begin("##keydeck_overlay_root", None, flags)
        try:
            if self._overlay_mode == "launcher":
                self.launcher_view.render(self.theme, self.fonts)
            else:
                self.clipboard_view.render(self.theme, self.fonts)
            self.toasts.render(theme=self.theme)
        finally:
            imgui.end()
            imgui.pop_style_var()

    def render_modals(self) -> None:
        self.tab_remote.render_modals()
        self.tab_enhancer.render_modals()
        self.tab_hotstrings.render_modals()
        self.tab_launcher.render_modals()
        self.tab_clipboard.render_modals()
        self.tab_devices.render_modals()
        self.msg_dialog.render()
        self.palette.render()
