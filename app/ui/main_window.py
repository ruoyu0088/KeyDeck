"""Main DesktopApp window for Keyboard Studio (imgui-kit)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import shutil
import time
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
    force_focus_window,
    get_active_monitor_work_rect,
    set_toolwindow_style,
    set_window_ime_enabled,
)
from imgui_kit.win32 import get_window_rect, is_window_maximized

from ..core.app_log import get_log_path, init_app_log, log_event
from ..core.config_store import ConfigStore
from ..core.engine import KeyboardEngine
from ..core.enhancements_config import (
    EnhancementsConfig,
    describe_enhancer_hotkeys,
    load_enhancements_merged,
    save_enhancements_delta,
)
from ..core.keymap import ConfigError, WindowInfo
from ..core.toml_config import (
    AppConfig,
    RemapperProfile,
    create_default_profile,
    import_legacy_json,
    load_app_config,
    load_profile_merged,
    load_profile_toml,
    parse_profile_toml_text,
    save_app_config,
    save_profile_toml,
)
from ..clipboard.engine import ClipboardEngine
from ..launcher.provider import LauncherEngine
from ..screenshot.capture import capture_screenshot_session
from ..screenshot.config import (
    ScreenshotConfig,
    load_screenshot_config_merged,
    save_screenshot_config_delta,
)
from .clipboard_view import ClipboardOverlayView
from .launcher_view import LauncherOverlayView
from .nav_icons import make_nav_icon_fn, nav_tab_meta
from .screenshot_view import ScreenshotStudioView
from .tab_clipboard import ClipboardSettingsTab
from .tab_devices import DevicesAndMonitorTab
from .tab_enhancer import MainKbEnhancerTab
from .tab_hotstrings import HotstringsTab
from .tab_ime import ImeIndicatorTab
from .tab_launcher import LauncherSettingsTab
from .tab_remote import RemoteConfigTab
from .tab_screenshot import ScreenshotSettingsTab
from .tab_tester import MainKeyboardTesterTab
from .toml_editor_panel import TomlEditorPanel

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_comctl32 = ctypes.WinDLL("comctl32", use_last_error=True)
_LRESULT = ctypes.c_ssize_t
_SUBCLASSPROC = ctypes.WINFUNCTYPE(
    _LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, ctypes.c_size_t, ctypes.c_size_t
)
_comctl32.SetWindowSubclass.argtypes = [wt.HWND, _SUBCLASSPROC, ctypes.c_size_t, ctypes.c_size_t]
_comctl32.SetWindowSubclass.restype = wt.BOOL
_comctl32.RemoveWindowSubclass.argtypes = [wt.HWND, _SUBCLASSPROC, ctypes.c_size_t]
_comctl32.RemoveWindowSubclass.restype = wt.BOOL
_comctl32.DefSubclassProc.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_comctl32.DefSubclassProc.restype = _LRESULT
_WNDPROC_DIAG_ID = 0x4B4401

_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_FRAMECHANGED = 0x0020
_SWP_SHOWWINDOW = 0x0040
_SW_SHOW = 5
_SW_RESTORE = 9

_u32.SetWindowPos.argtypes = [
    wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT
]
_u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
_u32.IsIconic.argtypes = [wt.HWND]
_u32.IsIconic.restype = wt.BOOL
_u32.GetForegroundWindow.restype = wt.HWND
_u32.SetForegroundWindow.argtypes = [wt.HWND]

APP_ID = "KeyDeck.DesktopApp"
APP_TITLE = "KeyDeck · 键盘助手"


class KeyboardStudioApp(DesktopApp):
    def __init__(
        self,
        *,
        configs_dir: Path | None = None,
        config_dir: str | Path | None = None,
        initial_theme: str | None = None,
        start_listener: bool = True,
        start_in_tray: bool = False,
        single_instance: bool = True,
        enable_ime_thread: bool = True,
    ) -> None:
        repo_configs_dir = (Path(__file__).resolve().parents[2] / "configs").resolve()
        if configs_dir is not None:
            self.config_store = ConfigStore.single_dir(configs_dir)
            data_dir = self.config_store.user_dir.parent / "data"
        else:
            self.config_store = ConfigStore.resolve(repo_configs_dir, cli_config_dir=config_dir)
            data_dir = repo_configs_dir.parent / "data"
        self.config_store.ensure_user_dir()
        self.data_dir = data_dir.resolve()
        init_app_log(self.data_dir)
        log_event(
            "APP",
            "INIT",
            repo_dir=str(self.config_store.repo_dir),
            user_dir=str(self.config_store.user_dir),
            direct_repo=self.config_store.is_direct_repo_mode,
        )
        self.configs_dir = self.config_store.user_dir
        self.app_toml_path = self.config_store.write_path("app.toml")
        self.enhancements_toml_path = self.config_store.read_path("enhancements.toml")
        self.app_cfg: AppConfig = load_app_config(self.config_store.read_path("app.toml"))
        self.enhancements_cfg: EnhancementsConfig = load_enhancements_merged(
            *self.config_store.read_pair("enhancements.toml")
        )
        self.screenshot_cfg: ScreenshotConfig = load_screenshot_config_merged(
            *self.config_store.read_pair("screenshot.toml")
        )
        self._start_in_tray = start_in_tray
        self._tray_deferred_done = False
        self._want_listener = start_listener
        self._startup_frame = 0
        self._overlay_mode: str = "full"  # "full" | "launcher" | "clipboard" | "screenshot"
        self._return_overlay_mode: str | None = None
        self._saved_full_rect: tuple[int, int, int, int] = (120, 90, 1360, 790)
        self._full_min_size: tuple[int, int] = (940, 620)
        self._launcher_opened_ts: float = 0.0
        self._launcher_prev_hwnd: int = 0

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

        # Native large font variant (+3px) for Launcher search input via imgui-kit FontManager
        self.fonts.register_ui_variant("launcher_input", delta_px=3.0)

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
            config_store=self.config_store,
            on_log=self.engine._emit_log,
        )
        self.engine.set_launcher_hotkey(self.launcher.config.enabled, self.launcher.config.hotkey)
        self.launcher_view = LauncherOverlayView(
            launcher=self.launcher,
            on_open_full_ui=lambda: self.exit_launcher_to_full(select_tab="launcher", remember_return=True),
            on_dismiss=self.dismiss_launcher,
            toast=self._toast_proxy,
        )
        self.clipboard = ClipboardEngine(
            self.configs_dir,
            data_dir,
            config_store=self.config_store,
            on_log=self.engine._emit_log,
        )
        self.launcher.clipboard_provider = self.clipboard.store.list_recent
        self.engine.set_clipboard_hotkey(self.clipboard.config.enabled, self.clipboard.config.hotkey)
        self.clipboard_view = ClipboardOverlayView(
            clipboard=self.clipboard,
            on_open_full_ui=lambda: self.exit_launcher_to_full(select_tab="clipboard", remember_return=True),
            on_dismiss=self.dismiss_launcher,
            on_focus_target=self.focus_clipboard_target,
            toast=self._toast_proxy,
        )
        self.screenshot_view = ScreenshotStudioView(
            get_config=lambda: self.screenshot_cfg,
            on_config_changed=self._save_screenshot_cfg,
            on_open_full_ui=lambda: self.exit_launcher_to_full(select_tab="screenshot", remember_return=True),
            on_dismiss=lambda: self.dismiss_launcher(False),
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
        self.tab_screenshot = ScreenshotSettingsTab(
            get_config=lambda: self.screenshot_cfg,
            on_changed=self._save_screenshot_cfg,
            on_start_capture=self.open_screenshot_mode,
            on_open_toml_file=self._open_all_toml_editor,
            get_toml_path=lambda: self.config_store.read_path("screenshot.toml"),
            get_hotkey_text=lambda: describe_enhancer_hotkeys(self.enhancements_cfg, "screenshot"),
            on_open_enhancer=lambda: self.tabs.select("enhancer"),
            toast=self._toast_proxy,
        )
        self.toml_panel = TomlEditorPanel(
            configs_dir=self.configs_dir,
            config_store=self.config_store,
            on_saved=self._save_any_toml_file,
            on_reload_rel=self._reload_config_rel,
            toast=self._toast_proxy,
        )

        def _nav_item(key: str, renderer) -> TabItem:
            lbl, desc = nav_tab_meta(key)
            return TabItem(
                key,
                lbl,
                renderer,
                icon=make_nav_icon_fn(key),
                short_label=lbl,
                tooltip=desc,
            )

        self.tabs = TabControl(
            "##main_tabs",
            [
                _nav_item("remote", lambda: self.tab_remote.render(self.theme, self.fonts)),
                _nav_item("tester", lambda: self.tab_tester.render(self.theme, self.fonts)),
                _nav_item("enhancer", lambda: self.tab_enhancer.render(self.theme)),
                _nav_item("hotstrings", lambda: self.tab_hotstrings.render(self.theme)),
                _nav_item("ime", lambda: self.tab_ime.render(self.theme, self.fonts)),
                _nav_item("launcher", lambda: self.tab_launcher.render(self.theme)),
                _nav_item("clipboard", lambda: self.tab_clipboard.render(self.theme)),
                _nav_item("screenshot", lambda: self.tab_screenshot.render(self.theme)),
                _nav_item("toml", lambda: self.toml_panel.render(self.theme)),
                _nav_item("devices", lambda: self.tab_devices.render(self.theme)),
            ],
            active_key="remote",
            group_every=4,
            fkey_shortcuts=True,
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
                self._status_bar_esc_hint,
            ],
        )

        self._base_palette_commands: list[CommandItem] = [
            CommandItem("tab_remote", "切换到「遥控器」标签页 · Switch to Remote Tab", lambda: self.tabs.select("remote"), category="标签页 / Tabs", shortcut="F1", keywords="tab remote g20s keymap"),
            CommandItem("tab_tester", "切换到「防抖」标签页 · Switch to Debouncer & Tester Tab", lambda: self.tabs.select("tester"), category="标签页 / Tabs", shortcut="F2", keywords="tab tester debounce chatter"),
            CommandItem("tab_enhancer", "切换到「增强」标签页 · Switch to Enhancer & Hotkeys Tab", lambda: self.tabs.select("enhancer"), category="标签页 / Tabs", shortcut="F3", keywords="tab enhancer macro hotkey f13"),
            CommandItem("tab_hotstrings", "切换到「短语」标签页 · Switch to Hotstrings Tab", lambda: self.tabs.select("hotstrings"), category="标签页 / Tabs", shortcut="F4", keywords="tab hotstrings snippet text expand"),
            CommandItem("tab_ime", "切换到「输入法」标签页 · Switch to IME Indicator Tab", lambda: self.tabs.select("ime"), category="标签页 / Tabs", shortcut="F5", keywords="tab ime input method badge"),
            CommandItem("tab_launcher", "切换到「启动器」标签页 · Switch to Launcher Settings Tab", lambda: self.tabs.select("launcher"), category="标签页 / Tabs", shortcut="F6", keywords="tab launcher search favorites"),
            CommandItem("tab_clipboard", "切换到「剪贴板」标签页 · Switch to Clipboard Settings Tab", lambda: self.tabs.select("clipboard"), category="标签页 / Tabs", shortcut="F7", keywords="tab clipboard ditto history"),
            CommandItem("tab_screenshot", "切换到「截图」标签页 · Switch to Screenshot & OCR Settings Tab", lambda: self.tabs.select("screenshot"), category="标签页 / Tabs", shortcut="F8", keywords="tab screenshot ocr capture"),
            CommandItem("tab_toml", "切换到「TOML」标签页 · Switch to TOML Config Editor Tab", lambda: self.tabs.select("toml"), category="标签页 / Tabs", shortcut="F9", keywords="tab toml config editor"),
            CommandItem("tab_devices", "切换到「设备」标签页 · Switch to Devices & Monitor Tab", lambda: self.tabs.select("devices"), category="标签页 / Tabs", shortcut="F10", keywords="tab devices hid rawinput"),
            CommandItem("open_launcher", "呼出快速启动器 · Open Quick Launcher", lambda: self.open_launcher_mode(None), category="启动器 / Launcher", shortcut="Pause", keywords="search run"),
            CommandItem("open_clipboard", "呼出剪贴板侧边栏 · Open Clipboard Manager", lambda: self.open_clipboard_mode(None), category="剪贴板 / Clipboard", shortcut="j+Tab", keywords="ditto copy paste"),
            CommandItem("open_screenshot", "屏幕截图工作区 · Screenshot Studio", self.open_screenshot_mode, category="截图 / Screenshot", keywords="capture snip ocr"),
            CommandItem("open_debug_log", "打开运行调试日志 · Open keydeck.log", self._open_debug_log_file, category="调试 / Debug", keywords="log debug keydeck"),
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
        ]
        self.palette = CommandPalette(
            "##studio_palette",
            self._build_palette_commands(),
            width=640.0,
        )

    # ---------------- Profile & settings management ----------------
    def _toast_proxy(self, message: str, tone: str = "info") -> None:
        log_event("TOAST", message, level=tone)
        self.toast(message, tone)  # type: ignore[arg-type]

    def _open_debug_log_file(self) -> None:
        import os
        p = get_log_path() or (self.data_dir / "keydeck.log")
        if p.exists():
            try:
                os.startfile(str(p))  # type: ignore[attr-defined]
                return
            except Exception:
                pass
        self._toast_proxy(f"日志文件位置: {p}", "info")

    def _list_profile_files(self) -> list[Path]:
        non_profiles = {
            "app.toml",
            "enhancements.toml",
            "launcher.toml",
            "favorites.toml",
            "win_settings.toml",
            "launcher_mru.toml",
            "launcher_topmost.toml",
            "external_commands.toml",
            "clipboard.toml",
            "clips.toml",
            "screenshot.toml",
        }
        merged = self.config_store.list_toml_files(
            recursive=False,
            exclude_names=non_profiles,
        )
        files = [p for _rel, p in merged]
        if not files:
            default_path = self.config_store.write_path("default.toml")
            save_profile_toml(create_default_profile(default_path), default_path)
            files = [default_path]
        return files

    def _load_initial_profile(self) -> RemapperProfile:
        rel = self.app_cfg.active_profile
        repo_p, local_p = self.config_store.read_pair(rel)
        if repo_p is None and local_p is None:
            files = self._list_profile_files()
            rel = files[0].name
            repo_p, local_p = self.config_store.read_pair(rel)
            self.app_cfg.active_profile = rel
            save_app_config(self.app_cfg, self.app_toml_path)
        try:
            return load_profile_merged(
                repo_p, local_p, base_dir=self.config_store.handlers_search_dirs()
            )
        except ConfigError:
            prof = create_default_profile(self.config_store.write_path("default.toml"))
            save_profile_toml(prof)
            return prof

    def _save_and_apply_profile(self, message: str = "") -> None:
        try:
            rel = (
                self.config_store.rel_path(self.profile.path)
                if self.profile.path is not None
                else "default.toml"
            )
            dst = self.config_store.write_path(rel)
            save_profile_toml(self.profile, dst)
            self.engine.apply_profile(
                self.profile,
                base_dir=self.config_store.handlers_search_dirs(),
                reload_handlers=True,
            )
            if message:
                self.toast(message, "ok")
        except ConfigError as exc:
            self.toast(f"保存/应用配置失败: {exc}", "err")

    def _switch_profile(self, path: Path) -> None:
        try:
            rel = self.config_store.rel_path(path)
            repo_p, local_p = self.config_store.read_pair(rel)
            prof = load_profile_merged(
                repo_p, local_p, base_dir=self.config_store.handlers_search_dirs()
            )
            self.engine.apply_profile(
                prof,
                base_dir=self.config_store.handlers_search_dirs(),
                reload_handlers=True,
            )
            self.profile = prof
            self.app_cfg.active_profile = path.name
            save_app_config(self.app_cfg, self.app_toml_path)
            self.toast(f"已切换到方案「{prof.name}」", "ok")
        except ConfigError as exc:
            self.toast(f"切换方案失败: {exc}", "err")

    def _create_new_profile(self, name: str) -> None:
        safe = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in name).strip("_") or "custom"
        rel = f"{safe}.toml"
        if self.config_store.read_path(rel).exists():
            self.toast(f"文件 {rel} 已存在", "warn")
            return
        path = self.config_store.write_path(rel)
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
        while self.config_store.read_path(f"{base}_copy{idx}.toml").exists():
            idx += 1
        dst = self.config_store.write_path(f"{base}_copy{idx}.toml")
        if self.profile.path and self.profile.path.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.profile.path, dst)
        else:
            save_profile_toml(self.profile, dst)
        prof = load_profile_toml(dst, base_dir=self.config_store.handlers_search_dirs())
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
        rel = self.config_store.rel_path(target)
        kind = self.config_store.source_kind(rel)
        if kind == "default":
            self.toast(f"{target.name} 是仓库默认方案，无法删除", "warn")
            return

        def _do_delete() -> None:
            try:
                self.config_store.write_path(rel).unlink(missing_ok=True)
            except OSError as exc:
                self.toast(f"删除失败: {exc}", "err")
                return
            remaining = self._list_profile_files()
            self._switch_profile(remaining[0])
            self.tab_remote.sync_after_profile_change()
            if kind == "override":
                self.toast(f"已删除 {target.name} 的本地覆盖（已还原为仓库默认）", "info")
            else:
                self.toast(f"已删除方案 {target.name}", "info")

        prompt = (
            f"确定要删除方案「{self.profile.name}」({target.name}) 的本地覆盖并还原默认吗？"
            if kind == "override"
            else f"确定要删除方案「{self.profile.name}」({target.name}) 吗？"
        )
        self.msg_dialog.confirm(
            "删除方案",
            prompt,
            danger=True,
            confirm_label="删除",
            on_confirm=_do_delete,
        )

    def _open_import_json_dialog(self) -> None:
        legacy_dir = self.config_store.repo_dir.parent / "legacy"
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
            rel = f"{src.stem}.toml"
            idx = 1
            while self.config_store.read_path(rel).exists():
                rel = f"{src.stem}_{idx}.toml"
                idx += 1
            dst = self.config_store.write_path(rel)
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

    def _build_palette_commands(self) -> list[CommandItem]:
        """Combine static bilingual commands with dynamic per-file TOML edit commands."""
        items = list(self._base_palette_commands)
        self.toml_panel.refresh_file_list()
        for entry in self.toml_panel._files:
            tag_part = f"（{entry.short_tag}）" if entry.short_tag else ""
            title = f"编辑 {entry.rel_name}{tag_part} · Edit {entry.rel_name}"
            kw = f"toml config edit {entry.rel_name} {entry.section} {entry.short_tag} {entry.desc}"
            items.append(
                CommandItem(
                    id=f"edit_toml:{entry.rel_name}",
                    title=title,
                    action=lambda p=entry.path: self._open_all_toml_editor(p),
                    category="TOML / Config",
                    keywords=kw,
                )
            )
        return items

    def _open_all_toml_editor(self, path: Path | None = None) -> None:
        self.toml_panel.refresh_file_list()
        if path is not None and path.exists():
            self.toml_panel.select_file(path)
        self.tabs.select("toml")

    def _reload_config_rel(self, rel: str) -> str:
        rel_low = rel.lower()
        non_profiles = {
            "app.toml",
            "enhancements.toml",
            "launcher.toml",
            "favorites.toml",
            "win_settings.toml",
            "launcher_mru.toml",
            "launcher_topmost.toml",
            "external_commands.toml",
            "clipboard.toml",
            "clips.toml",
            "screenshot.toml",
        }
        if "/" not in rel_low and rel_low not in non_profiles:
            repo_p, local_p = self.config_store.read_pair(rel)
            if self.profile.path and self.profile.path.name.lower() == rel_low:
                self.profile = load_profile_merged(
                    repo_p, local_p, base_dir=self.config_store.handlers_search_dirs()
                )
                self.engine.apply_profile(
                    self.profile,
                    base_dir=self.config_store.handlers_search_dirs(),
                    reload_handlers=True,
                )
                self.tab_remote.sync_after_profile_change()
            return f"遥控器方案 {Path(rel).name} 已合并重载"

        if rel_low == "enhancements.toml":
            self.enhancements_toml_path = self.config_store.read_path("enhancements.toml")
            self.enhancements_cfg = load_enhancements_merged(
                *self.config_store.read_pair("enhancements.toml")
            )
            self.engine.apply_enhancements(self.enhancements_cfg)
            return "主键盘增强配置已合并并热生效"

        if rel_low == "app.toml":
            self.app_cfg = load_app_config(self.config_store.read_path("app.toml"))
            self.engine.set_remapper_enabled(self.app_cfg.remapper_enabled)
            self.engine.set_debouncer_config(
                self.app_cfg.debouncer_threshold_ms, self.app_cfg.debouncer_enabled
            )
            return "应用配置已热生效"

        if rel_low in ("clipboard.toml", "clips.toml"):
            msg = self.clipboard.reload_all()
            self._sync_clipboard_hotkey()
            return msg

        if rel_low == "screenshot.toml":
            self.screenshot_cfg = load_screenshot_config_merged(
                *self.config_store.read_pair("screenshot.toml")
            )
            return "截图配置 screenshot.toml 已重载"

        msg = self.launcher.reload_all()
        self.tab_launcher._hotkey_buf = self.launcher.config.hotkey
        self._sync_launcher_hotkey()
        return msg

    def _save_any_toml_file(self, path: Path, text: str) -> tuple[bool, str]:
        try:
            rel = self.config_store.rel_path(path)
            dst = path.resolve()
            is_local_file = (
                not self.config_store.is_direct_repo_mode
                and dst == self.config_store.user_path(rel).resolve()
            )
            where_lbl = "本地增量" if is_local_file else "仓库默认"
            rel_low = rel.lower()
            non_profiles = {
                "app.toml",
                "enhancements.toml",
                "launcher.toml",
                "favorites.toml",
                "win_settings.toml",
                "launcher_mru.toml",
                "launcher_topmost.toml",
                "external_commands.toml",
                "clipboard.toml",
                "clips.toml",
                "screenshot.toml",
            }
            is_remote_profile = "/" not in rel_low and rel_low not in non_profiles

            # If user cleared all non-comment content in a local override file, delete it cleanly
            has_content = any(
                ln.strip() and not ln.strip().startswith("#")
                for ln in text.splitlines()
            )
            if is_local_file and not has_content and self.config_store.has_repo_default(rel):
                dst.unlink(missing_ok=True)
                msg = self._reload_config_rel(rel)
                self.toml_panel.refresh_file_list()
                self.toml_panel.select_file(dst)
                return True, f"本地增量 {rel} 内容为空，已移除并回退默认 · {msg}"

            if is_remote_profile:
                prev_text = dst.read_text(encoding="utf-8") if dst.exists() else None
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(text, encoding="utf-8")
                try:
                    repo_p, local_p = self.config_store.read_pair(rel)
                    parsed = load_profile_merged(
                        repo_p,
                        local_p,
                        base_dir=self.config_store.handlers_search_dirs(),
                    )
                except Exception:
                    if prev_text is None:
                        dst.unlink(missing_ok=True)
                    else:
                        dst.write_text(prev_text, encoding="utf-8")
                    raise
                if self.profile.path and self.profile.path.name.lower() == rel_low:
                    self.profile = parsed
                    self.engine.apply_profile(
                        self.profile,
                        base_dir=self.config_store.handlers_search_dirs(),
                        reload_handlers=True,
                    )
                    self.tab_remote.sync_after_profile_change()
                self.toml_panel.refresh_file_list()
                self.toml_panel.select_file(dst)
                return True, f"遥控器方案 {dst.name} 已保存到{where_lbl}并热生效"

            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(text, encoding="utf-8")
            msg = self._reload_config_rel(rel)
            self.toml_panel.refresh_file_list()
            self.toml_panel.select_file(dst)
            return True, f"已保存 {rel}（{where_lbl}）· {msg}"
        except Exception as exc:
            return False, f"保存/校验失败: {exc}"

    def _apply_raw_toml_profile(self, parsed: RemapperProfile) -> None:
        self.profile = parsed
        self._save_and_apply_profile()
        self.tab_remote.sync_after_profile_change()

    # ---------------- Quick toggles & status ----------------
    def _save_and_apply_enhancements(self, message: str = "") -> None:
        dst = self.config_store.write_path("enhancements.toml")
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("enhancements.toml")
        save_enhancements_delta(self.enhancements_cfg, repo, dst)
        self.enhancements_toml_path = self.config_store.read_path("enhancements.toml")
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

    def _install_wndproc_diag(self) -> None:
        """Install a passive Win32 subclass on KeyDeck's HWND to trace Enter/Focus delivery in Launcher."""
        if not self._hwnd or getattr(self, "_wndproc_diag_cb", None) is not None:
            return
        _MSG_NAMES = {
            0x0100: "WM_KEYDOWN",
            0x0101: "WM_KEYUP",
            0x0102: "WM_CHAR",
            0x0104: "WM_SYSKEYDOWN",
        }

        def _proc(hwnd: int, msg: int, wp: int, lp: int, _uid: int, _ref: int) -> int:
            try:
                if self._overlay_mode == "launcher":
                    mname = _MSG_NAMES.get(msg)
                    if mname is not None and wp in (0x0D, 0xE5):
                        log_event(
                            "WNDPROC",
                            mname,
                            wp=hex(int(wp)),
                            scan=hex((int(lp) >> 16) & 0xFF),
                            ext=bool((int(lp) >> 24) & 1),
                            prev_down=bool((int(lp) >> 30) & 1),
                            hwnd=int(hwnd),
                        )
                    elif msg == 0x0007:
                        log_event("WNDPROC", "WM_SETFOCUS", from_hwnd=int(wp), hwnd=int(hwnd))
                    elif msg == 0x0008:
                        log_event("WNDPROC", "WM_KILLFOCUS", to_hwnd=int(wp), hwnd=int(hwnd))
            except Exception:
                pass
            return _comctl32.DefSubclassProc(hwnd, msg, wp, lp)

        cb = _SUBCLASSPROC(_proc)
        if _comctl32.SetWindowSubclass(self._hwnd, cb, _WNDPROC_DIAG_ID, 0):
            self._wndproc_diag_cb = cb

    def _remove_wndproc_diag(self) -> None:
        cb = getattr(self, "_wndproc_diag_cb", None)
        if cb is not None and self._hwnd:
            try:
                _comctl32.RemoveWindowSubclass(self._hwnd, cb, _WNDPROC_DIAG_ID)
            except Exception:
                pass
            self._wndproc_diag_cb = None

    def on_post_init(self) -> None:
        self._launcher_focus_retry_until: float = 0.0
        self._wndproc_diag_cb = None
        if self._hwnd and not self._hidden:
            self._install_wndproc_diag()
            set_toolwindow_style(self._hwnd, toolwindow=True, topmost=False)
            if self._start_in_tray:
                self._tray_deferred_done = True
                self.hide_to_tray()
            else:
                ml, mt, mw, mh = get_active_monitor_work_rect()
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
                force_focus_window(self._hwnd)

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
                if r is not None and r[2] >= self._full_min_size[0]:
                    self._saved_full_rect = r

    def _apply_overlay_window(self, mode: str) -> None:
        """Position and show the window for *mode* ('launcher' | 'clipboard' | 'screenshot')."""
        self._overlay_mode = mode
        self._launcher_opened_ts = time.perf_counter()
        self._launcher_focus_retry_until = self._launcher_opened_ts + 0.25
        self.clear_input_state()
        if not (self._hwnd and not self._hidden):
            return
        if _u32.IsIconic(self._hwnd):
            _u32.ShowWindow(self._hwnd, _SW_RESTORE)
        ml, mt, mw, mh = get_active_monitor_work_rect()
        if mode == "screenshot":
            self.set_min_size(760, 480)
            set_window_ime_enabled(self._hwnd, True)
            set_toolwindow_style(self._hwnd, toolwindow=True, topmost=True)
            w = max(840, int(mw * 0.88))
            h = max(560, int(mh * 0.88))
            x = ml + (mw - w) // 2
            y = mt + (mh - h) // 2
        elif mode == "clipboard":
            self.set_min_size(300, 320)
            set_window_ime_enabled(self._hwnd, False)
            set_toolwindow_style(self._hwnd, toolwindow=True, topmost=True)
            cfg = self.clipboard.config
            w = max(320, min(cfg.width, mw - 24))
            h = max(360, min(mh, int(mh * cfg.height_percent / 100.0)))
            x = (ml + 6) if cfg.dock == "left" else (ml + mw - w - 6)
            y = mt + max(0, (mh - h) // 2)
        else:  # launcher
            self.set_min_size(480, 320)
            set_window_ime_enabled(self._hwnd, False)
            set_toolwindow_style(self._hwnd, toolwindow=True, topmost=True)
            lcfg = self.launcher.config
            w = max(480, min(int(lcfg.width), mw - 32))
            h = max(320, min(int(lcfg.height), mh - 48))
            x = ml + (mw - w) // 2
            y = mt + max(36, int(mh * 0.16))
        self._in_tray = False
        _u32.SetWindowPos(
            self._hwnd,
            _HWND_TOPMOST,
            x,
            y,
            w,
            h,
            _SWP_SHOWWINDOW | _SWP_FRAMECHANGED,
        )
        _u32.ShowWindow(self._hwnd, _SW_SHOW)
        force_focus_window(self._hwnd)

    def resume_overlay(self, mode: str) -> None:
        """Return to a previous overlay ('launcher' | 'clipboard' | 'screenshot') preserving its exact state."""
        self._return_overlay_mode = None
        if mode == "screenshot" and self.screenshot_view.session is None:
            self.hide_to_tray()
            return
        log_event("UI", "RESUME_OVERLAY", mode=mode)
        self._save_full_rect_if_visible()
        if mode == "launcher":
            self.launcher_view._input_ver += 1
            self.launcher_view._want_focus = True
            self.launcher_view._focus_after_frames = 1
        elif mode == "clipboard":
            self.clipboard_view._input_ver += 1
            self.clipboard_view._want_focus = True
            self.clipboard_view._focus_after_frames = 1
        self._apply_overlay_window(mode)

    def open_launcher_mode(self, target_win: WindowInfo | None) -> None:
        log_event("UI", "OPEN_LAUNCHER", prev_mode=self._overlay_mode, in_tray=self.is_in_tray)
        self._return_overlay_mode = None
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
        self._apply_overlay_window("launcher")

    def _save_screenshot_cfg(self, message: str = "") -> None:
        dst = self.config_store.write_path("screenshot.toml")
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("screenshot.toml")
        save_screenshot_config_delta(self.screenshot_cfg, repo, dst)
        if message:
            self.toast(message, "ok")

    def open_screenshot_mode(self) -> None:
        if not self.screenshot_cfg.enabled:
            self._toast_proxy("截图工作区已在设置中禁用", "warn")
            return
        log_event("UI", "OPEN_SCREENSHOT", prev_mode=self._overlay_mode, in_tray=self.is_in_tray)
        self._return_overlay_mode = None
        self._save_full_rect_if_visible()

        # Briefly hide KeyDeck window if currently visible so it doesn't appear in the screenshot
        if self._hwnd and not self._hidden and not self.is_in_tray:
            self.hide_to_tray()
            time.sleep(0.08)

        session = capture_screenshot_session(
            self.screenshot_cfg,
            exclude_pid=self.engine.own_pid,
        )
        self.screenshot_view.load_session(session)
        self._apply_overlay_window("screenshot")

    def open_clipboard_mode(self, target_win: WindowInfo | None) -> None:
        log_event("UI", "OPEN_CLIPBOARD", prev_mode=self._overlay_mode, in_tray=self.is_in_tray)
        self._return_overlay_mode = None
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
        self._apply_overlay_window("clipboard")

    def exit_launcher_to_full(
        self,
        *,
        select_tab: str | None = None,
        remember_return: bool = False,
    ) -> None:
        prev_mode = self._overlay_mode
        if remember_return and prev_mode in ("launcher", "clipboard", "screenshot"):
            self._return_overlay_mode = prev_mode
        else:
            self._return_overlay_mode = None
        self._overlay_mode = "full"
        if select_tab:
            self.tabs.select(select_tab)
        if self._hwnd and not self._hidden:
            self.set_min_size(*self._full_min_size)
            if _u32.IsIconic(self._hwnd):
                _u32.ShowWindow(self._hwnd, _SW_RESTORE)
            set_window_ime_enabled(self._hwnd, True)
            set_toolwindow_style(self._hwnd, toolwindow=True, topmost=False)
            ml, mt, mw, mh = get_active_monitor_work_rect()
            _, _, sw, sh = self._saved_full_rect
            w = max(self._full_min_size[0], min(sw, mw))
            h = max(self._full_min_size[1], min(sh, mh))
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
            force_focus_window(self._hwnd)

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
                force_focus_window(target_hwnd)
            except Exception:
                try:
                    _u32.SetForegroundWindow(wt.HWND(target_hwnd))
                except Exception:
                    pass

    def dismiss_launcher(self, restore_prev_focus: bool = True) -> None:
        log_event("UI", "DISMISS_OVERLAY", mode=self._overlay_mode, restore=restore_prev_focus, prev_hwnd=self._launcher_prev_hwnd)
        self._overlay_mode = "full"
        self._return_overlay_mode = None
        self.clear_input_state()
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

    def _status_bar_esc_hint(self) -> str:
        names = {
            "screenshot": "截图工作区",
            "launcher": "启动器",
            "clipboard": "剪贴板",
        }
        ret = self._return_overlay_mode
        if ret in names:
            return f"Esc 返回{names[ret]} · Ctrl+K 命令面板"
        return "Esc 进托盘 · Ctrl+K 命令面板"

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
            ("屏幕截图工作区", self.open_screenshot_mode),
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

    def request_exit(self, *, force: bool = False) -> None:
        """Confirm before exiting when the main window is visible (prevents accidental X clicks)."""
        if force or getattr(self, "restart_requested", False) or self.is_in_tray or self._hidden:
            super().request_exit()
            return
        self.msg_dialog.confirm(
            "确认退出 KeyDeck",
            "确定要彻底关闭 KeyDeck 吗？\n\n"
            "关闭后全局快捷键、防抖、启动器与剪贴板监听都会停止。\n"
            "（如果只是想收起窗口，按 Esc 可直接隐藏到系统托盘）",
            danger=True,
            confirm_label="确认退出",
            on_confirm=lambda: self.request_exit(force=True),
        )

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
            elif evt.kind == "screenshot":
                self.open_screenshot_mode()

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
                force_focus_window(self._hwnd)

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
            self._overlay_mode != "full"
            or self.engine.is_visual_busy()
            or self.dialogs.is_active()
        )

    def on_before_exit(self) -> None:
        self._remove_wndproc_diag()
        save_app_config(self.app_cfg, self.app_toml_path)
        self.launcher_view.destroy()
        self.clipboard_view.destroy()
        self.clipboard.stop()
        self.engine.stop()

    def get_topbar_title(self) -> str:
        return "KeyDeck"

    def measure_topbar_left(self) -> float:
        return self.tabs.measure_width("icon_compact")

    def render_topbar_left(self) -> None:
        self.tabs.render_tabs("icon_compact", theme=self.theme)

    def measure_topbar_extra(self) -> float:
        return self.topbar_toolbar.measure_width()

    def render_topbar_extra(self) -> None:
        self.topbar_toolbar.render()

    def render_body(self) -> None:
        io = imgui.get_io()
        no_popup = not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)

        # Ctrl+K opens CommandPalette even when CodeEditor or another input is focused
        if (
            no_popup
            and io.key_ctrl
            and not io.key_alt
            and not io.key_shift
            and imgui.is_key_pressed(imgui.Key.k, False)
        ):
            self.palette.set_commands(self._build_palette_commands())
            self.palette.open()

        # F1..F10 switch main settings tabs quickly (via imgui-kit TabControl)
        if no_popup and self.engine.capture_mode == "none":
            self.tabs.handle_fkey_shortcuts()

        # Esc returns to the previous overlay (if entered via F1/gear) or hides to system tray
        if (
            imgui.is_key_pressed(imgui.Key.escape, False)
            and no_popup
            and not io.want_text_input
            and self.engine.capture_mode == "none"
        ):
            if self._return_overlay_mode:
                self.resume_overlay(self._return_overlay_mode)
            else:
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
            elif self._overlay_mode == "screenshot":
                self.screenshot_view.render(self.theme, self.fonts)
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
