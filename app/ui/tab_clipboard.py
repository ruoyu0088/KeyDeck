"""Clipboard Manager Settings Tab (docking, size, TOML groups/clips, SQLite history, exclusions)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import (
    Column,
    DataTable,
    ModalDialog,
    TabControl,
    TabItem,
    ThemePalette,
    accent_button,
    copy_text,
    current_fonts,
    danger_button,
    int_stepper,
    teal_button,
)

from ..clipboard.config import (
    ClipGroup,
    ClipItem,
    ClipboardStyleConfig,
    META_FIELD_OPTIONS,
)
from ..clipboard.engine import (
    ClipSearchResult,
    ClipboardEngine,
    _one_line_preview,
    extract_body_lines,
)
from ..clipboard.store import HistoryEntry
from ..core.main_kb_enhancer import parse_trigger
from .clipboard_view import draw_clip_card, resolve_style_color
from .launcher_icons import color_picker_combo, draw_launcher_icon, icon_picker_combo
from .source_picker import render_source_selector, source_col_label


class ClipboardSettingsTab:
    def __init__(
        self,
        *,
        clipboard: ClipboardEngine,
        on_hotkey_changed: Callable[[], None],
        on_open_clipboard_now: Callable[[], None],
        on_open_toml_file: Callable[[Path | None], None] | None = None,
        get_hotkey_text: Callable[[], str] | None = None,
        on_open_enhancer: Callable[[], None] | None = None,
        toast: Callable[[str, str], None],
    ) -> None:
        self.clipboard = clipboard
        self.on_hotkey_changed = on_hotkey_changed
        self.on_open_clipboard_now = on_open_clipboard_now
        self.on_open_toml_file = on_open_toml_file
        self.get_hotkey_text = get_hotkey_text
        self.on_open_enhancer = on_open_enhancer
        self.toast = toast

        self._hk_buf: str = clipboard.config.hotkey
        self._sep_buf: str = clipboard.config.merge_separator.replace("\n", "\\n")
        self._meta_sep_buf: str = clipboard.config.style.meta_separator
        self._excl_buf: str = ""
        self._sel_group_id: str = "all"
        self._sel_clip: ClipItem | None = None
        self._sel_hist: HistoryEntry | None = None
        self._theme: ThemePalette | None = None

        self.clips_table = DataTable[ClipItem](
            "##clips_tbl",
            columns=[
                Column("en", "状态", lambda r: "✓" if r.enabled else "停", width=52.0),
                Column("src", "来源", source_col_label, width=56.0),
                Column("title", "标题", lambda r: r.title, width=180.0),
                Column("grp", "分组", self._group_name, width=100.0),
                Column("content", "内容摘要", lambda r: _one_line_preview(r.content, 80), stretch=True),
                Column("kw", "关键词", lambda r: r.keywords or "—", width=130.0),
            ],
            row_key=lambda r: str(id(r)),
            searchable=True,
            search_hint="搜索常用片段标题或内容...",
            empty_text="暂无固定片段（点击 + 新增片段）",
            on_select=lambda rows: setattr(self, "_sel_clip", rows[0] if rows else None),
            on_double_click=self._open_clip_modal,
        )

        self.hist_table = DataTable[HistoryEntry](
            "##clip_hist_tbl",
            columns=[
                Column("pin", "顶", lambda r: "★" if r.pinned else "", width=36.0),
                Column("kind", "类型", lambda r: {"rich": "富文本", "image": "图片", "files": f"文件({len(r.files)})"}.get(r.kind, "文本"), width=74.0),
                Column("src", "来源", lambda r: r.source_app or "—", width=130.0),
                Column("txt", "内容摘要", lambda r: _one_line_preview(r.text, 90), stretch=True),
            ],
            row_key=lambda r: str(r.id),
            searchable=True,
            search_hint="搜索剪贴板历史记录...",
            empty_text="暂无剪贴板历史记录",
            on_select=lambda rows: setattr(self, "_sel_hist", rows[0] if rows else None),
        )

        # Clip modal
        self._ed_clip: ClipItem | None = None
        self._c_title = ""
        self._c_group = "common"
        self._c_content = ""
        self._c_kw = ""
        self._c_en = True
        self._c_source = "local"
        self.clip_modal = ModalDialog(
            "##clip_item_modal",
            "编辑常用片段",
            content=self._render_clip_modal,
            size=(560.0, 0.0),
            confirm_label="保存",
            cancel_label="取消",
            on_confirm=self._confirm_clip_modal,
        )

        # Group modal
        self._ed_grp: ClipGroup | None = None
        self._g_id = ""
        self._g_name = ""
        self._g_icon = "tools"
        self._g_color = "accent"
        self.grp_modal = ModalDialog(
            "##clip_grp_modal",
            "编辑剪贴板分组",
            content=self._render_grp_modal,
            size=(420.0, 0.0),
            confirm_label="保存分组",
            cancel_label="取消",
            on_confirm=self._confirm_grp_modal,
        )

        self.sub_tabs = TabControl(
            "##clipboard_subtabs",
            [
                TabItem("clips", "常用分组与片段 (clips.toml)", self._render_clips_pane),
                TabItem("history", "历史记录 (SQLite)", self._render_history_pane),
                TabItem("style", "显示样式", self._render_style_pane),
                TabItem("privacy", "隐私排除进程", self._render_privacy_pane),
            ],
            active_key="clips",
        )

    def _group_name(self, c: ClipItem) -> str:
        g = self.clipboard.group_map().get(c.group)
        return g.name if g else c.group

    def render(self, theme: ThemePalette) -> None:
        self._theme = theme
        self._render_top_bar(theme)
        self.sub_tabs.render(tab_style="underline", height=0.0, bordered=True, use_child=True)

    def render_modals(self) -> None:
        self.clip_modal.render()
        self.grp_modal.render()

    def _render_top_bar(self, theme: ThemePalette) -> None:
        cfg = self.clipboard.config
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() * 2.0 + style.item_spacing.y + style.window_padding.y * 2.0 + 4.0

        imgui.begin_child(
            "##ClipboardTopBar",
            ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            ch_en, nv_en = imgui.checkbox("启用剪贴板监听", cfg.enabled)
            if ch_en:
                cfg.enabled = nv_en
                self.clipboard.save_config()
                if nv_en:
                    self.clipboard.start()

            imgui.same_line(0.0, 14.0)
            imgui.align_text_to_frame_padding()
            imgui.text("停靠:")
            imgui.same_line()
            dock_opts = ["right", "left"]
            dock_lbls = ["右侧", "左侧"]
            didx = 0 if cfg.dock == "right" else 1
            imgui.set_next_item_width(72.0)
            ch_d, nd = imgui.combo("##clip_dock", didx, dock_lbls)
            if ch_d:
                cfg.dock = dock_opts[nd]
                self.clipboard.save_config()

            imgui.same_line(0.0, 12.0)
            imgui.align_text_to_frame_padding()
            imgui.text("宽:")
            imgui.same_line()
            ch_w, nw = int_stepper("##clip_w", cfg.width, step=20, min_val=320, max_val=860, width=130.0)
            if ch_w:
                cfg.width = nw
                self.clipboard.save_config()

            imgui.same_line(0.0, 12.0)
            imgui.align_text_to_frame_padding()
            imgui.text("高(%):")
            imgui.same_line()
            ch_h, nh = int_stepper("##clip_h", cfg.height_percent, step=5, min_val=40, max_val=100, width=116.0)
            if ch_h:
                cfg.height_percent = nh
                self.clipboard.save_config()

            imgui.same_line(0.0, 14.0)
            with accent_button(theme):
                if imgui.button("立即呼出剪贴板"):
                    self.on_open_clipboard_now()

            imgui.same_line()
            if imgui.button("编辑 TOML") and self.on_open_toml_file is not None:
                self.on_open_toml_file(self.clipboard.clips_path)

            # Row 2
            ch_bl, nv_bl = imgui.checkbox("失焦自动隐藏", cfg.auto_hide_on_blur)
            if ch_bl:
                cfg.auto_hide_on_blur = nv_bl
                self.clipboard.save_config()

            imgui.same_line(0.0, 14.0)
            imgui.align_text_to_frame_padding()
            imgui.text("合并分隔符:")
            imgui.same_line()
            imgui.set_next_item_width(64.0)
            ch_s, ns = imgui.input_text("##clip_sep", self._sep_buf)
            if ch_s:
                self._sep_buf = ns
                cfg.merge_separator = ns.replace("\\n", "\n").replace("\\t", "\t")
                self.clipboard.save_config()

            imgui.same_line(0.0, 14.0)
            imgui.align_text_to_frame_padding()
            hk_txt = self.get_hotkey_text() if self.get_hotkey_text is not None else "j+tab"
            imgui.text("呼出热键:")
            imgui.same_line()
            imgui.text_colored(theme.accent, hk_txt)
            if self.on_open_enhancer is not None:
                imgui.same_line(0.0, 6.0)
                if imgui.small_button("在「增强」配置##c_go_enh"):
                    self.on_open_enhancer()

            imgui.same_line(0.0, 14.0)
            imgui.text_colored(
                theme.text_muted,
                f"{len(self.clipboard.groups)} 分组 · {len(self.clipboard.clips)} 片段 · {self.clipboard.store.count()} 历史",
            )
        finally:
            imgui.end_child()

    # ---------------- Sub-tab 1: Groups & Clips ----------------
    def _render_clips_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(195.0, min(240.0, avail.x * 0.22))
        right_w = max(300.0, avail.x - left_w - gap)
        h = max(200.0, avail.y)

        imgui.begin_child("##ClipGroupsList", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.align_text_to_frame_padding()
            imgui.text("常用分组")
            imgui.same_line(max(90.0, left_w - 76.0))
            with teal_button(theme):
                if imgui.small_button("+ 分组##cg_add"):
                    self._open_grp_modal(None)
            imgui.separator()

            if imgui.selectable(f"全部 ({len(self.clipboard.clips)})##cg_all", self._sel_group_id == "all")[0]:
                self._sel_group_id = "all"

            dl = imgui.get_window_draw_list()
            for g in self.clipboard.groups:
                cnt = sum(1 for x in self.clipboard.clips if x.group == g.id)
                p = imgui.get_cursor_screen_pos()
                draw_launcher_icon(dl, p.x + 2.0, p.y + 1.0, 18.0, g.icon, g.color, theme)
                imgui.dummy(ImVec2(22.0, 20.0))
                imgui.same_line(0.0, 4.0)
                if imgui.selectable(
                    f"{g.name} ({cnt})##cg_{g.id}",
                    self._sel_group_id == g.id,
                    imgui.SelectableFlags_.allow_double_click,
                )[0]:
                    self._sel_group_id = g.id
                    if imgui.is_mouse_double_clicked(0):
                        self._open_grp_modal(g)
        finally:
            imgui.end_child()

        imgui.same_line()

        imgui.begin_child("##ClipsTablePane", ImVec2(right_w, h), imgui.ChildFlags_.borders)
        try:
            rows = (
                self.clipboard.clips
                if self._sel_group_id == "all"
                else [c for c in self.clipboard.clips if c.group == self._sel_group_id]
            )
            with teal_button(theme):
                if imgui.button("+ 新增片段"):
                    self._open_clip_modal(None)
            has_sel = self._sel_clip is not None and self._sel_clip in self.clipboard.clips
            imgui.same_line()
            if not has_sel:
                imgui.begin_disabled()
            with accent_button(theme):
                if imgui.button("编辑##cl_ed") and has_sel:
                    self._open_clip_modal(self._sel_clip)
            imgui.same_line()
            if imgui.button("复制内容") and has_sel and self._sel_clip is not None:
                copy_text(self._sel_clip.content)
                self.toast(f"已复制「{self._sel_clip.title}」", "ok")
            imgui.same_line()
            with danger_button(theme):
                if imgui.button("删除##cl_del") and has_sel and self._sel_clip is not None:
                    t = self._sel_clip.title
                    self.clipboard.clips.remove(self._sel_clip)
                    self._sel_clip = None
                    self.clipboard.save_clips()
                    self.toast(f"已删除片段 {t}", "info")
            if not has_sel:
                imgui.end_disabled()
            imgui.separator()
            self.clips_table.render(rows, height=0.0)
        finally:
            imgui.end_child()

    # ---------------- Sub-tab 2: History ----------------
    def _render_history_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        entries = self.clipboard.store.list_recent(limit=300)
        has_sel = self._sel_hist is not None and any(e.id == self._sel_hist.id for e in entries)

        if not has_sel:
            imgui.begin_disabled()
        with accent_button(theme):
            if imgui.button("置顶 / 取消置顶") and has_sel and self._sel_hist is not None:
                pinned = self.clipboard.store.toggle_pin(self._sel_hist.id)
                self.toast("已置顶" if pinned else "已取消置顶", "info")
        imgui.same_line()
        with teal_button(theme):
            if imgui.button("收藏到当前分组") and has_sel and self._sel_hist is not None:
                gid = self._sel_group_id if self._sel_group_id != "all" else (self.clipboard.groups[0].id if self.clipboard.groups else "common")
                self.clipboard.save_history_to_group(self._sel_hist, gid)
                self.toast("已保存到常用分组", "ok")
        imgui.same_line()
        with danger_button(theme):
            if imgui.button("删除选中") and has_sel and self._sel_hist is not None:
                self.clipboard.store.delete(self._sel_hist.id)
                self._sel_hist = None
                self.toast("已删除历史记录", "info")
        if not has_sel:
            imgui.end_disabled()

        imgui.same_line(0.0, 16.0)
        with danger_button(theme):
            if imgui.button("清空未置顶历史"):
                n = self.clipboard.store.clear_unpinned()
                self._sel_hist = None
                self.toast(f"已清空 {n} 条未置顶历史", "info")

        imgui.separator()
        self.hist_table.render(entries, height=0.0)

    # ---------------- Sub-tab 3: Display Style & Live Preview ----------------
    @staticmethod
    def _vec3_to_hex(rgb: list[float]) -> str:
        r = max(0, min(255, int(round(rgb[0] * 255.0))))
        g = max(0, min(255, int(round(rgb[1] * 255.0))))
        b = max(0, min(255, int(round(rgb[2] * 255.0))))
        return f"#{r:02X}{g:02X}{b:02X}"

    def _render_style_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        st = self.clipboard.config.style
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(360.0, min(520.0, avail.x * 0.50))
        right_w = max(300.0, avail.x - left_w - gap)
        h = max(240.0, avail.y)
        changed = False

        # Left: Style Controls
        imgui.begin_child("##ClipStyleControls", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.text_colored(theme.accent, "正文样式")
            imgui.separator()

            imgui.align_text_to_frame_padding()
            imgui.text("正文最多行数:")
            imgui.same_line(158.0)
            ch, nv = int_stepper("##st_lines", st.body_max_lines, step=1, min_val=1, max_val=8, width=120.0)
            if ch:
                st.body_max_lines = nv
                changed = True

            ch_w, nv_w = imgui.checkbox("超长单行自动软换行##st_bwrap", st.body_wrap)
            if ch_w:
                st.body_wrap = nv_w
                changed = True

            imgui.align_text_to_frame_padding()
            imgui.text("正文字号 (0=自动):")
            imgui.same_line(158.0)
            ch, nv = int_stepper("##st_bfsz", st.body_font_size, step=1, min_val=0, max_val=28, width=120.0)
            if ch:
                st.body_font_size = nv
                changed = True

            imgui.align_text_to_frame_padding()
            imgui.text("正文行距 (px):")
            imgui.same_line(158.0)
            ch, nv = int_stepper("##st_bgap", st.body_line_spacing, step=1, min_val=0, max_val=12, width=120.0)
            if ch:
                st.body_line_spacing = nv
                changed = True

            b_auto = not bool(st.body_color)
            ch_ba, nv_ba = imgui.checkbox("正文颜色跟随主题##st_bc_auto", b_auto)
            if ch_ba:
                if nv_ba:
                    st.body_color = ""
                else:
                    c = theme.text
                    st.body_color = self._vec3_to_hex([c.x, c.y, c.z])
                changed = True
            if not b_auto:
                imgui.same_line(0.0, 10.0)
                bv = resolve_style_color(st.body_color, theme.text)
                imgui.set_next_item_width(170.0)
                ch_bc, nrgb = imgui.color_edit3("##st_bc_pick", [bv.x, bv.y, bv.z], imgui.ColorEditFlags_.no_inputs)
                if ch_bc:
                    st.body_color = self._vec3_to_hex(nrgb)
                    changed = True
                imgui.same_line()
                imgui.text_colored(theme.text_muted, st.body_color)

            imgui.spacing()
            imgui.text_colored(theme.accent, "底部详细信息样式")
            imgui.separator()

            imgui.align_text_to_frame_padding()
            imgui.text("底栏字号 (0=自动):")
            imgui.same_line(158.0)
            ch, nv = int_stepper("##st_mfsz", st.meta_font_size, step=1, min_val=0, max_val=24, width=120.0)
            if ch:
                st.meta_font_size = nv
                changed = True

            imgui.align_text_to_frame_padding()
            imgui.text("字段分隔符:")
            imgui.same_line(158.0)
            imgui.set_next_item_width(90.0)
            ch_ms, nms = imgui.input_text("##st_msep", self._meta_sep_buf)
            if ch_ms:
                self._meta_sep_buf = nms
                st.meta_separator = nms
                changed = True

            m_auto = not bool(st.meta_color)
            ch_ma, nv_ma = imgui.checkbox("底栏颜色跟随主题##st_mc_auto", m_auto)
            if ch_ma:
                if nv_ma:
                    st.meta_color = ""
                else:
                    c = theme.text_muted
                    st.meta_color = self._vec3_to_hex([c.x, c.y, c.z])
                changed = True
            if not m_auto:
                imgui.same_line(0.0, 10.0)
                mv = resolve_style_color(st.meta_color, theme.text_muted)
                ch_mc, nrgb = imgui.color_edit3("##st_mc_pick", [mv.x, mv.y, mv.z], imgui.ColorEditFlags_.no_inputs)
                if ch_mc:
                    st.meta_color = self._vec3_to_hex(nrgb)
                    changed = True
                imgui.same_line()
                imgui.text_colored(theme.text_muted, st.meta_color)

            imgui.spacing()
            imgui.text_colored(theme.accent, "底栏显示字段与顺序")
            imgui.separator()
            lbl_map = dict(META_FIELD_OPTIONS)
            # Active fields in configured order (with Up/Down reorder buttons)
            for idx, fkey in enumerate(list(st.meta_fields)):
                ch_f, nv_f = imgui.checkbox(f"{lbl_map.get(fkey, fkey)}##mf_on_{fkey}", True)
                if ch_f and not nv_f:
                    st.meta_fields.remove(fkey)
                    changed = True
                imgui.same_line(180.0)
                if idx > 0:
                    if imgui.small_button(f"↑##mf_up_{fkey}"):
                        st.meta_fields[idx - 1], st.meta_fields[idx] = st.meta_fields[idx], st.meta_fields[idx - 1]
                        changed = True
                else:
                    imgui.dummy(ImVec2(22.0, 0.0))
                imgui.same_line(0.0, 4.0)
                if idx < len(st.meta_fields) - 1:
                    if imgui.small_button(f"↓##mf_dn_{fkey}"):
                        st.meta_fields[idx + 1], st.meta_fields[idx] = st.meta_fields[idx], st.meta_fields[idx + 1]
                        changed = True
            # Disabled fields below
            for fkey, flbl in META_FIELD_OPTIONS:
                if fkey not in st.meta_fields:
                    ch_f, nv_f = imgui.checkbox(f"{flbl}##mf_off_{fkey}", False)
                    if ch_f and nv_f:
                        st.meta_fields.append(fkey)
                        changed = True

            imgui.spacing()
            imgui.text_colored(theme.accent, "分组项目视觉区分")
            imgui.separator()
            ch_g, nv_g = imgui.checkbox("底栏 [分组名] 彩色胶囊", st.clip_group_badge)
            if ch_g:
                st.clip_group_badge = nv_g
                changed = True

            imgui.align_text_to_frame_padding()
            imgui.text("悬停提示字数(0不限):")
            imgui.same_line(158.0)
            ch_tp, nv_tp = int_stepper("##st_tip_max", st.tooltip_max_chars, step=200, min_val=0, max_val=20000, width=130.0)
            if ch_tp:
                st.tooltip_max_chars = nv_tp
                changed = True

            imgui.spacing()
            if imgui.button("恢复默认样式##st_reset"):
                self.clipboard.config.style = ClipboardStyleConfig()
                self._meta_sep_buf = self.clipboard.config.style.meta_separator
                changed = True
                self.toast("已恢复剪贴板默认显示样式", "info")

            if changed:
                self.clipboard.save_config()
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right: Live Preview Cards
        imgui.begin_child("##ClipStylePreview", ImVec2(right_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.text_colored(theme.accent, "实时预览（高度随行数自适应）")
            imgui.text_colored(theme.text_muted, "下方直接按当前设置渲染分组片段与历史记录卡片：")
            imgui.separator()

            fonts = current_fonts()
            if fonts is not None:
                now_ts = time.time()
                cfg_sz = int(getattr(self.clipboard.config, "font_size", 0) or 0)
                base_sz = float(cfg_sz) if cfg_sz >= 12 else float(fonts.ui_size)

                sample_code = "\n\n    def greet(name: str) -> str:\n        msg = f'Hello, {name}!'\n        print(msg)\n        return msg"
                code_lines, code_lcnt = extract_body_lines(sample_code, max_lines=8)
                samples = [
                    ClipSearchResult(
                        uid="prev:clip1",
                        source="clip",
                        kind="text",
                        title="常用邮箱",
                        preview="user@example.com",
                        full_text="user@example.com",
                        badge="常用文本",
                        color_key="accent",
                        pinned=True,
                        score=100,
                        payload=None,
                        body_lines=["user@example.com"],
                        source_label="常用文本",
                        clip_title="常用邮箱",
                        kind_label="文本",
                        timestamp=0.0,
                        char_count=16,
                        line_count=1,
                        size_label="16字",
                    ),
                    ClipSearchResult(
                        uid="prev:clip2",
                        source="clip",
                        kind="text",
                        title="Git 快捷提交",
                        preview="git add -A",
                        full_text="git add -A\ngit commit -m 'update'\ngit push",
                        badge="代码片段",
                        color_key="cyan",
                        pinned=True,
                        score=95,
                        payload=None,
                        body_lines=["git add -A", "git commit -m 'update'", "git push"],
                        source_label="代码片段",
                        clip_title="Git 快捷提交",
                        kind_label="文本",
                        timestamp=now_ts - 180,
                        char_count=42,
                        line_count=3,
                        size_label="42字",
                    ),
                    ClipSearchResult(
                        uid="prev:hist1",
                        source="history",
                        kind="text",
                        title="def greet(name: str) -> str:",
                        preview="...",
                        full_text=sample_code,
                        badge="文本",
                        color_key="cyan",
                        pinned=False,
                        score=80,
                        payload=None,
                        body_lines=code_lines,
                        source_label="code.exe",
                        clip_title="",
                        kind_label="文本",
                        timestamp=now_ts - 125,
                        char_count=len(sample_code),
                        line_count=code_lcnt,
                        size_label=f"{len(sample_code)}字",
                    ),
                    ClipSearchResult(
                        uid="prev:hist2",
                        source="history",
                        kind="text",
                        title="这是一条置顶的普通剪贴板历史记录示例",
                        preview="notepad.exe",
                        full_text="这是一条置顶的普通剪贴板历史记录示例",
                        badge="文本",
                        color_key="cyan",
                        pinned=True,
                        score=90,
                        payload=None,
                        body_lines=["这是一条置顶的普通剪贴板历史记录示例"],
                        source_label="notepad.exe",
                        clip_title="",
                        kind_label="文本",
                        timestamp=now_ts - 20,
                        char_count=18,
                        line_count=1,
                        size_label="18字",
                    ),
                ]
                imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(0.0, 4.0))
                try:
                    for i, s_item in enumerate(samples):
                        draw_clip_card(
                            s_item,
                            widget_id=f"##st_prev_{i}",
                            theme=theme,
                            fonts=fonts,
                            style=st,
                            base_font_size=base_sz,
                            selected=(i == 2),
                            interactive=False,
                        )
                finally:
                    imgui.pop_style_var()
        finally:
            imgui.end_child()

    # ---------------- Sub-tab 4: Privacy Exclusions ----------------
    def _render_privacy_pane(self) -> None:
        theme = self._theme
        assert theme is not None
        excl = self.clipboard.config.exclude_processes
        imgui.text_colored(theme.text_muted, "以下进程作为前台窗口时，复制的内容不会被记录到剪贴板历史：")
        imgui.set_next_item_width(240.0)
        _, self._excl_buf = imgui.input_text_with_hint("##ex_proc", "例如 keepassxc.exe", self._excl_buf)
        imgui.same_line()
        with teal_button(theme):
            if imgui.button("+ 添加进程"):
                p = self._excl_buf.strip().lower()
                if p and p not in excl:
                    excl.append(p)
                    self._excl_buf = ""
                    self.clipboard.save_config()
                    self.toast(f"已排除进程 {p}", "ok")
        imgui.separator()
        for idx, proc in enumerate(list(excl)):
            imgui.align_text_to_frame_padding()
            imgui.bullet_text(proc)
            imgui.same_line(260.0)
            with danger_button(theme):
                if imgui.small_button(f"移除##ex_{idx}"):
                    excl.remove(proc)
                    self.clipboard.save_config()

    # ---------------- Modals ----------------
    def _open_clip_modal(self, item: ClipItem | None) -> None:
        self._ed_clip = item
        if item is not None:
            self._c_title = item.title
            self._c_group = item.group
            self._c_content = item.content
            self._c_kw = item.keywords
            self._c_en = item.enabled
            self._c_source = item.source
        else:
            self._c_title = ""
            self._c_group = self._sel_group_id if self._sel_group_id != "all" else (self.clipboard.groups[0].id if self.clipboard.groups else "common")
            self._c_content = ""
            self._c_kw = ""
            self._c_en = True
            self._c_source = "local"
        self.clip_modal.open()

    def _render_clip_modal(self) -> None:
        imgui.text("标题（列表第一行显示）:")
        imgui.set_next_item_width(-1.0)
        _, self._c_title = imgui.input_text("##cm_title", self._c_title)

        imgui.spacing()
        imgui.text("所属分组:")
        gids = [g.id for g in self.clipboard.groups]
        gnames = [g.name for g in self.clipboard.groups]
        gidx = gids.index(self._c_group) if self._c_group in gids else 0
        imgui.set_next_item_width(-1.0)
        ch_g, ng = imgui.combo("##cm_grp", gidx, gnames)
        if ch_g and 0 <= ng < len(gids):
            self._c_group = gids[ng]

        imgui.spacing()
        imgui.text("片段内容（支持多行与动态变量）:")
        _, self._c_content = imgui.input_text_multiline("##cm_body", self._c_content, ImVec2(-1.0, 150.0))
        imgui.text_disabled("快捷变量:")
        for tok in ("{date}", "{time:%H:%M}", "{datetime}", "{weekday}", "{clipboard}"):
            imgui.same_line()
            if imgui.small_button(f"{tok}##cm_var"):
                self._c_content += tok

        imgui.spacing()
        imgui.text("搜索关键词（可选）:")
        imgui.set_next_item_width(-1.0)
        _, self._c_kw = imgui.input_text("##cm_kw", self._c_kw)

        imgui.spacing()
        _, self._c_en = imgui.checkbox("启用", self._c_en)
        imgui.spacing()
        self._c_source = render_source_selector("clip_item", self._c_source)

    def _confirm_clip_modal(self) -> None:
        if not self._c_title.strip() or not self._c_content:
            self.toast("标题和内容不能为空", "warn")
            return
        if self._ed_clip is not None:
            self._ed_clip.title = self._c_title.strip()
            self._ed_clip.group = self._c_group
            self._ed_clip.content = self._c_content
            self._ed_clip.keywords = self._c_kw.strip()
            self._ed_clip.enabled = self._c_en
            self._ed_clip.source = self._c_source
        else:
            self.clipboard.clips.append(
                ClipItem(
                    title=self._c_title.strip(),
                    content=self._c_content,
                    group=self._c_group,
                    keywords=self._c_kw.strip(),
                    enabled=self._c_en,
                    source=self._c_source,
                )
            )
        self.clipboard.save_clips()
        where = "仓库 configs" if self._c_source == "repo" else "本地 configs.local"
        self.toast(f"已保存常用片段到 {where}", "ok")

    def _open_grp_modal(self, grp: ClipGroup | None) -> None:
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
        theme = self._theme
        imgui.text("分组 ID（英文标识）:")
        imgui.set_next_item_width(-1.0)
        _, self._g_id = imgui.input_text("##cg_id", self._g_id)
        imgui.spacing()
        imgui.text("分组名称:")
        imgui.set_next_item_width(-1.0)
        _, self._g_name = imgui.input_text("##cg_name", self._g_name)
        imgui.spacing()
        imgui.text("图标与配色:")
        if theme is not None:
            ch_i, ni = icon_picker_combo("##cg_ic", self._g_icon, theme, color_key=self._g_color, width=185.0)
            if ch_i:
                self._g_icon = ni
            imgui.same_line(0.0, 10.0)
            ch_c, nc = color_picker_combo("##cg_co", self._g_color, theme, width=135.0)
            if ch_c:
                self._g_color = nc

    def _confirm_grp_modal(self) -> None:
        gid = self._g_id.strip()
        gname = self._g_name.strip()
        if not gid or not gname:
            self.toast("分组 ID 和名称不能为空", "warn")
            return
        if self._ed_grp is not None:
            old_id = self._ed_grp.id
            self._ed_grp.id = gid
            self._ed_grp.name = gname
            self._ed_grp.icon = self._g_icon
            self._ed_grp.color = self._g_color
            if old_id != gid:
                for c in self.clipboard.clips:
                    if c.group == old_id:
                        c.group = gid
        else:
            self.clipboard.groups.append(ClipGroup(gid, gname, self._g_icon, self._g_color))
        self.clipboard.save_clips()
        self.toast(f"已保存分组 {gname}", "ok")
