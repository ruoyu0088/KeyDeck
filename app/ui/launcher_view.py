"""Polished floating Launcher overlay view rendered in KeyDeck's Launcher window mode."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import FontManager, ThemePalette, accent_button, copy_text, trim_label, u32, with_alpha

from ..core.keymap import WindowInfo
from ..launcher.provider import LauncherEngine, LauncherResult
from .launcher_icons import draw_launcher_icon, resolve_icon_color


class LauncherOverlayView:
    """Minimal borderless floating search bar + categorized results list."""

    def __init__(
        self,
        *,
        launcher: LauncherEngine,
        on_open_full_ui: Callable[[], None],
        on_dismiss: Callable[[bool], None],  # arg: restore_prev_focus
        toast: Callable[[str, str], None],
    ) -> None:
        self.launcher = launcher
        self.on_open_full_ui = on_open_full_ui
        self.on_dismiss = on_dismiss
        self.toast = toast

        self.query: str = ""
        self.category: str = "all"
        self.selected_idx: int = 0
        self._focus_frames: int = 4
        self._scroll_to_selected: bool = False
        self.target_win: WindowInfo | None = None

    def reset_for_open(self, target_win: WindowInfo | None) -> None:
        self.target_win = target_win
        self.query = ""
        self.category = "all"
        self.selected_idx = 0
        self._focus_frames = 5
        self._scroll_to_selected = False

    def _category_tabs(self) -> list[tuple[str, str]]:
        tabs: list[tuple[str, str]] = [
            ("all", "全部"),
            ("commander", f"命令({self.launcher.config.commander_prefix})"),
        ]
        for g in self.launcher.groups:
            tabs.append((g.id, g.name))
        tabs.append(("win_settings", "系统设置"))
        tabs.append(("app", "程序"))
        return tabs

    def render(self, theme: ThemePalette, fonts: FontManager) -> None:
        cats = self._category_tabs()
        cat_ids = [c[0] for c in cats]
        if self.category not in cat_ids:
            self.category = "all"

        items = self.launcher.search(
            self.query,
            category=self.category,
            target_win=self.target_win,
        )
        if items:
            self.selected_idx = max(0, min(self.selected_idx, len(items) - 1))
        else:
            self.selected_idx = 0

        # Keyboard shortcuts inside Launcher
        if imgui.is_key_pressed(imgui.Key.down_arrow, True) and items:
            self.selected_idx = (self.selected_idx + 1) % len(items)
            self._scroll_to_selected = True
        elif imgui.is_key_pressed(imgui.Key.up_arrow, True) and items:
            self.selected_idx = (self.selected_idx - 1) % len(items)
            self._scroll_to_selected = True
        elif imgui.is_key_pressed(imgui.Key.tab, False):
            shift = imgui.get_io().key_shift
            cur = cat_ids.index(self.category)
            self.category = cat_ids[(cur - 1 if shift else cur + 1) % len(cat_ids)]
            self.selected_idx = 0
            self._focus_frames = 3
        elif imgui.is_key_pressed(imgui.Key.t, False) and imgui.get_io().key_ctrl and items:
            self._toggle_topmost(items[self.selected_idx])
        elif imgui.is_key_pressed(imgui.Key.c, False) and imgui.get_io().key_ctrl and items:
            if not self.query:  # don't hijack Ctrl+C when copying query text
                sel = items[self.selected_idx]
                txt = str(sel.payload) if sel.kind == "calc" else sel.subtitle
                copy_text(txt)
                self.toast(f"已复制: {txt[:48]}", "info")
        elif imgui.is_key_pressed(imgui.Key.escape, False):
            if self.query:
                self.query = ""
                self.selected_idx = 0
                self._focus_frames = 3
            else:
                self.on_dismiss(True)
                return
        elif imgui.is_key_pressed(imgui.Key.enter, False) and items:
            self._execute_item(items[self.selected_idx])
            return

        # Dynamic font scale (0 = follow KeyDeck global UI font size, else custom px)
        cfg_sz = int(getattr(self.launcher.config, "font_size", 0) or 0)
        base_sz = float(cfg_sz) if cfg_sz >= 12 else float(fonts.ui_size)
        input_sz = max(14.0, base_sz + 2.5)
        title_sz = max(12.0, base_sz)
        sub_sz = max(10.5, base_sz - 3.0)
        pill_sz = max(10.5, base_sz - 3.5)

        # ---- 1. Search Input Row ----
        btn_w = max(84.0, base_sz * 5.2)
        target_badge = ""
        if self.target_win and self.target_win.process:
            target_badge = Path(self.target_win.process).stem
        badge_w = (imgui.calc_text_size(target_badge).x + 20.0) if target_badge else 0.0
        in_w = max(180.0, imgui.get_content_region_avail().x - btn_w - badge_w - (16.0 if badge_w else 8.0))

        # Safety net: if user starts typing while search box isn't focused, reclaim focus immediately
        io = imgui.get_io()
        if not imgui.is_any_item_active() and (
            io.input_queue_characters.size() > 0 or imgui.is_key_pressed(imgui.Key.backspace, False)
        ):
            self._focus_frames = max(self._focus_frames, 2)

        with fonts.use_ui(input_sz):
            if self._focus_frames > 0:
                imgui.set_keyboard_focus_here()
            imgui.set_next_item_width(in_w)
            imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(12.0, 9.0))
            ch, nv = imgui.input_text_with_hint(
                "##kd_launcher_q",
                f"搜索程序、启动项、设置、算式，或输入 {self.launcher.config.commander_prefix} 搜窗口命令...",
                self.query,
            )
            if self._focus_frames > 0 and imgui.is_item_active():
                self._focus_frames -= 1
            if ch:
                self.query = nv
                self.selected_idx = 0
            in_h = imgui.get_item_rect_size().y
            imgui.pop_style_var()

        if target_badge:
            imgui.same_line(0.0, 8.0)
            p = imgui.get_cursor_screen_pos()
            dl = imgui.get_window_draw_list()
            bh = in_h
            dl.add_rect_filled(p, ImVec2(p.x + badge_w, p.y + bh), u32(with_alpha(theme.teal, 0.16)), 6.0)
            dl.add_rect(p, ImVec2(p.x + badge_w, p.y + bh), u32(with_alpha(theme.teal, 0.4)), 6.0, 1.0)
            tsz = imgui.calc_text_size(target_badge)
            dl.add_text(
                ImVec2(p.x + (badge_w - tsz.x) * 0.5, p.y + (bh - tsz.y) * 0.5),
                u32(theme.teal),
                target_badge,
            )
            imgui.dummy(ImVec2(badge_w, bh))

        imgui.same_line(0.0, 8.0)
        with accent_button(theme):
            if imgui.button("完整界面", ImVec2(btn_w, in_h)):
                self.on_open_full_ui()
                return

        imgui.spacing()

        # ---- 2. Category Filter Pills ----
        self._render_category_pills(theme, fonts, cats, pill_sz)
        imgui.separator()

        # ---- 3. Results List ----
        footer_h = max(22.0, sub_sz + 10.0)
        list_h = max(80.0, imgui.get_content_region_avail().y - footer_h - 6.0)
        imgui.begin_child("##kd_launcher_list", ImVec2(0.0, list_h), imgui.ChildFlags_.none)
        try:
            if not items:
                imgui.spacing()
                with fonts.use_ui(title_sz):
                    imgui.text_colored(theme.text_muted, "  没有匹配的项目。尝试换个关键词，或按 Tab 切换分类。")
            else:
                dl = imgui.get_window_draw_list()
                row_h = max(46.0, base_sz * 2.95)
                for idx, item in enumerate(items):
                    sel = idx == self.selected_idx
                    p0 = imgui.get_cursor_screen_pos()
                    row_w = imgui.get_content_region_avail().x
                    p1 = ImVec2(p0.x + row_w, p0.y + row_h)

                    if sel:
                        bg = with_alpha(theme.accent, 0.20 if theme.is_dark else 0.13)
                        dl.add_rect_filled(p0, p1, u32(bg), 7.0)
                        dl.add_rect_filled(
                            ImVec2(p0.x, p0.y + 6.0),
                            ImVec2(p0.x + 3.0, p1.y - 6.0),
                            u32(theme.accent),
                            2.0,
                        )
                        if self._scroll_to_selected:
                            imgui.set_scroll_here_y(0.5)
                            self._scroll_to_selected = False

                    if imgui.invisible_button(f"##l_item_{idx}", ImVec2(row_w, row_h)):
                        self.selected_idx = idx
                        self._execute_item(item)
                        break

                    if imgui.begin_popup_context_item(f"##l_ctx_{idx}"):
                        self.selected_idx = idx
                        if item.kind not in ("calc", "commander_reload"):
                            pinned = self.launcher.is_topmost_for(self.query, item.id)
                            pin_lbl = "取消当前搜索置顶" if pinned else "设为当前搜索置顶 (Topmost)"
                            if imgui.menu_item_simple(pin_lbl, "Ctrl+T"):
                                self._toggle_topmost(item)
                        if imgui.menu_item_simple("复制命令 / 路径"):
                            txt = str(item.payload) if item.kind == "calc" else item.subtitle
                            copy_text(txt)
                            self.toast(f"已复制: {txt[:48]}", "info")
                        imgui.end_popup()

                    if imgui.is_item_hovered() and not sel:
                        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.05)), 7.0)

                    # Unified vector icon badge
                    icon_sz = min(34.0, max(24.0, base_sz * 1.75))
                    ix = p0.x + 12.0
                    iy = p0.y + (row_h - icon_sz) * 0.5
                    draw_launcher_icon(dl, ix, iy, icon_sz, item.icon_key, item.color_key, theme)

                    # Right-side group pill (+ optional Topmost star badge)
                    col_vec = resolve_icon_color(theme, item.color_key)
                    with fonts.use_ui(pill_sz):
                        glbl = item.group_label
                        gsz = imgui.calc_text_size(glbl)
                        gw = gsz.x + 12.0
                        gh = gsz.y + 5.0
                        gx1 = p1.x - (28.0 if sel else 10.0)
                        gx0 = gx1 - gw
                        gy0 = p0.y + (row_h - gh) * 0.5
                        dl.add_rect_filled(ImVec2(gx0, gy0), ImVec2(gx1, gy0 + gh), u32(with_alpha(col_vec, 0.16)), 4.0)
                        dl.add_text(ImVec2(gx0 + 6.0, gy0 + 2.5), u32(col_vec), glbl)
                        if sel:
                            dl.add_text(ImVec2(p1.x - 20.0, p0.y + (row_h - gsz.y) * 0.5), u32(theme.accent), "↵")

                        right_edge = gx0
                        if item.is_topmost:
                            plbl = "★ 置顶"
                            psz = imgui.calc_text_size(plbl)
                            pw = psz.x + 10.0
                            px1 = right_edge - 6.0
                            px0 = px1 - pw
                            dl.add_rect_filled(
                                ImVec2(px0, gy0), ImVec2(px1, gy0 + gh), u32(with_alpha(theme.amber, 0.20)), 4.0
                            )
                            dl.add_text(ImVec2(px0 + 5.0, gy0 + 2.5), u32(theme.amber), plbl)
                            right_edge = px0

                    # Title + Subtitle
                    tx = ix + icon_sz + 12.0
                    max_text_w = max(80.0, right_edge - tx - 10.0)
                    with fonts.use_ui(title_sz):
                        t_disp = trim_label(item.title, max_text_w)
                        dl.add_text(ImVec2(tx, p0.y + row_h * 0.13), u32(theme.text), t_disp)
                    with fonts.use_ui(sub_sz):
                        s_disp = trim_label(item.subtitle, max_text_w)
                        dl.add_text(ImVec2(tx, p0.y + row_h * 0.55), u32(theme.text_muted), s_disp)
        finally:
            imgui.end_child()

        # ---- 4. Footer ----
        with fonts.use_ui(sub_sz):
            imgui.text_colored(theme.text_muted, "↑↓ 选择 · Enter 执行 · Ctrl+T / 右键置顶 · Tab 切分类 · Esc 关闭")
            cnt_txt = f"共 {len(items)} 项"
            cw = imgui.calc_text_size(cnt_txt).x
            rx = imgui.get_window_width() - imgui.get_style().window_padding.x - cw
            imgui.same_line()
            if rx > imgui.get_cursor_pos_x() + 10.0:
                imgui.set_cursor_pos_x(rx)
            imgui.text_colored(theme.text_muted, cnt_txt)

    def _render_category_pills(
        self,
        theme: ThemePalette,
        fonts: FontManager,
        cats: list[tuple[str, str]],
        pill_sz: float = 12.0,
    ) -> None:
        with fonts.use_ui(pill_sz):
            imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(8.0, 3.5))
            imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(5.0, 4.0))
            for idx, (cid, label) in enumerate(cats):
                if idx > 0:
                    imgui.same_line()
                active = self.category == cid
                if active:
                    with accent_button(theme):
                        if imgui.button(f"{label}##cat_{cid}"):
                            self.category = cid
                            self.selected_idx = 0
                            self._focus_frames = 3
                else:
                    if imgui.button(f"{label}##cat_{cid}"):
                        self.category = cid
                        self.selected_idx = 0
                        self._focus_frames = 3
            imgui.pop_style_var(2)

    def _toggle_topmost(self, item: LauncherResult) -> None:
        if item.kind in ("calc", "commander_reload"):
            return
        q_disp = self.query.strip() or "(空查询)"
        if self.launcher.is_topmost_for(self.query, item.id):
            self.launcher.clear_topmost(self.query)
            self.toast(f"已取消「{q_disp}」的置顶项", "info")
        else:
            self.launcher.set_topmost(self.query, item.id)
            self.selected_idx = 0
            self.toast(f"已将「{item.title}」设为「{q_disp}」置顶", "ok")

    def _execute_item(self, item: LauncherResult) -> None:
        if item.kind == "commander_reload":
            msg = self.launcher.reload_all()
            self.toast(msg, "ok")
            return

        target_hwnd = self.target_win.hwnd if self.target_win else 0
        # Dismiss Launcher first so target window regains focus cleanly
        self.on_dismiss(item.kind == "commander")
        self.launcher.execute(
            item,
            target_hwnd=target_hwnd,
            on_copy=copy_text,
            on_done=lambda ok, msg: self.toast(msg, "ok" if ok else "err"),
        )
