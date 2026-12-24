"""Tab 3: Raw Input device inspector, live signal monitor, and optional TOML viewer modal."""

from __future__ import annotations

from typing import Callable

from imgui_bundle import imgui
from imgui_kit import (
    Card,
    CodeEditor,
    Column,
    DataTable,
    FormGrid,
    ModalDialog,
    ThemePalette,
    accent_button,
)

from ..core.engine import KeyboardEngine
from ..core.keymap import ConfigError
from ..core.toml_config import RemapperProfile, parse_profile_toml_text, serialize_profile_toml
from ..core.win32_input import RawDeviceInfo


class DevicesAndMonitorTab:
    def __init__(
        self,
        *,
        engine: KeyboardEngine,
        get_profile: Callable[[], RemapperProfile],
        on_bind_remote_token: Callable[[str], None],
        on_apply_raw_toml: Callable[[RemapperProfile], None],
        toast: Callable[[str, str], None],
    ) -> None:
        self.engine = engine
        self.get_profile = get_profile
        self.on_bind_remote_token = on_bind_remote_token
        self.on_apply_raw_toml = on_apply_raw_toml
        self.toast = toast

        self.devices: list[RawDeviceInfo] = []
        self._selected_device: RawDeviceInfo | None = None
        self.refresh_devices()

        self.device_table = DataTable[RawDeviceInfo](
            "##raw_devices_tbl",
            columns=[
                Column("kind", "类型", lambda d: "键盘" if d.kind == "keyboard" else "HID 遥控/媒体", width=110.0),
                Column("vid_pid", "硬件标识 (VID/PID)", lambda d: d.vid_pid, width=185.0),
                Column("matched", "遥控器匹配", self._match_label, width=95.0),
                Column("path", "完整设备路径", lambda d: d.path, stretch=True),
            ],
            row_key=lambda d: f"{d.handle}_{d.path}",
            searchable=True,
            search_hint="搜索设备路径或 VID/PID...",
            empty_text="未检测到 Raw Input 键盘或 HID 设备",
            on_select=self._on_device_select,
        )

        self.toml_editor = CodeEditor(
            "##toml_source_editor",
            text="",
            language="TOML",
            show_toolbar=True,
            on_save=self._save_toml_from_editor,
        )
        self.toml_modal = ModalDialog(
            "##toml_viewer_modal",
            "查看 / 编辑当前方案 TOML 源码",
            content=self._render_toml_modal_body,
            size=(760.0, 520.0),
            confirm_label="校验并应用",
            cancel_label="关闭",
            on_confirm=lambda: self._save_toml_from_editor(self.toml_editor.text),
        )

    def refresh_devices(self) -> None:
        self.devices = self.engine.list_devices()

    def _match_label(self, d: RawDeviceInfo) -> str:
        profile = self.get_profile()
        folded = d.path.casefold()
        if any(m.casefold() in folded for m in profile.remote_match if m.strip()):
            return "✓ 遥控器"
        if self.engine.last_active_device and d.path == self.engine.last_active_device:
            return "最近活跃"
        return "主键盘/其他"

    def _on_device_select(self, rows: list[RawDeviceInfo]) -> None:
        self._selected_device = rows[0] if rows else None

    def open_toml_viewer(self) -> None:
        profile = self.get_profile()
        self.toml_editor.set_text(serialize_profile_toml(profile), mark_clean=True)
        self.toml_modal.open()

    def _render_toml_modal_body(self) -> None:
        self.toml_editor.render(width=-1.0, height=410.0)

    def _save_toml_from_editor(self, text: str) -> None:
        cur = self.get_profile()
        try:
            parsed = parse_profile_toml_text(
                text,
                base_dir=cur.path.parent if cur.path else None,
                default_name=cur.name,
                path=cur.path,
            )
        except ConfigError as exc:
            self.toast(f"TOML 校验失败: {exc}", "err")
            return
        self.on_apply_raw_toml(parsed)
        self.toml_editor.mark_clean()
        self.toast("TOML 源码已校验保存并热生效", "ok")

    def render(self, theme: ThemePalette) -> None:
        # Top live monitor card
        with Card("##live_monitor_card", "实时信号与前台窗口监视", header_extra=self._render_header_extra):
            fg = self.engine.current_fg
            with FormGrid("##live_grid", label_width=175.0) as form:
                form.kv("当前前台进程", fg.process or "—", copyable=bool(fg.process))
                form.kv("当前前台标题", fg.title or "—", copyable=bool(fg.title))
                form.kv("最近 Raw Input 按键", self.engine.last_raw_text)
                form.kv("最近 Consumer HID", self.engine.last_consumer_text)

        imgui.spacing()

        # Device table controls
        if imgui.button("刷新设备列表"):
            self.refresh_devices()
            self.toast(f"已刷新，共检测到 {len(self.devices)} 个设备", "info")

        imgui.same_line()
        can_bind = self._selected_device is not None and bool(self._selected_device.vid_pid)
        if not can_bind:
            imgui.begin_disabled()
        with accent_button(theme):
            if imgui.button("将选中设备设为遥控器") and self._selected_device is not None:
                self.on_bind_remote_token(self._selected_device.vid_pid)
        if not can_bind:
            imgui.end_disabled()

        imgui.spacing()
        self.device_table.render(self.devices, height=0.0)

    def _render_header_extra(self) -> None:
        if imgui.small_button("查看 / 编辑 TOML 源码"):
            self.open_toml_viewer()

    def render_modals(self) -> None:
        self.toml_modal.render()
