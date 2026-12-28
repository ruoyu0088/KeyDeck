"""Tab 6: KeyDeck Launcher configuration (hotkey, Favorites, scan dirs, Win settings, Commander)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import (
    Card,
    Column,
    DataTable,
    ModalDialog,
    TabControl,
    TabItem,
    ThemePalette,
    accent_button,
    current_dialogs,
    danger_button,
    int_stepper,
    open_in_explorer,
    teal_button,
)

from ..core.main_kb_enhancer import parse_trigger
from ..launcher.commander.command_config import Action, Command, WindowRule
from ..launcher.config import FavoriteItem, LauncherGroup, OpenerRule, ScanDirSpec, WinSettingItem
from ..launcher.provider import LauncherEngine, _launch_command_detached
from .launcher_icons import color_picker_combo, draw_launcher_icon, icon_picker_combo
from .source_picker import render_source_selector, source_col_label


def _rule_label(rule: WindowRule) -> str:
    parts: list[str] = []
    if rule.exe:
        parts.append(rule.exe)
    if rule.class_name:
        parts.append(f"class:{rule.class_name}")
    if rule.title:
        parts.append(f"title:{rule.title}")
    base = " · ".join(parts) if parts else "全局规则"
    if rule.builtin:
        base += f" [{rule.builtin}]"
    return base


def _action_type_label(act: Action | None) -> str:
    if act is None:
        return "无"
    return {
        "keys": "按键/宏",
        "dc": "DC 内置",
        "menu": "菜单 ID",
        "python": "Python",
    }.get(act.action_type, act.action_type)


def _action_summary(act: Action | None) -> str:
    if act is None:
        return "—"
    if act.action_type == "dc":
        return f"{act.dc_command} {act.dc_params}".strip()
    if act.action_type == "menu":
        return f"WM_COMMAND {act.menu_id} (0x{act.menu_id:X})"
    if act.action_type == "python":
        first = next((ln.strip() for ln in act.code.splitlines() if ln.strip()), "")
        return first[:80] if first else (act.module or "python")
    parts: list[str] = []
    for st in act.sequence[:5]:
        if st.verb == "keys":
            rep = f"×{st.repeat}" if st.repeat > 1 else ""
            parts.append(f"{st.value}{rep}")
        else:
            parts.append(f"@{st.verb}:{st.value}" if st.value else f"@{st.verb}")
    if len(act.sequence) > 5:
        parts.append(f"…(+{len(act.sequence) - 5})")
    return " → ".join(parts) if parts else "—"


class LauncherSettingsTab:
    def __init__(
        self,
        *,
        launcher: LauncherEngine,
        on_hotkey_changed: Callable[[], None],
        on_open_launcher_now: Callable[[], None],
        on_open_font_modal: Callable[[], None] | None = None,
        on_open_toml_file: Callable[[Path | None], None] | None = None,
        get_hotkey_text: Callable[[], str] | None = None,
        on_open_enhancer: Callable[[], None] | None = None,
        toast: Callable[[str, str], None],
    ) -> None:
        self.launcher = launcher
        self.on_hotkey_changed = on_hotkey_changed
        self.on_open_launcher_now = on_open_launcher_now
        self.on_open_font_modal = on_open_font_modal
        self.on_open_toml_file = on_open_toml_file
        self.get_hotkey_text = get_hotkey_text
        self.on_open_enhancer = on_open_enhancer
        self.toast = toast

        self._hotkey_buf: str = launcher.config.hotkey
        self._sel_group_id: str = "all"
        self._sel_fav: FavoriteItem | None = None
        self._sel_ws: WinSettingItem | None = None
        self._sel_dir_idx: int | None = None
        self._sel_cmd_rule_idx: int = -1
        self._sel_cmd_row: tuple[str, Command] | None = None
        self._sel_topmost_key: str | None = None
        self._tm_query_buf: str = ""
        self._tm_id_buf: str = ""
        self._sel_opener: OpenerRule | None = None
        self._reopen_modal: ModalDialog | None = None
        self._ext_app_filter: str = "all"
        self._ext_search_buf: str = ""
        self._ext_sort_col: int = -1
        self._ext_sort_desc: bool = False

        self.fav_table = DataTable[FavoriteItem](
            "##fav_tbl",
            columns=[
                Column("en", "状态", lambda r: "✓" if r.enabled else "停", width=54.0),
                Column("src", "来源", source_col_label, width=56.0),
                Column("name", "名称", lambda r: r.name, width=170.0),
                Column("grp", "分组", self._group_name, width=90.0),
                Column("sub", "说明", lambda r: r.subtitle or "—", width=180.0),
                Column("cmd", "启动命令", lambda r: r.command, stretch=True),
            ],
            row_key=lambda r: str(id(r)),
            searchable=True,
            search_hint="搜索自定义启动项...",
            empty_text="暂无启动项",
            on_select=lambda rows: setattr(self, "_sel_fav", rows[0] if rows else None),
            on_double_click=self._open_fav_modal,
        )

        self.ws_table = DataTable[WinSettingItem](
            "##ws_tbl",
            columns=[
                Column("en", "状态", lambda r: "✓" if r.enabled else "停", width=54.0),
                Column("src", "来源", source_col_label, width=56.0),
                Column("name", "设置名称", lambda r: r.name, width=210.0),
                Column("cmd", "命令 / URI", lambda r: r.command, width=230.0),
                Column("kw", "搜索关键词", lambda r: r.keywords, stretch=True),
            ],
            row_key=lambda r: str(id(r)),
            searchable=True,
            search_hint="搜索 Windows 设置项...",
            empty_text="暂无 Windows 设置项",
            on_select=lambda rows: setattr(self, "_sel_ws", rows[0] if rows else None),
            on_double_click=self._open_ws_modal,
        )

        # Favorite edit modal
        self._ed_fav: FavoriteItem | None = None
        self._f_name = ""
        self._f_group = "tools"
        self._f_sub = ""
        self._f_cmd = ""
        self._f_kw = ""
        self._f_opener = ""
        self._f_en = True
        self._f_source = "local"
        self.fav_modal = ModalDialog(
            "##fav_modal",
            "编辑自定义启动项",
            content=self._render_fav_modal,
            size=(540.0, 0.0),
            confirm_label="保存",
            cancel_label="取消",
            on_confirm=self._confirm_fav_modal,
        )

        # Group edit modal
        self._ed_grp: LauncherGroup | None = None
        self._g_id = ""
        self._g_name = ""
        self._g_icon = "tools"
        self._g_color = "accent"
        self.grp_modal = ModalDialog(
            "##grp_modal",
            "编辑分组与图标",
            content=self._render_grp_modal,
            size=(420.0, 0.0),
            confirm_label="保存分组",
            cancel_label="取消",
            on_confirm=self._confirm_grp_modal,
        )

        # WinSetting edit modal
        self._ed_ws: WinSettingItem | None = None
        self._w_name = ""
        self._w_cmd = ""
        self._w_kw = ""
        self._w_en = True
        self._w_source = "local"
        self.ws_modal = ModalDialog(
            "##ws_modal",
            "编辑 Windows 设置项",
            content=self._render_ws_modal,
            size=(500.0, 0.0),
            confirm_label="保存",
            cancel_label="取消",
            on_confirm=self._confirm_ws_modal,
        )

        self.cmd_table = DataTable[tuple[str, Command]](
            "##cmd_tbl",
            columns=[
                Column("rule", "所属窗口规则", lambda r: r[0], width=145.0),
                Column("name", "命令名称", lambda r: r[1].name, width=185.0),
                Column("kind", "类型", lambda r: _action_type_label(r[1].action), width=76.0),
                Column("act", "动作内容", lambda r: _action_summary(r[1].action), width=230.0),
                Column("sub", "说明", lambda r: r[1].subtitle or "—", stretch=True),
            ],
            row_key=lambda r: f"{r[0]}|{r[1].name}|{id(r[1])}",
            searchable=True,
            search_hint="搜索窗口命令名称、动作或说明...",
            empty_text="当前规则下没有命令",
            on_select=lambda rows: setattr(self, "_sel_cmd_row", rows[0] if rows else None),
            on_double_click=self._open_cmd_detail,
        )
        self._detail_cmd: tuple[str, Command] | None = None
        self.cmd_detail_modal = ModalDialog(
            "##cmd_detail_modal",
            "窗口命令详情",
            content=self._render_cmd_detail_modal,
            size=(560.0, 0.0),
            confirm_label="在 TOML 标签页中编辑",
            cancel_label="关闭",
            on_confirm=lambda: self._jump_toml(self.launcher.commander_path),
        )

        self.topmost_table = DataTable[tuple[str, str]](
            "##topmost_tbl",
            columns=[
                Column("q", "查询关键词", lambda r: "(空查询)" if r[0] == "*" else r[0], width=180.0),
                Column("id", "置顶项目 ID", lambda r: r[1], stretch=True),
            ],
            row_key=lambda r: r[0],
            searchable=True,
            search_hint="搜索置顶查询词或项目 ID...",
            empty_text="暂无置顶规则（可在启动器中按 Ctrl+T 或右键某项设为置顶）",
            on_select=lambda rows: setattr(self, "_sel_topmost_key", rows[0][0] if rows else None),
        )
        self.mru_table = DataTable[tuple[str, int]](
            "##mru_tbl",
            columns=[
                Column("cnt", "次数", lambda r: str(r[1]), width=64.0),
                Column("id", "项目 ID", lambda r: r[0], stretch=True),
            ],
            row_key=lambda r: r[0],
            searchable=True,
            search_hint="搜索已记录的启动历史...",
            empty_text="暂无启动次数记录",
        )

        self.opener_table = DataTable[OpenerRule](
            "##opener_tbl",
            columns=[
                Column("en", "状态", lambda r: "✓" if r.enabled else "停", width=54.0),
                Column("src", "来源", source_col_label, width=56.0),
                Column("id", "ID", lambda r: r.id, width=120.0),
                Column("name", "名称", lambda r: r.name, width=190.0),
                Column("match", "匹配类型 (dir / 扩展名)", lambda r: ", ".join(r.match) or "—", width=210.0),
                Column("prog", "打开程序", lambda r: r.program, stretch=True),
                Column("args", "参数模板", lambda r: r.args, width=120.0),
            ],
            row_key=lambda r: str(id(r)),
            searchable=True,
            search_hint="搜索打开方式名称、扩展名或程序...",
            empty_text="暂无自定义打开方式（点击 + 新增打开方式）",
            on_select=lambda rows: setattr(self, "_sel_opener", rows[0] if rows else None),
            on_double_click=self._open_opener_modal,
        )
        self._ed_opener: OpenerRule | None = None
        self._o_id = ""
        self._o_name = ""
        self._o_match = ""
        self._o_prog = ""
        self._o_args = "{path}"
        self._o_en = True
        self.opener_modal = ModalDialog(
            "##opener_modal",
            "编辑打开方式 (Opener)",
            content=self._render_opener_modal,
            size=(540.0, 0.0),
            confirm_label="保存",
            cancel_label="取消",
            on_confirm=self._confirm_opener_modal,
        )

        self.sub_tabs = TabControl(
            "##launcher_subtabs",
            [
                TabItem("favs", "自定义启动项 (Favorites)", self._render_favs_pane),
                TabItem("ext", "外部应用命令", self._render_external_cmds_pane),
                TabItem("openers", "打开方式 (Openers)", self._render_openers_pane),
                TabItem("dirs", "程序扫描目录", self._render_dirs_pane),
                TabItem("win", "Windows 设置清单", self._render_win_pane),
                TabItem("cmd", "窗口命令 (Commander)", self._render_commander_pane),
                TabItem("topmost", "置顶与历史 (Topmost)", self._render_topmost_pane),
            ],
            active_key="favs",
        )
        self._theme: ThemePalette | None = None

    def _jump_toml(self, path: Path | None = None) -> None:
        if self.on_open_toml_file is not None:
            self.on_open_toml_file(path)

    def _group_name(self, fav: FavoriteItem) -> str:
        g = self.launcher.group_map().get(fav.group)
        return g.name if g else fav.group

    def render(self, theme: ThemePalette) -> None:
        self._theme = theme
        self._render_top_bar(theme)
        self.sub_tabs.render(tab_style="underline", height=0.0, bordered=True, use_child=True)

    def render_modals(self) -> None:
        if self._reopen_modal is not None:
            dlgs = current_dialogs()
            if dlgs is None or not dlgs.is_active():
                m = self._reopen_modal
                self._reopen_modal = None
                m.open()
        self.fav_modal.render()
        self.grp_modal.render()
        self.ws_modal.render()
        self.cmd_detail_modal.render()
        self.opener_modal.render()

    def _render_top_bar(self, theme: ThemePalette) -> None:
        cfg = self.launcher.config
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() * 2.0 + style.item_spacing.y + style.window_padding.y * 2.0 + 4.0

        imgui.begin_child(
            "##LauncherTopBar",
            ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            ch_en, nv_en = imgui.checkbox("启用快速启动器", cfg.enabled)
            if ch_en:
                cfg.enabled = nv_en
                self.launcher.save_config()
                self.on_hotkey_changed()

            imgui.same_line(0.0, 14.0)
            imgui.align_text_to_frame_padding()
            hk_txt = self.get_hotkey_text() if self.get_hotkey_text is not None else "pause"
            imgui.text("唤醒热键:")
            imgui.same_line()
            imgui.text_colored(theme.accent, hk_txt)
            if self.on_open_enhancer is not None:
                imgui.same_line(0.0, 6.0)
                if imgui.small_button("在「增强」配置##l_go_enh"):
                    self.on_open_enhancer()

            imgui.same_line(0.0, 16.0)
            with accent_button(theme):
                if imgui.button("立即呼出启动器"):
                    self.on_open_launcher_now()

            imgui.same_line()
            if imgui.button("重载全部配置"):
                msg = self.launcher.reload_all()
                self._hotkey_buf = self.launcher.config.hotkey
                self.on_hotkey_changed()
                self.toast(msg, "ok")

            imgui.same_line(0.0, 14.0)
            imgui.align_text_to_frame_padding()
            imgui.text("启动器字号:")
            imgui.same_line()
            font_opts = [0, 13, 14, 15, 16, 17, 18, 20, 22, 24]
            cur_lbl = "跟随全局" if cfg.font_size == 0 else f"{cfg.font_size} px"
            imgui.set_next_item_width(114.0)
            if imgui.begin_combo("##l_font_sz", cur_lbl):
                for sz in font_opts:
                    lbl = "跟随全局" if sz == 0 else f"{sz} px"
                    if imgui.selectable(lbl, cfg.font_size == sz)[0]:
                        cfg.font_size = sz
                        self.launcher.save_config()
                        self.toast(f"启动器字号已设为 {lbl}", "ok")
                imgui.end_combo()
            if self.on_open_font_modal is not None:
                imgui.same_line()
                if imgui.button("全局字体 (Aa)"):
                    self.on_open_font_modal()

            # Row 2
            imgui.align_text_to_frame_padding()
            imgui.text("宽:")
            imgui.same_line()
            ch_w, nw = int_stepper("##l_win_w", cfg.width, step=20, min_val=480, max_val=1400, width=124.0)
            if ch_w:
                cfg.width = nw
                self.launcher.save_config()

            imgui.same_line(0.0, 10.0)
            imgui.align_text_to_frame_padding()
            imgui.text("高:")
            imgui.same_line()
            ch_h, nh = int_stepper("##l_win_h", cfg.height, step=20, min_val=320, max_val=1000, width=124.0)
            if ch_h:
                cfg.height = nh
                self.launcher.save_config()

            imgui.same_line(0.0, 14.0)
            ch_bl, nv_bl = imgui.checkbox("失焦隐藏", cfg.auto_hide_on_blur)
            if ch_bl:
                cfg.auto_hide_on_blur = nv_bl
                self.launcher.save_config()

            imgui.same_line(0.0, 12.0)
            ch_mx, nv_mx = imgui.checkbox(
                f"无前导混搜窗口命令({cfg.commander_prefix}+空格)",
                cfg.mix_commander_without_prefix,
            )
            if ch_mx:
                cfg.mix_commander_without_prefix = nv_mx
                self.launcher.save_config()

            imgui.same_line(0.0, 14.0)
            status = (
                "扫描中..."
                if self.launcher.scanner.scanning
                else f"{self.launcher.scanner.count} 程序 · {len(self.launcher.favorites)} 启动项 · {len(self.launcher.win_settings)} 设置"
            )
            imgui.text_colored(theme.text_muted, status)
        finally:
            imgui.end_child()

    # ---------------- Sub-tab 1: Favorites & Groups ----------------
    def _render_favs_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(195.0, min(240.0, avail.x * 0.22))
        right_w = max(300.0, avail.x - left_w - gap)
        h = max(200.0, avail.y)

        # Left: groups with live vector icon badges
        imgui.begin_child("##FavGroups", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.text("启动项分组")
            imgui.same_line()
            add_g = "+ 分组"
            bw = imgui.calc_text_size(add_g).x + imgui.get_style().frame_padding.x * 2.0
            tx = imgui.get_window_width() - imgui.get_style().window_padding.x - bw
            if tx > imgui.get_cursor_pos_x() + 6.0:
                imgui.set_cursor_pos_x(tx)
            with teal_button(theme):
                if imgui.button(add_g):
                    self._open_grp_modal(None)
            imgui.separator()

            if imgui.selectable(f"全部 ({len(self.launcher.favorites)})##grp_all", self._sel_group_id == "all")[0]:
                self._sel_group_id = "all"

            dl = imgui.get_window_draw_list()
            for g in self.launcher.groups:
                cnt = sum(1 for x in self.launcher.favorites if x.group == g.id)
                p = imgui.get_cursor_screen_pos()
                draw_launcher_icon(dl, p.x + 2.0, p.y + 1.0, 18.0, g.icon, g.color, theme)
                imgui.dummy(ImVec2(22.0, 20.0))
                imgui.same_line(0.0, 4.0)
                if imgui.selectable(
                    f"{g.name} ({cnt})##grp_{g.id}",
                    self._sel_group_id == g.id,
                    imgui.SelectableFlags_.allow_double_click,
                )[0]:
                    self._sel_group_id = g.id
                    if imgui.is_mouse_double_clicked(0):
                        self._open_grp_modal(g)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right: Favorites table
        imgui.begin_child("##FavItems", ImVec2(right_w, h), imgui.ChildFlags_.borders)
        try:
            rows = (
                self.launcher.favorites
                if self._sel_group_id == "all"
                else [f for f in self.launcher.favorites if f.group == self._sel_group_id]
            )
            with teal_button(theme):
                if imgui.button("+ 新增启动项"):
                    self._open_fav_modal(None)
            has_sel = self._sel_fav is not None and self._sel_fav in self.launcher.favorites
            imgui.same_line()
            if not has_sel:
                imgui.begin_disabled()
            with accent_button(theme):
                if imgui.button("编辑") and has_sel:
                    self._open_fav_modal(self._sel_fav)
            imgui.same_line()
            if imgui.button("测试运行") and has_sel and self._sel_fav is not None:
                ok, msg = _launch_command_detached(
                    self._sel_fav.command,
                    openers=self.launcher.config.openers,
                    explicit_opener=self._sel_fav.opener,
                )
                self.toast(msg, "ok" if ok else "err")
            imgui.same_line()
            with danger_button(theme):
                if imgui.button("删除") and has_sel and self._sel_fav is not None:
                    name = self._sel_fav.name
                    self.launcher.favorites.remove(self._sel_fav)
                    self._sel_fav = None
                    self.launcher.save_favorites()
                    self.toast(f"已删除启动项 {name}", "info")
            if not has_sel:
                imgui.end_disabled()
            imgui.separator()
            self.fav_table.render(rows, height=0.0)
        finally:
            imgui.end_child()

    # ---------------- Sub-tab 2: Scan Directories ----------------
    def _render_dirs_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        cfg = self.launcher.config

        with teal_button(theme):
            if imgui.button("+ 添加扫描目录"):
                dlgs = current_dialogs()
                if dlgs is not None:
                    dlgs.select_folder("选择要扫描程序的目录", callback=self._on_scan_dir_picked)
        imgui.same_line()
        with accent_button(theme):
            if imgui.button("立即重新扫描索引"):
                self.launcher.refresh_programs()
                self.toast("正在后台重新扫描程序目录...", "info")
        imgui.separator()

        del_idx: int | None = None
        for idx, spec in enumerate(cfg.scan_dirs):
            imgui.push_id(f"sdir_{idx}")
            ch_e, nv_e = imgui.checkbox("##en", spec.enabled)
            if ch_e:
                spec.enabled = nv_e
                self.launcher.save_config()
                self.launcher.refresh_programs()
            imgui.same_line()
            imgui.set_next_item_width(max(240.0, imgui.get_content_region_avail().x - 245.0))
            ch_p, nv_p = imgui.input_text("##path", spec.path)
            if ch_p:
                spec.path = nv_p
                self.launcher.save_config()
            imgui.same_line()
            imgui.text_colored(theme.text_muted, "深度:")
            imgui.same_line()
            ch_d, nv_d = int_stepper("##dep", spec.max_depth, 1, 6, 1, 1, width=96.0)
            if ch_d:
                spec.max_depth = nv_d
                self.launcher.save_config()
                self.launcher.refresh_programs()
            imgui.same_line()
            with danger_button(theme):
                if imgui.button("删除"):
                    del_idx = idx
            imgui.pop_id()

        if del_idx is not None:
            cfg.scan_dirs.pop(del_idx)
            self.launcher.save_config()
            self.launcher.refresh_programs()
            self.toast("已移除扫描目录", "info")

    def _on_scan_dir_picked(self, folder: str | list[str]) -> None:
        if not folder:
            return
        p = folder[0] if isinstance(folder, (list, tuple)) else str(folder)
        if not p:
            return
        self.launcher.config.scan_dirs.append(ScanDirSpec(path=p, max_depth=2, enabled=True))
        self.launcher.save_config()
        self.launcher.refresh_programs()
        self.toast(f"已添加扫描目录: {p}", "ok")

    # ---------------- Sub-tab 3: Windows Settings ----------------
    def _render_win_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        with teal_button(theme):
            if imgui.button("+ 新增系统设置项"):
                self._open_ws_modal(None)
        has_sel = self._sel_ws is not None and self._sel_ws in self.launcher.win_settings
        imgui.same_line()
        if not has_sel:
            imgui.begin_disabled()
        with accent_button(theme):
            if imgui.button("编辑") and has_sel:
                self._open_ws_modal(self._sel_ws)
        imgui.same_line()
        if imgui.button("测试打开") and has_sel and self._sel_ws is not None:
            ok, msg = _launch_command_detached(self._sel_ws.command)
            self.toast(msg, "ok" if ok else "err")
        imgui.same_line()
        with danger_button(theme):
            if imgui.button("删除") and has_sel and self._sel_ws is not None:
                name = self._sel_ws.name
                self.launcher.win_settings.remove(self._sel_ws)
                self._sel_ws = None
                self.launcher.save_win_settings()
                self.toast(f"已删除设置项 {name}", "info")
        if not has_sel:
            imgui.end_disabled()
        imgui.separator()
        self.ws_table.render(self.launcher.win_settings, height=0.0)

    # ---------------- Sub-tab 4: Flow Commander ----------------
    def _open_cmd_detail(self, row: tuple[str, Command]) -> None:
        self._detail_cmd = row
        self.cmd_detail_modal.open()

    def _render_cmd_detail_modal(self) -> None:
        if self._detail_cmd is None:
            return
        rule_lbl, cmd = self._detail_cmd
        act = cmd.action
        imgui.text(f"所属规则：{rule_lbl}")
        imgui.text(f"命令名称：{cmd.name}")
        if cmd.subtitle:
            imgui.text_wrapped(f"说明：{cmd.subtitle}")
        imgui.separator()
        imgui.text(f"动作类型：{_action_type_label(act)}")
        if act is None:
            imgui.text("（无动作定义）")
        elif act.action_type == "dc":
            imgui.text(f"DC 命令：{act.dc_command}")
            if act.dc_params:
                imgui.text(f"参数：{act.dc_params}")
        elif act.action_type == "menu":
            imgui.text(f"WM_COMMAND ID：{act.menu_id} (0x{act.menu_id:X})")
        elif act.action_type == "python":
            imgui.text("Python 脚本：")
            imgui.input_text_multiline(
                "##cmd_py_ro",
                act.code or act.module,
                ImVec2(-1.0, 160.0),
                imgui.InputTextFlags_.read_only,
            )
        else:
            imgui.text("执行步骤：")
            for i, st in enumerate(act.sequence, 1):
                rep = f" ×{st.repeat}" if st.repeat > 1 else ""
                imgui.bullet_text(f"{i}. [{st.verb}] {st.value}{rep}  (delay {st.delay_after:.2f}s)")

    def _render_commander_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        cmd_cfg = self.launcher.commander
        rules = cmd_cfg.list_rules()

        with accent_button(theme):
            if imgui.button("热重载 Commander"):
                cmd_cfg.force_reload()
                if cmd_cfg.last_error:
                    self.toast(f"重载失败: {cmd_cfg.last_error}", "err")
                else:
                    self.toast(f"Commander 已重载 ({cmd_cfg.command_count} 命令)", "ok")
        imgui.same_line()
        if imgui.button("编辑 commands.toml"):
            self._jump_toml(self.launcher.commander_path)
        imgui.same_line()
        if imgui.button("打开目录"):
            open_in_explorer(str(self.launcher.commander_path.parent))
        imgui.same_line(0.0, 14.0)
        summary = (
            f"{cmd_cfg.file_count} 文件 · {cmd_cfg.rule_count} 条规则 · "
            f"{cmd_cfg.command_count} 条命令（含 {cmd_cfg.dc_expanded_count} 条 DC 内置）"
        )
        imgui.text_colored(theme.text_muted, summary)
        if cmd_cfg.last_error:
            imgui.text_colored(theme.red, f"解析错误: {cmd_cfg.last_error}")
        imgui.separator()

        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(210.0, min(265.0, avail.x * 0.25))
        right_w = max(320.0, avail.x - left_w - gap)
        h = max(200.0, avail.y)

        if self._sel_cmd_rule_idx >= len(rules):
            self._sel_cmd_rule_idx = -1

        # Left: Window rules list
        imgui.begin_child("##CmdRulesList", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            total_cmds = sum(len(r.commands) for r in rules)
            if imgui.selectable(f"全部窗口规则 ({total_cmds})##cr_all", self._sel_cmd_rule_idx == -1)[0]:
                self._sel_cmd_rule_idx = -1
            imgui.separator()
            for idx, r in enumerate(rules):
                lbl = _rule_label(r)
                if imgui.selectable(f"{lbl} ({len(r.commands)})##cr_{idx}", self._sel_cmd_rule_idx == idx)[0]:
                    self._sel_cmd_rule_idx = idx
                if imgui.is_item_hovered():
                    tip = f"exe: {r.exe or '*'}\nclass: {r.class_name or '*'}\ntitle: {r.title or '*'}"
                    if r.builtin:
                        tip += f"\nbuiltin: {r.builtin}"
                    imgui.set_tooltip(tip)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right: Commands table
        imgui.begin_child("##CmdItemsPane", ImVec2(right_w, h), imgui.ChildFlags_.borders)
        try:
            rows: list[tuple[str, Command]] = []
            if self._sel_cmd_rule_idx == -1:
                for r in rules:
                    rl = _rule_label(r)
                    for c in r.commands:
                        rows.append((rl, c))
            else:
                r = rules[self._sel_cmd_rule_idx]
                rl = _rule_label(r)
                imgui.text_colored(
                    theme.teal,
                    f"匹配条件：exe={r.exe or '*'}  |  class={r.class_name or '*'}  |  title={r.title or '*'}",
                )
                if r.exclude:
                    imgui.same_line(0.0, 12.0)
                    imgui.text_colored(theme.text_muted, f"排除: {', '.join(r.exclude[:4])}")
                for c in r.commands:
                    rows.append((rl, c))
                imgui.separator()

            self.cmd_table.render(rows, height=0.0)
        finally:
            imgui.end_child()

    # ---------------- Sub-tab 5: Topmost & MRU History ----------------
    def _render_topmost_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(320.0, avail.x * 0.54)
        right_w = max(240.0, avail.x - left_w - gap)
        h = max(200.0, avail.y)

        # Left: Topmost rules
        imgui.begin_child("##TopmostPane", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.text("查询置顶规则（Set as topmost for this query）")
            imgui.same_line(max(220.0, left_w - 150.0))
            if imgui.small_button("编辑 TOML##tm_toml"):
                self.launcher.save_topmost()
                self._jump_toml(self.launcher.topmost_path)

            imgui.set_next_item_width(130.0)
            _, self._tm_query_buf = imgui.input_text_with_hint("##tm_q", "查询词 (空用 *)", self._tm_query_buf)
            imgui.same_line()
            imgui.set_next_item_width(max(120.0, left_w - 280.0))
            _, self._tm_id_buf = imgui.input_text_with_hint("##tm_id", "项目 ID (如 fav:workspace)", self._tm_id_buf)
            imgui.same_line()
            with teal_button(theme):
                if imgui.button("保存##tm_add"):
                    q = self._tm_query_buf.strip()
                    iid = self._tm_id_buf.strip()
                    if not iid:
                        self.toast("请输入项目 ID", "warn")
                    else:
                        self.launcher.set_topmost(q if q != "*" else "", iid)
                        self._tm_query_buf = ""
                        self._tm_id_buf = ""
                        self.toast("已保存置顶规则", "ok")
            imgui.same_line()
            has_sel = self._sel_topmost_key is not None and self._sel_topmost_key in self.launcher.topmost
            if not has_sel:
                imgui.begin_disabled()
            with danger_button(theme):
                if imgui.button("删除##tm_del") and has_sel and self._sel_topmost_key is not None:
                    del self.launcher.topmost[self._sel_topmost_key]
                    self._sel_topmost_key = None
                    self.launcher.save_topmost()
                    self.toast("已删除置顶规则", "info")
            if not has_sel:
                imgui.end_disabled()

            imgui.separator()
            rows = sorted(self.launcher.topmost.items(), key=lambda kv: kv[0])
            self.topmost_table.render(rows, height=0.0)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right: MRU Launch Counts
        imgui.begin_child("##MruPane", ImVec2(right_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.align_text_to_frame_padding()
            imgui.text(f"启动次数统计 ({len(self.launcher.mru)} 项)")
            imgui.same_line(max(140.0, right_w - 92.0))
            with danger_button(theme):
                if imgui.small_button("清空计数"):
                    self.launcher.reset_mru()
                    self.toast("已清空启动次数记录", "info")
            imgui.separator()
            mru_rows = sorted(self.launcher.mru.items(), key=lambda kv: (-kv[1], kv[0]))
            self.mru_table.render(mru_rows, height=0.0)
        finally:
            imgui.end_child()

    # ---------------- Sub-tab: Openers ----------------
    def _render_openers_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        openers = self.launcher.config.openers
        with teal_button(theme):
            if imgui.button("+ 新增打开方式"):
                self._open_opener_modal(None)
        has_sel = self._sel_opener is not None and self._sel_opener in openers
        imgui.same_line()
        if not has_sel:
            imgui.begin_disabled()
        with accent_button(theme):
            if imgui.button("编辑##op_ed") and has_sel:
                self._open_opener_modal(self._sel_opener)
        imgui.same_line()
        with danger_button(theme):
            if imgui.button("删除##op_del") and has_sel and self._sel_opener is not None:
                name = self._sel_opener.name
                openers.remove(self._sel_opener)
                self._sel_opener = None
                self.launcher.save_config()
                self.toast(f"已删除打开方式 {name}", "info")
        if not has_sel:
            imgui.end_disabled()
        imgui.same_line(0.0, 14.0)
        imgui.text_colored(
            theme.text_muted,
            "提示：match 填 dir 表示文件夹，填 .toml, .conf 等表示后缀；args 中 {path} 会替换为目标路径",
        )
        imgui.separator()
        self.opener_table.render(openers, height=0.0)

    def _open_opener_modal(self, rule: OpenerRule | None) -> None:
        self._ed_opener = rule
        if rule is not None:
            self._o_id = rule.id
            self._o_name = rule.name
            self._o_match = ", ".join(rule.match)
            self._o_prog = rule.program
            self._o_args = rule.args
            self._o_en = rule.enabled
            self._o_source = rule.source
        else:
            self._o_id = ""
            self._o_name = ""
            self._o_match = ".toml, .conf, .txt"
            self._o_prog = ""
            self._o_args = "{path}"
            self._o_en = True
            self._o_source = "local"
        self.opener_modal.open()

    def _render_opener_modal(self) -> None:
        imgui.text("规则 ID（英文标识，如 dir_dc / text_cudatext）:")
        imgui.set_next_item_width(-1.0)
        _, self._o_id = imgui.input_text("##op_id", self._o_id)

        imgui.spacing()
        imgui.text("显示名称:")
        imgui.set_next_item_width(-1.0)
        _, self._o_name = imgui.input_text("##op_name", self._o_name)

        imgui.spacing()
        imgui.text("匹配类型（逗号分隔：dir 表示文件夹，或 .toml, .conf, .txt）:")
        imgui.set_next_item_width(-1.0)
        _, self._o_match = imgui.input_text("##op_match", self._o_match)

        imgui.spacing()
        imgui.text("打开程序路径 (.exe):")
        bw = 68.0
        imgui.set_next_item_width(max(160.0, imgui.get_content_region_avail().x - bw - 8.0))
        _, self._o_prog = imgui.input_text("##op_prog", self._o_prog)
        imgui.same_line()
        if imgui.button("浏览...##op_br", ImVec2(bw, 0.0)):
            dlgs = current_dialogs()
            if dlgs is not None:
                self._reopen_modal = self.opener_modal
                dlgs.open_file("选择打开程序", filters=["可执行文件 (*.exe)", "*.exe"], callback=self._on_opener_prog_picked)

        imgui.spacing()
        imgui.text("参数模板（{path} 会替换为目标文件或文件夹路径）:")
        imgui.set_next_item_width(-1.0)
        _, self._o_args = imgui.input_text("##op_args", self._o_args)

        imgui.spacing()
        _, self._o_en = imgui.checkbox("启用该打开方式", self._o_en)
        imgui.spacing()
        self._o_source = render_source_selector("opener_rule", getattr(self, "_o_source", "local"))

    def _on_opener_prog_picked(self, paths: str | list[str]) -> None:
        if not paths:
            return
        p = paths[0] if isinstance(paths, (list, tuple)) else str(paths)
        if p:
            self._o_prog = p

    def _confirm_opener_modal(self) -> None:
        oid = self._o_id.strip()
        prog = self._o_prog.strip()
        if not oid or not prog:
            self.toast("规则 ID 和打开程序路径不能为空", "warn")
            return
        matches = [m.strip().lower() for m in self._o_match.replace(";", ",").split(",") if m.strip()]
        name = self._o_name.strip() or oid
        args = self._o_args.strip() or "{path}"
        if self._ed_opener is not None:
            self._ed_opener.id = oid
            self._ed_opener.name = name
            self._ed_opener.match = matches
            self._ed_opener.program = prog
            self._ed_opener.args = args
            self._ed_opener.enabled = self._o_en
            self._ed_opener.source = getattr(self, "_o_source", "local")
        else:
            self.launcher.config.openers.append(
                OpenerRule(
                    id=oid,
                    name=name,
                    match=matches,
                    program=prog,
                    args=args,
                    enabled=self._o_en,
                    source=getattr(self, "_o_source", "local"),
                )
            )
        self.launcher.save_config()
        where = "仓库" if getattr(self, "_o_source", "local") == "repo" else "本地"
        self.toast(f"已保存打开方式 {name}（{where}）", "ok")

    # ---------------- Modals ----------------
    def _open_fav_modal(self, item: FavoriteItem | None) -> None:
        self._ed_fav = item
        if item is not None:
            self._f_name = item.name
            self._f_group = item.group
            self._f_sub = item.subtitle
            self._f_cmd = item.command
            self._f_kw = item.keywords
            self._f_opener = item.opener
            self._f_en = item.enabled
            self._f_source = item.source
        else:
            self._f_name = ""
            self._f_group = self._sel_group_id if self._sel_group_id != "all" else "tools"
            self._f_sub = ""
            self._f_cmd = ""
            self._f_kw = ""
            self._f_opener = ""
            self._f_en = True
            self._f_source = "local"
        self.fav_modal.open()

    def _render_fav_modal(self) -> None:
        imgui.text("名称:")
        imgui.set_next_item_width(-1.0)
        _, self._f_name = imgui.input_text("##fn", self._f_name)

        imgui.spacing()
        imgui.text("所属分组:")
        gids = [g.id for g in self.launcher.groups]
        gnames = [g.name for g in self.launcher.groups]
        gidx = gids.index(self._f_group) if self._f_group in gids else 0
        imgui.set_next_item_width(-1.0)
        ch_g, ng = imgui.combo("##fg", gidx, gnames)
        if ch_g and 0 <= ng < len(gids):
            self._f_group = gids[ng]

        imgui.spacing()
        imgui.text("启动命令 / 文件 / 文件夹路径（可带参数）:")
        bw = 68.0
        imgui.set_next_item_width(max(160.0, imgui.get_content_region_avail().x - bw - 8.0))
        _, self._f_cmd = imgui.input_text("##fc", self._f_cmd)
        imgui.same_line()
        if imgui.button("浏览...", ImVec2(bw, 0.0)):
            dlgs = current_dialogs()
            if dlgs is not None:
                cur_p = self._f_cmd.split(";")[0].strip().strip('"')
                init_p = cur_p if cur_p and Path(cur_p).exists() else ""
                if init_p and Path(init_p).is_file():
                    init_p = str(Path(init_p).parent)
                self._reopen_modal = self.fav_modal
                if hasattr(dlgs, "open_path"):
                    dlgs.open_path("选择程序、文件或文件夹", initial_path=init_p, callback=self._on_fav_file_picked)
                else:
                    dlgs.open_file("选择程序或文件", initial_path=init_p, callback=self._on_fav_file_picked)

        imgui.spacing()
        imgui.text("说明（副标题）:")
        imgui.set_next_item_width(-1.0)
        _, self._f_sub = imgui.input_text("##fs", self._f_sub)

        imgui.spacing()
        imgui.text("搜索关键词（空格分隔）:")
        imgui.set_next_item_width(-1.0)
        _, self._f_kw = imgui.input_text("##fk", self._f_kw)

        imgui.spacing()
        imgui.text("打开方式 (Opener):")
        op_ids = ["", "system"] + [o.id for o in self.launcher.config.openers]
        op_names = ["自动匹配（按文件/文件夹类型）", "系统默认 / 直接运行"] + [
            f"{o.name} ({o.id})" for o in self.launcher.config.openers
        ]
        op_idx = op_ids.index(self._f_opener) if self._f_opener in op_ids else 0
        imgui.set_next_item_width(-1.0)
        ch_o, no = imgui.combo("##f_op", op_idx, op_names)
        if ch_o and 0 <= no < len(op_ids):
            self._f_opener = op_ids[no]

        imgui.spacing()
        _, self._f_en = imgui.checkbox("启用", self._f_en)
        imgui.spacing()
        self._f_source = render_source_selector("fav_item", self._f_source)

    def _on_fav_file_picked(self, paths: str | list[str]) -> None:
        if not paths:
            return
        p = paths[0] if isinstance(paths, (list, tuple)) else str(paths)
        if p:
            self._f_cmd = p

    def _confirm_fav_modal(self) -> None:
        if not self._f_name.strip() or not self._f_cmd.strip():
            self.toast("名称和命令不能为空", "warn")
            return
        if self._ed_fav is not None:
            self._ed_fav.name = self._f_name.strip()
            self._ed_fav.group = self._f_group
            self._ed_fav.subtitle = self._f_sub.strip()
            self._ed_fav.command = self._f_cmd.strip()
            self._ed_fav.keywords = self._f_kw.strip()
            self._ed_fav.opener = self._f_opener
            self._ed_fav.enabled = self._f_en
            self._ed_fav.source = self._f_source
        else:
            self.launcher.favorites.append(
                FavoriteItem(
                    name=self._f_name.strip(),
                    command=self._f_cmd.strip(),
                    group=self._f_group,
                    subtitle=self._f_sub.strip(),
                    keywords=self._f_kw.strip(),
                    enabled=self._f_en,
                    opener=self._f_opener,
                    source=self._f_source,
                )
            )
        self.launcher.save_favorites()
        where = "仓库 configs" if self._f_source == "repo" else "本地 configs.local"
        self.toast(f"已保存自定义启动项到 {where}", "ok")

    def _open_grp_modal(self, grp: LauncherGroup | None) -> None:
        self._ed_grp = grp
        if grp is not None:
            self._g_id = grp.id
            self._g_name = grp.name
            self._g_icon = grp.icon
            self._g_color = grp.color
        else:
            self._g_id = ""
            self._g_name = ""
            self._g_icon = "tools"
            self._g_color = "accent"
        self.grp_modal.open()

    def _render_grp_modal(self) -> None:
        imgui.text("分组标识 ID (英文):")
        imgui.set_next_item_width(-1.0)
        if self._ed_grp is not None:
            imgui.begin_disabled()
        _, self._g_id = imgui.input_text("##gid", self._g_id)
        if self._ed_grp is not None:
            imgui.end_disabled()

        imgui.spacing()
        imgui.text("分组显示名称:")
        imgui.set_next_item_width(-1.0)
        _, self._g_name = imgui.input_text("##gname", self._g_name)

        imgui.spacing()
        theme = self._theme
        if theme is not None:
            imgui.text("矢量图标:")
            ch_i, ni = icon_picker_combo("##gicon", self._g_icon, theme, color_key=self._g_color, width=-1.0)
            if ch_i:
                self._g_icon = ni

            imgui.spacing()
            imgui.text("主题配色:")
            ch_c, nc = color_picker_combo("##gcol", self._g_color, theme, width=-1.0)
            if ch_c:
                self._g_color = nc

    def _confirm_grp_modal(self) -> None:
        gid = self._g_id.strip()
        gname = self._g_name.strip()
        if not gid or not gname:
            self.toast("分组 ID 和名称不能为空", "warn")
            return
        if self._ed_grp is not None:
            self._ed_grp.name = gname
            self._ed_grp.icon = self._g_icon
            self._ed_grp.color = self._g_color
        else:
            if any(g.id == gid for g in self.launcher.groups):
                self.toast(f"分组 ID {gid!r} 已存在", "warn")
                return
            self.launcher.groups.append(LauncherGroup(gid, gname, self._g_icon, self._g_color))
        self.launcher.save_favorites()
        self.toast(f"已保存分组「{gname}」", "ok")

    def _open_ws_modal(self, item: WinSettingItem | None) -> None:
        self._ed_ws = item
        if item is not None:
            self._w_name = item.name
            self._w_cmd = item.command
            self._w_kw = item.keywords
            self._w_en = item.enabled
            self._w_source = item.source
        else:
            self._w_name = ""
            self._w_cmd = "ms-settings:"
            self._w_kw = ""
            self._w_en = True
            self._w_source = "local"
        self.ws_modal.open()

    def _render_ws_modal(self) -> None:
        imgui.text("设置名称:")
        imgui.set_next_item_width(-1.0)
        _, self._w_name = imgui.input_text("##wn", self._w_name)
        imgui.spacing()
        imgui.text("命令或 ms-settings: URI:")
        imgui.set_next_item_width(-1.0)
        _, self._w_cmd = imgui.input_text("##wc", self._w_cmd)
        imgui.spacing()
        imgui.text("搜索关键词（中英文空格分隔）:")
        imgui.set_next_item_width(-1.0)
        _, self._w_kw = imgui.input_text("##wk", self._w_kw)
        imgui.spacing()
        _, self._w_en = imgui.checkbox("启用", self._w_en)
        imgui.spacing()
        self._w_source = render_source_selector("ws_item", self._w_source)

    def _confirm_ws_modal(self) -> None:
        if not self._w_name.strip() or not self._w_cmd.strip():
            self.toast("名称和命令不能为空", "warn")
            return
        if self._ed_ws is not None:
            self._ed_ws.name = self._w_name.strip()
            self._ed_ws.command = self._w_cmd.strip()
            self._ed_ws.keywords = self._w_kw.strip()
            self._ed_ws.enabled = self._w_en
            self._ed_ws.source = self._w_source
        else:
            self.launcher.win_settings.append(
                WinSettingItem(
                    name=self._w_name.strip(),
                    command=self._w_cmd.strip(),
                    keywords=self._w_kw.strip(),
                    enabled=self._w_en,
                    source=self._w_source,
                )
            )
        self.launcher.save_win_settings()
        where = "仓库 configs" if self._w_source == "repo" else "本地 configs.local"
        self.toast(f"已保存 Windows 设置项到 {where}", "ok")

    # ------------------------------------------------------------------
    # Sub-tab: External imgui-kit App Commands
    # ------------------------------------------------------------------
    def _render_external_cmds_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        cfg = self.launcher.config
        ov = self.launcher.external_overrides
        apps = self.launcher.external_apps

        # Row 1: Prefix + Mix toggle + Refresh + Open Registry + Edit TOML
        imgui.align_text_to_frame_padding()
        imgui.text("分类前导词:")
        imgui.same_line(0.0, 6.0)
        imgui.set_next_item_width(48.0)
        ch_pf, nv_pf = imgui.input_text("##ext_prefix", cfg.external_prefix)
        if ch_pf:
            clean_pf = nv_pf.strip()
            if clean_pf and " " not in clean_pf:
                cfg.external_prefix = clean_pf
                self.launcher.save_config()

        imgui.same_line(0.0, 12.0)
        ch_mix, nv_mix = imgui.checkbox(
            f"无前导混入全部搜索 ({cfg.external_prefix}+空格)",
            cfg.mix_external_without_prefix,
        )
        if ch_mix:
            cfg.mix_external_without_prefix = nv_mix
            self.launcher.save_config()

        imgui.same_line(0.0, 12.0)
        imgui.align_text_to_frame_padding()
        imgui.text("/ 剪贴板条数:")
        imgui.same_line(0.0, 4.0)
        ch_cl, nv_cl = int_stepper("##ext_clip_n", cfg.clipboard_args_limit, step=5, min_val=5, max_val=200, width=104.0)
        if ch_cl:
            cfg.clipboard_args_limit = nv_cl
            self.launcher.save_config()

        imgui.same_line(0.0, 14.0)
        with teal_button(theme):
            if imgui.button("刷新注册表##ext_ref"):
                self.launcher.refresh_external_apps()
                total_c = sum(len(a.commands) for a in self.launcher.external_apps)
                self.toast(f"已发现 {len(self.launcher.external_apps)} 个外部应用，共 {total_c} 条命令", "ok")

        imgui.same_line()
        if imgui.button("打开注册目录##ext_dir"):
            rdir = self.launcher.get_external_registry_dir()
            rdir.mkdir(parents=True, exist_ok=True)
            open_in_explorer(str(rdir))

        if self.on_open_toml_file is not None:
            imgui.same_line()
            if imgui.button("查看 local TOML##ext_toml"):
                self._jump_toml(self.launcher.external_overrides_path)

        # Row 2: App Filter + Search + Per-app bulk actions
        app_ids = [a.app_id for a in apps]
        if self._ext_app_filter != "all" and self._ext_app_filter not in app_ids:
            self._ext_app_filter = "all"

        cur_app = next((a for a in apps if a.app_id == self._ext_app_filter), None)
        cur_lbl = (
            f"全部应用 ({len(apps)})"
            if cur_app is None
            else f"{cur_app.app_name} ({'在线' if cur_app.is_online else '离线'})"
        )
        imgui.set_next_item_width(220.0)
        if imgui.begin_combo("##ext_app_filter", cur_lbl):
            if imgui.selectable(f"全部应用 ({len(apps)})##ext_f_all", self._ext_app_filter == "all")[0]:
                self._ext_app_filter = "all"
            for a in apps:
                st = "在线" if a.is_online else "离线"
                if imgui.selectable(f"{a.app_name} ({st}, {len(a.commands)}条)##ext_f_{a.app_id}", self._ext_app_filter == a.app_id)[0]:
                    self._ext_app_filter = a.app_id
            imgui.end_combo()

        imgui.same_line(0.0, 10.0)
        imgui.set_next_item_width(240.0)
        _, self._ext_search_buf = imgui.input_text_with_hint(
            "##ext_search", "搜索命令名称、分类、ID…", self._ext_search_buf
        )

        if cur_app is not None:
            imgui.same_line(0.0, 12.0)
            app_en = ov.is_app_enabled(cur_app.app_id)
            ch_ae, nv_ae = imgui.checkbox("启用此应用##ext_app_en", app_en)
            if ch_ae:
                ov.set_app_enabled(cur_app.app_id, nv_ae)
                self.launcher.save_external_overrides()
            imgui.same_line(0.0, 8.0)
            if imgui.small_button("全部切焦点##ext_all_fo"):
                for c in cur_app.commands:
                    ov.set_command(cur_app.app_id, c.id, focus=True)
                self.launcher.save_external_overrides()
                self.toast(f"已将「{cur_app.app_name}」全部命令设为切焦点", "ok")
            imgui.same_line()
            if imgui.small_button("全部静默##ext_all_si"):
                for c in cur_app.commands:
                    ov.set_command(cur_app.app_id, c.id, focus=False)
                self.launcher.save_external_overrides()
                self.toast(f"已将「{cur_app.app_name}」全部命令设为静默执行", "ok")
            imgui.same_line()
            if imgui.small_button("重置默认##ext_reset"):
                ov.reset_app(cur_app.app_id)
                self.launcher.save_external_overrides()
                self.toast(f"已重置「{cur_app.app_name}」的本地覆盖设置", "info")

        imgui.spacing()
        imgui.text_colored(
            theme.text_muted,
            "提示：修改「启用」或「切焦点」会实时保存到 configs.local/external_commands.toml；取消「切焦点」表示在线触发时不抢当前窗口焦点。",
        )
        imgui.separator()

        # Build filtered command rows
        fq = self._ext_search_buf.strip().lower()
        rows = []
        for a in apps:
            if self._ext_app_filter != "all" and a.app_id != self._ext_app_filter:
                continue
            for c in a.commands:
                if fq:
                    hay = f"{a.app_name} {a.app_id} {c.title} {c.category} {c.keywords} {c.id}".lower()
                    if fq not in hay:
                        continue
                rows.append((a, c))

        if not apps:
            imgui.spacing()
            imgui.text_colored(
                theme.text_muted,
                f"尚未发现已注册的外部 imgui-kit 应用。启动任意接入 CommandBus 的程序后点击「刷新注册表」。\n注册目录：{self.launcher.get_external_registry_dir()}",
            )
            return

        if not rows:
            imgui.spacing()
            imgui.text_colored(theme.text_muted, "没有匹配的外部命令。")
            return

        tbl_flags = (
            imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.sortable
            | imgui.TableFlags_.sort_tristate
        )
        if imgui.begin_table("##ext_cmds_tbl", 6, tbl_flags, ImVec2(0.0, 0.0)):
            imgui.table_setup_scroll_freeze(0, 1)
            imgui.table_setup_column("应用", imgui.TableColumnFlags_.width_fixed, 150.0)
            imgui.table_setup_column("命令名称", imgui.TableColumnFlags_.width_stretch, 1.5)
            imgui.table_setup_column("分类", imgui.TableColumnFlags_.width_fixed, 100.0)
            imgui.table_setup_column("启用", imgui.TableColumnFlags_.width_fixed, 56.0)
            imgui.table_setup_column("切焦点", imgui.TableColumnFlags_.width_fixed, 64.0)
            imgui.table_setup_column("操作 / ID", imgui.TableColumnFlags_.width_stretch, 1.1)
            imgui.table_headers_row()

            sort_specs = imgui.table_get_sort_specs()
            if sort_specs is not None and sort_specs.specs_dirty:
                if sort_specs.specs_count > 0:
                    sp = sort_specs.get_specs(0)
                    self._ext_sort_col = int(sp.column_index)
                    self._ext_sort_desc = sp.sort_direction == imgui.SortDirection.descending
                else:
                    self._ext_sort_col = -1
                    self._ext_sort_desc = False
                sort_specs.specs_dirty = False

            if self._ext_sort_col >= 0:
                col_i = self._ext_sort_col

                def _sort_key(pair):
                    a_it, c_it = pair
                    if col_i == 0:
                        return (a_it.app_name.lower(), not a_it.is_online, c_it.title.lower())
                    if col_i == 1:
                        return (c_it.title.lower(), a_it.app_name.lower())
                    if col_i == 2:
                        return ((c_it.category or "").lower(), c_it.title.lower())
                    if col_i == 3:
                        return (int(ov.get_command(a_it.app_id, c_it.id).enabled), a_it.app_name.lower(), c_it.title.lower())
                    if col_i == 4:
                        return (int(ov.get_command(a_it.app_id, c_it.id).focus), a_it.app_name.lower(), c_it.title.lower())
                    return (c_it.id.lower(), a_it.app_name.lower())

                rows.sort(key=_sort_key, reverse=self._ext_sort_desc)

            for idx, (a, c) in enumerate(rows):
                app_en = ov.is_app_enabled(a.app_id)
                c_ov = ov.get_command(a.app_id, c.id)
                imgui.table_next_row()
                imgui.push_id(f"ext_r_{idx}_{a.app_id}_{c.id}")

                # Col 0: App name + online badge
                imgui.table_set_column_index(0)
                st_col = theme.teal if a.is_online else theme.text_muted
                st_dot = "● " if a.is_online else "○ "
                imgui.text_colored(st_col, f"{st_dot}{a.app_name}")

                # Col 1: Command title
                imgui.table_set_column_index(1)
                if app_en and c_ov.enabled:
                    imgui.text(c.title)
                else:
                    imgui.text_colored(theme.text_muted, c.title)

                # Col 2: Category
                imgui.table_set_column_index(2)
                imgui.text_colored(theme.text_muted, c.category or "—")

                # Col 3: Enabled checkbox
                imgui.table_set_column_index(3)
                ch_e, nv_e = imgui.checkbox("##en", c_ov.enabled)
                if ch_e:
                    ov.set_command(a.app_id, c.id, enabled=nv_e)
                    self.launcher.save_external_overrides()

                # Col 4: Focus checkbox
                imgui.table_set_column_index(4)
                ch_f, nv_f = imgui.checkbox("##fo", c_ov.focus)
                if ch_f:
                    ov.set_command(a.app_id, c.id, focus=nv_f)
                    self.launcher.save_external_overrides()

                # Col 5: Test Run button + command ID
                imgui.table_set_column_index(5)
                if imgui.small_button("测试##run"):
                    self.launcher.invoke_external_command(
                        a,
                        c,
                        on_done=lambda ok, msg: self.toast(msg, "ok" if ok else "err"),
                    )
                imgui.same_line(0.0, 8.0)
                imgui.text_colored(theme.text_muted, c.id)

                imgui.pop_id()
            imgui.end_table()
