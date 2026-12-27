"""Tab 3: 100% configurable main-keyboard layers & app-specific hotkeys (saved to TOML)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_bundle import imgui
from imgui_kit import (
    Column,
    DataTable,
    ModalDialog,
    ThemePalette,
    accent_button,
    current_dialogs,
    danger_button,
    int_stepper,
    teal_button,
    tooltip,
)

from ..core.engine import KeyboardEngine
from ..core.enhancements_config import (
    AppHotkeyBinding,
    AppHotkeyGroup,
    EnhancementsConfig,
    LayerBinding,
    default_app_groups,
    default_layer_bindings,
)
from ..core.main_kb_enhancer import parse_trigger
from .source_picker import render_source_selector, source_col_label

LAYER_META: tuple[tuple[str, str], ...] = (
    ("f13", "F13 功能层"),
    ("numpad_enter", "NumpadEnter 导航层"),
    ("j", "j 键双角色宏层"),
    ("global", "全局组合键"),
)

ACTION_TYPES: tuple[tuple[str, str], ...] = (
    ("chord", "发送快捷键 (如 up, ctrl+shift+c)"),
    ("macro", "连续宏序列 (分号分隔, 如 end;enter)"),
    ("text", "输入纯文本 (如 =, +, ~)"),
    ("rich", "带光标文本 (如 (){left})"),
    ("launch", "启动外部程序 (支持命令行参数)"),
    ("show_window", "恢复 KeyDeck 窗口显示"),
    ("toggle_launcher", "呼出 / 隐藏快速启动器"),
    ("toggle_clipboard", "呼出 / 隐藏剪贴板侧边栏"),
    ("screenshot", "屏幕截图工作区 (抓当前屏 + 区域树)"),
    ("layout", "切换系统键盘语言 (0804/0409/0411)"),
    ("ime_toggle", "切换中英 / 日文输入法"),
    ("vscode_search", "VS Code 双击选词并全局搜索"),
)
ACTION_TYPE_LABELS: dict[str, str] = {
    "chord": "快捷键",
    "macro": "宏序列",
    "text": "纯文本",
    "rich": "带光标文本",
    "launch": "启动程序",
    "show_window": "恢复窗口",
    "toggle_launcher": "启动器",
    "toggle_clipboard": "剪贴板",
    "screenshot": "屏幕截图",
    "layout": "切语言",
    "ime_toggle": "切输入法",
    "vscode_search": "双击全局搜索",
}


class MainKbEnhancerTab:
    def __init__(
        self,
        *,
        get_config: Callable[[], EnhancementsConfig],
        engine: KeyboardEngine,
        on_changed: Callable[[str], None],
        toast: Callable[[str, str], None],
    ) -> None:
        self.get_config = get_config
        self.engine = engine
        self.on_changed = on_changed
        self.toast = toast

        # Selection: either ("layer", layer_key) or ("app", group_idx)
        self._sel_kind: str = "layer"
        self._sel_layer: str = "j"
        self._sel_app_idx: int = 0
        self._selected_row: LayerBinding | AppHotkeyBinding | None = None

        self.table = DataTable[object](
            "##enh_rules_tbl",
            columns=[
                Column("enabled", "状态", lambda r: "✓ 启用" if r.enabled else "停用", width=68.0),
                Column("source", "来源", source_col_label, width=56.0),
                Column("trigger", "触发键", lambda r: r.trigger, width=120.0),
                Column("atype", "动作类型", lambda r: ACTION_TYPE_LABELS.get(r.action_type, r.action_type), width=92.0),
                Column("aval", "目标输出", lambda r: r.action_value or "—", stretch=True),
                Column("extra", "限定/备注", self._extra_col, width=155.0),
            ],
            row_key=lambda r: str(id(r)),
            searchable=True,
            search_hint="搜索触发键、输出或备注...",
            empty_text="当前分组暂无快捷键，点击「+ 新增快捷键」添加",
            on_select=self._on_row_select,
            on_double_click=self._on_row_double_click,
        )

        # Binding editor modal state
        self._editing_obj: LayerBinding | AppHotkeyBinding | None = None
        self._ed_trigger: str = ""
        self._ed_atype: str = "chord"
        self._ed_aval: str = ""
        self._ed_filter: str = ""
        self._ed_note: str = ""
        self._ed_enabled: bool = True
        self._ed_source: str = "local"

        self.binding_modal = ModalDialog(
            "##enh_binding_modal",
            "编辑主键盘快捷键",
            content=self._render_binding_modal_body,
            size=(520.0, 0.0),
            confirm_label="保存",
            cancel_label="取消",
            on_confirm=self._confirm_binding_modal,
        )

        # App group editor modal state
        self._app_modal_idx: int | None = None
        self._ag_name: str = ""
        self._ag_procs: str = ""
        self._ag_titles: str = ""
        self._ag_class: str = ""
        self.app_modal = ModalDialog(
            "##enh_app_modal",
            "编辑软件快捷键分组",
            content=self._render_app_modal_body,
            size=(520.0, 0.0),
            confirm_label="保存分组",
            cancel_label="取消",
            on_confirm=self._confirm_app_modal,
        )

    @staticmethod
    def _extra_col(r: object) -> str:
        parts: list[str] = []
        af = getattr(r, "app_filter", "")
        if af:
            parts.append(f"[{af}]")
        note = getattr(r, "note", "")
        if note:
            parts.append(note)
        return " ".join(parts)

    def _on_row_select(self, rows: list[object]) -> None:
        self._selected_row = rows[0] if rows else None  # type: ignore[assignment]

    def _on_row_double_click(self, row: object) -> None:
        self._open_binding_modal(row)  # type: ignore[arg-type]

    def _current_rows(self) -> list[object]:
        cfg = self.get_config()
        if self._sel_kind == "layer":
            return [b for b in cfg.layer_bindings if b.layer == self._sel_layer]
        if 0 <= self._sel_app_idx < len(cfg.app_groups):
            return list(cfg.app_groups[self._sel_app_idx].bindings)
        return []

    # ---------------- Render ----------------
    def render(self, theme: ThemePalette) -> None:
        self._render_top_switches(theme)
        self._render_split_body(theme)

    def render_modals(self) -> None:
        if getattr(self, "_reopen_binding_modal", False):
            dlgs = current_dialogs()
            if dlgs is None or not dlgs.is_active():
                self._reopen_binding_modal = False
                self.binding_modal.open()
        self.binding_modal.render()
        self.app_modal.render()

    def _render_top_switches(self, theme: ThemePalette) -> None:
        cfg = self.get_config()
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() * 2.0 + style.item_spacing.y + style.window_padding.y * 2.0 + 4.0

        imgui.begin_child(
            "##EnhTopStrip",
            imgui.ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            # Row 1: All master switches
            ch, nv = imgui.checkbox("F13 层", cfg.f13_layer_enabled)
            if ch:
                cfg.f13_layer_enabled = nv
                self.on_changed(f"F13 层已{'开启' if nv else '关闭'}")

            imgui.same_line(0.0, 12.0)
            ch, nv = imgui.checkbox("NumpadEnter 层", cfg.numpad_enter_layer_enabled)
            if ch:
                cfg.numpad_enter_layer_enabled = nv
                self.on_changed(f"NumpadEnter 层已{'开启' if nv else '关闭'}")

            imgui.same_line(0.0, 12.0)
            ch, nv = imgui.checkbox("j 键宏层", cfg.j_macro_enabled)
            if ch:
                cfg.j_macro_enabled = nv
                self.on_changed(f"j 键宏层已{'开启' if nv else '关闭'}")

            imgui.same_line(0.0, 12.0)
            ch, nv = imgui.checkbox("全局组合键", cfg.space_esc_enabled)
            if ch:
                cfg.space_esc_enabled = nv
                self.on_changed(f"全局组合键已{'开启' if nv else '关闭'}")

            imgui.same_line(0.0, 12.0)
            ch, nv = imgui.checkbox("软件专属快捷键", cfg.app_hotkeys_enabled)
            if ch:
                cfg.app_hotkeys_enabled = nv
                self.on_changed(f"软件专属快捷键已{'开启' if nv else '关闭'}")

            imgui.same_line(0.0, 12.0)
            ch, nv = imgui.checkbox("日文 JIS 修正(默认关)", cfg.japanese_layout_enabled)
            if ch:
                cfg.japanese_layout_enabled = nv
                self.on_changed(f"日文 JIS 符号修正已{'开启' if nv else '关闭'}")
            tooltip("开启后将日文物理键盘的符号键位映射到美式 ANSI 位置")

            # Row 2: Timing steppers & reset
            imgui.align_text_to_frame_padding()
            imgui.text_colored(theme.text_muted, "F13 短按切输入法(ms):")
            imgui.same_line()
            ch_f, nv_f = int_stepper("##f13_ms", cfg.f13_tap_ms, 80, 800, 10, 50, width=116.0)
            if ch_f:
                cfg.f13_tap_ms = nv_f
                self.on_changed(f"F13 短按阈值设为 {nv_f} ms")

            imgui.same_line(0.0, 16.0)
            imgui.text_colored(theme.text_muted, "j 键短按打字(ms):")
            imgui.same_line()
            ch_j, nv_j = int_stepper("##j_ms", cfg.j_tap_ms, 100, 800, 10, 50, width=116.0)
            if ch_j:
                cfg.j_tap_ms = nv_j
                self.on_changed(f"j 键短按阈值设为 {nv_j} ms")

            imgui.same_line(0.0, 20.0)
            if imgui.button("恢复默认全部规则"):
                cfg.layer_bindings = default_layer_bindings()
                cfg.app_groups = default_app_groups()
                self._selected_row = None
                self.on_changed("已恢复全部默认主键盘规则")
        finally:
            imgui.end_child()

    def _render_split_body(self, theme: ThemePalette) -> None:
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(230.0, min(285.0, avail.x * 0.25))
        right_w = max(320.0, avail.x - left_w - gap)
        h = max(240.0, avail.y)

        # Left column: Layers + App groups
        imgui.begin_child("##EnhGroupList", imgui.ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            self._render_left_groups(theme)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right column: Editable bindings table
        imgui.begin_child("##EnhRulesPane", imgui.ImVec2(right_w, h), imgui.ChildFlags_.borders)
        try:
            self._render_right_rules(theme)
        finally:
            imgui.end_child()

    def _render_left_groups(self, theme: ThemePalette) -> None:
        cfg = self.get_config()
        imgui.text_colored(theme.text_muted, "按键层与全局规则")
        imgui.separator()
        for lkey, ltitle in LAYER_META:
            cnt = sum(1 for b in cfg.layer_bindings if b.layer == lkey)
            sel = self._sel_kind == "layer" and self._sel_layer == lkey
            if imgui.selectable(f"{ltitle} ({cnt})##l_{lkey}", sel)[0]:
                self._sel_kind = "layer"
                self._sel_layer = lkey
                self._selected_row = None

        imgui.spacing()
        imgui.text_colored(theme.text_muted, f"软件专属快捷键 ({len(cfg.app_groups)})")
        imgui.same_line()
        add_lbl = "+ 软件"
        bw = imgui.calc_text_size(add_lbl).x + imgui.get_style().frame_padding.x * 2.0
        tx = imgui.get_window_width() - imgui.get_style().window_padding.x - bw
        if tx > imgui.get_cursor_pos_x() + 6.0:
            imgui.set_cursor_pos_x(tx)
        with teal_button(theme):
            if imgui.button(add_lbl):
                self._open_app_modal(None)
        imgui.separator()

        del_idx: int | None = None
        for idx, g in enumerate(cfg.app_groups):
            imgui.push_id(f"ag_{idx}")
            ch_e, nv_e = imgui.checkbox("##en", g.enabled)
            if ch_e:
                g.enabled = nv_e
                self.on_changed(f"软件规则「{g.name}」已{'开启' if nv_e else '关闭'}")
            imgui.same_line()
            sel = self._sel_kind == "app" and self._sel_app_idx == idx
            if not g.enabled:
                imgui.push_style_color(imgui.Col_.text, theme.text_muted)
            clicked = imgui.selectable(f"{g.name} ({len(g.bindings)})", sel, imgui.SelectableFlags_.allow_double_click)[0]
            if not g.enabled:
                imgui.pop_style_color()
            if clicked:
                self._sel_kind = "app"
                self._sel_app_idx = idx
                self._selected_row = None
                if imgui.is_mouse_double_clicked(0):
                    self._open_app_modal(idx)
            if imgui.begin_popup_context_item(f"##agctx_{idx}"):
                if imgui.menu_item("编辑匹配窗口", "", False)[0]:
                    self._open_app_modal(idx)
                if imgui.menu_item("删除该分组", "", False)[0]:
                    del_idx = idx
                imgui.end_popup()
            imgui.pop_id()

        if del_idx is not None:
            removed = cfg.app_groups.pop(del_idx)
            if self._sel_kind == "app":
                self._sel_kind = "layer"
                self._sel_layer = "j"
            self.on_changed(f"已删除软件分组「{removed.name}」")

        if self._sel_kind == "app" and 0 <= self._sel_app_idx < len(cfg.app_groups):
            g = cfg.app_groups[self._sel_app_idx]
            imgui.spacing()
            imgui.separator()
            imgui.text_colored(theme.text_muted, "匹配条件:")
            if g.processes:
                imgui.text_wrapped(f"进程: {', '.join(g.processes)}")
            if g.title_contains:
                imgui.text_wrapped(f"标题: {', '.join(g.title_contains)}")
            if g.class_name:
                imgui.text_wrapped(f"类名: {g.class_name}")
            if imgui.button("编辑匹配条件", imgui.ImVec2(-1.0, 0.0)):
                self._open_app_modal(self._sel_app_idx)

    def _render_right_rules(self, theme: ThemePalette) -> None:
        cfg = self.get_config()
        rows = self._current_rows()

        if self._sel_kind == "layer":
            title = dict(LAYER_META).get(self._sel_layer, self._sel_layer)
        elif 0 <= self._sel_app_idx < len(cfg.app_groups):
            title = f"软件规则：{cfg.app_groups[self._sel_app_idx].name}"
        else:
            title = "快捷键规则"

        imgui.align_text_to_frame_padding()
        imgui.text(title)
        imgui.same_line(0.0, 14.0)
        with teal_button(theme):
            if imgui.button("+ 新增快捷键"):
                self._open_binding_modal(None)

        has_sel = self._selected_row is not None and self._selected_row in rows
        imgui.same_line()
        if not has_sel:
            imgui.begin_disabled()
        with accent_button(theme):
            if imgui.button("编辑") and has_sel:
                self._open_binding_modal(self._selected_row)
        imgui.same_line()
        if imgui.button("启用/停用") and has_sel and self._selected_row is not None:
            self._selected_row.enabled = not self._selected_row.enabled
            self.on_changed(f"快捷键 {self._selected_row.trigger} 已{'启用' if self._selected_row.enabled else '停用'}")
        imgui.same_line()
        with danger_button(theme):
            if imgui.button("删除") and has_sel and self._selected_row is not None:
                trig = self._selected_row.trigger
                if self._sel_kind == "layer":
                    cfg.layer_bindings.remove(self._selected_row)  # type: ignore[arg-type]
                elif 0 <= self._sel_app_idx < len(cfg.app_groups):
                    cfg.app_groups[self._sel_app_idx].bindings.remove(self._selected_row)  # type: ignore[arg-type]
                self._selected_row = None
                self.on_changed(f"已删除快捷键 {trig}")
        if not has_sel:
            imgui.end_disabled()

        imgui.separator()
        self.table.render(rows, height=0.0)

    # ---------------- Modals ----------------
    def _open_binding_modal(self, obj: LayerBinding | AppHotkeyBinding | None) -> None:
        self._editing_obj = obj
        if obj is not None:
            self._ed_trigger = obj.trigger
            self._ed_atype = obj.action_type
            self._ed_aval = obj.action_value
            self._ed_filter = getattr(obj, "app_filter", "")
            self._ed_note = obj.note
            self._ed_enabled = obj.enabled
            self._ed_source = getattr(obj, "source", "local")
        else:
            self._ed_trigger = ""
            self._ed_atype = "chord"
            self._ed_aval = ""
            self._ed_filter = ""
            self._ed_note = ""
            self._ed_enabled = True
            self._ed_source = "local"
        self.binding_modal.open()

    def _render_binding_modal_body(self) -> None:
        hint = "例如 i, shift+k, space, semicolon" if self._sel_kind == "layer" else "例如 f1, ctrl+w, rctrl+up, mbutton"
        imgui.text("触发键:")
        imgui.set_next_item_width(-1.0)
        ch, nv = imgui.input_text_with_hint("##ed_trig", hint, self._ed_trigger)
        if ch:
            self._ed_trigger = nv

        imgui.spacing()
        imgui.text("动作类型:")
        keys = [k for k, _ in ACTION_TYPES]
        labels = [lbl for _, lbl in ACTION_TYPES]
        idx = keys.index(self._ed_atype) if self._ed_atype in keys else 0
        imgui.set_next_item_width(-1.0)
        ch_a, n_idx = imgui.combo("##ed_atype", idx, labels)
        if ch_a:
            self._ed_atype = keys[n_idx]

        if self._ed_atype not in ("ime_toggle", "vscode_search", "show_window", "toggle_launcher", "toggle_clipboard", "screenshot"):
            imgui.spacing()
            imgui.text("程序路径与参数:" if self._ed_atype == "launch" else "目标输出:")
            if self._ed_atype == "launch":
                browse_w = 72.0
                in_w = max(140.0, imgui.get_content_region_avail().x - browse_w - imgui.get_style().item_spacing.x)
                imgui.set_next_item_width(in_w)
                ch_v, nv_v = imgui.input_text_with_hint(
                    "##ed_aval",
                    '例如 "C:\\Path\\app.exe" --arg1 value',
                    self._ed_aval,
                )
                if ch_v:
                    self._ed_aval = nv_v
                imgui.same_line()
                if imgui.button("浏览...", imgui.ImVec2(browse_w, 0.0)):
                    dlgs = current_dialogs()
                    if dlgs is not None:
                        self._reopen_binding_modal = True
                        dlgs.open_file(
                            "选择要启动的程序",
                            filters=["可执行程序 (*.exe;*.bat;*.cmd;*.lnk)", "*.exe *.bat *.cmd *.lnk", "所有文件 (*.*)", "*"],
                            callback=self._on_launch_file_picked,
                        )
            else:
                imgui.set_next_item_width(-1.0)
                val_hint = {
                    "chord": "例如 up, ctrl+shift+f12, alt+f4",
                    "macro": "分号分隔，例如 ctrl+slash;sleep:100;win+h",
                    "text": "例如 =, +, ~, _",
                    "rich": "例如 (){left}, []{left}",
                    "layout": "0804 (中文) / 0409 (英文) / 0411 (日文)",
                }.get(self._ed_atype, "")
                ch_v, nv_v = imgui.input_text_with_hint("##ed_aval", val_hint, self._ed_aval)
                if ch_v:
                    self._ed_aval = nv_v

        if self._sel_kind == "layer":
            imgui.spacing()
            imgui.text("限定软件/窗口（可选，如 code.exe 或 !double commander）:")
            imgui.set_next_item_width(-1.0)
            ch_f, nv_f = imgui.input_text_with_hint("##ed_filt", "留空表示所有软件生效", self._ed_filter)
            if ch_f:
                self._ed_filter = nv_f

        imgui.spacing()
        imgui.text("备注（可选）:")
        imgui.set_next_item_width(-1.0)
        ch_n, nv_n = imgui.input_text("##ed_note", self._ed_note)
        if ch_n:
            self._ed_note = nv_n

        imgui.spacing()
        ch_e, nv_e = imgui.checkbox("启用此快捷键", self._ed_enabled)
        if ch_e:
            self._ed_enabled = nv_e

        if self._sel_kind == "layer":
            imgui.spacing()
            self._ed_source = render_source_selector("enh_layer_binding", self._ed_source)

    def _on_launch_file_picked(self, paths: str | list[str]) -> None:
        if not paths:
            return
        p = paths[0] if isinstance(paths, (list, tuple)) else str(paths)
        if not p:
            return
        self._ed_aval = f'"{p}"' if " " in p else p

    def _confirm_binding_modal(self) -> None:
        trig = self._ed_trigger.strip()
        if not trig or parse_trigger(trig) is None:
            self.toast(f"无效的触发键: {trig!r}", "err")
            return
        cfg = self.get_config()
        if self._editing_obj is not None:
            self._editing_obj.trigger = trig
            self._editing_obj.action_type = self._ed_atype
            self._editing_obj.action_value = self._ed_aval.strip()
            self._editing_obj.note = self._ed_note.strip()
            self._editing_obj.enabled = self._ed_enabled
            if isinstance(self._editing_obj, LayerBinding):
                self._editing_obj.app_filter = self._ed_filter.strip()
                self._editing_obj.source = self._ed_source
            self.on_changed(f"已更新快捷键 {trig}")
        else:
            if self._sel_kind == "layer":
                cfg.layer_bindings.append(
                    LayerBinding(
                        layer=self._sel_layer,
                        trigger=trig,
                        action_type=self._ed_atype,
                        action_value=self._ed_aval.strip(),
                        app_filter=self._ed_filter.strip(),
                        enabled=self._ed_enabled,
                        note=self._ed_note.strip(),
                        source=self._ed_source,
                    )
                )
            elif 0 <= self._sel_app_idx < len(cfg.app_groups):
                cfg.app_groups[self._sel_app_idx].bindings.append(
                    AppHotkeyBinding(
                        trigger=trig,
                        action_type=self._ed_atype,
                        action_value=self._ed_aval.strip(),
                        enabled=self._ed_enabled,
                        note=self._ed_note.strip(),
                    )
                )
            self.on_changed(f"已新增快捷键 {trig}")

    def _open_app_modal(self, idx: int | None) -> None:
        self._app_modal_idx = idx
        cfg = self.get_config()
        if idx is not None and 0 <= idx < len(cfg.app_groups):
            g = cfg.app_groups[idx]
            self._ag_name = g.name
            self._ag_procs = ", ".join(g.processes)
            self._ag_titles = ", ".join(g.title_contains)
            self._ag_class = g.class_name
        else:
            self._ag_name = ""
            self._ag_procs = ""
            self._ag_titles = ""
            self._ag_class = ""
        self.app_modal.open()

    def _render_app_modal_body(self) -> None:
        imgui.text("分组名称:")
        imgui.set_next_item_width(-1.0)
        ch, nv = imgui.input_text("##ag_name", self._ag_name)
        if ch:
            self._ag_name = nv

        imgui.spacing()
        imgui.text("匹配进程名（逗号分隔，如 Code.exe）:")
        imgui.set_next_item_width(-1.0)
        ch, nv = imgui.input_text("##ag_procs", self._ag_procs)
        if ch:
            self._ag_procs = nv

        imgui.spacing()
        imgui.text("匹配窗口标题包含（逗号分隔，留空不限）:")
        imgui.set_next_item_width(-1.0)
        ch, nv = imgui.input_text("##ag_titles", self._ag_titles)
        if ch:
            self._ag_titles = nv

        imgui.spacing()
        imgui.text("匹配窗口类名（可选，如 ApplicationFrameWindow）:")
        imgui.set_next_item_width(-1.0)
        ch, nv = imgui.input_text("##ag_cls", self._ag_class)
        if ch:
            self._ag_class = nv

        imgui.spacing()
        imgui.separator()
        imgui.text("从最近打开过的窗口一键填入:")
        imgui.begin_child("##enh_recent_wins", imgui.ImVec2(0.0, 125.0), imgui.ChildFlags_.borders)
        try:
            wins = self.engine.recent_windows
            if not wins:
                imgui.text_disabled("暂无记录，切换目标软件后再切回即可自动列出。")
            else:
                for i, w in enumerate(wins):
                    if imgui.selectable(f"{w.process} — {w.title[:44]}##erw_{i}", False)[0]:
                        if not self._ag_name:
                            self._ag_name = Path(w.process).stem
                        procs = [p.strip() for p in self._ag_procs.split(",") if p.strip()]
                        if w.process and w.process not in procs:
                            procs.append(w.process)
                            self._ag_procs = ", ".join(procs)
                        if w.title and not self._ag_titles:
                            self._ag_titles = w.title[:32]
        finally:
            imgui.end_child()

    def _confirm_app_modal(self) -> None:
        name = self._ag_name.strip() or "未命名软件"
        procs = [p.strip() for p in self._ag_procs.split(",") if p.strip()]
        titles = [t.strip() for t in self._ag_titles.split(",") if t.strip()]
        cls = self._ag_class.strip()
        if not procs and not titles and not cls:
            self.toast("请至少填写进程名、标题关键词或窗口类名", "warn")
            return
        cfg = self.get_config()
        if self._app_modal_idx is not None and 0 <= self._app_modal_idx < len(cfg.app_groups):
            g = cfg.app_groups[self._app_modal_idx]
            g.name = name
            g.processes = procs
            g.title_contains = titles
            g.class_name = cls
            self.on_changed(f"已更新软件分组「{name}」")
        else:
            cfg.app_groups.append(AppHotkeyGroup(name=name, enabled=True, processes=procs, title_contains=titles, class_name=cls))
            self._sel_kind = "app"
            self._sel_app_idx = len(cfg.app_groups) - 1
            self.on_changed(f"已新增软件分组「{name}」")
