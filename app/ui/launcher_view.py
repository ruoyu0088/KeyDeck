"""Polished floating Launcher overlay view rendered in KeyDeck's Launcher window mode."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import FontManager, ThemePalette, accent_button, copy_text, draw_gear_icon, trim_label, u32, with_alpha

from ..core.app_log import log_event
from ..core.keymap import WindowInfo
from ..launcher.provider import LauncherAction, LauncherEngine, LauncherResult
from .app_icon_cache import AppIconCache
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
        self._input_ver: int = 0
        self._want_focus: bool = False
        self._focus_after_frames: int = 0
        self._scroll_to_selected: bool = False
        self.target_win: WindowInfo | None = None
        self.icon_cache = AppIconCache()

        # Drill-down state: "list" | "actions" (Ctrl+Enter) | "args" (/ direct or from action)
        self._drill_mode: str = "list"
        self._drill_item: LauncherResult | None = None
        self._drill_actions: list[LauncherAction] = []
        self._drill_action_idx: int = 0
        self._drill_filter: str = ""
        self._drill_args: str = ""
        self._drill_args_hint: str = ""
        self._drill_args_action: LauncherAction | None = None
        self._drill_return_mode: str = "list"
        self._swallow_leading_slash: bool = False

    def destroy(self) -> None:
        self.icon_cache.destroy()

    def reset_for_open(self, target_win: WindowInfo | None) -> None:
        self.target_win = target_win
        self.query = ""
        self.category = "all"
        self.selected_idx = 0
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 1  # fire once after OS WM_SETFOCUS settles
        self._scroll_to_selected = False
        self._drill_mode = "list"
        self._drill_item = None
        self._drill_actions = []
        self._drill_action_idx = 0
        self._drill_filter = ""
        self._drill_args = ""
        self._drill_args_hint = ""
        self._drill_args_action = None
        self._drill_return_mode = "list"
        self._swallow_leading_slash = False
        self.launcher.refresh_windows(exclude_pid=os.getpid())
        log_event(
            "LAUNCH",
            "OPEN",
            target_proc=target_win.process if target_win else "",
            target_hwnd=target_win.hwnd if target_win else 0,
            open_wins=len(self.launcher.open_windows),
        )

    def _category_tabs(self) -> list[tuple[str, str]]:
        cfg = self.launcher.config
        return [
            ("all", "全部"),
            ("windows", f"窗口 {cfg.windows_prefix}"),
            ("commander", f"命令 {cfg.commander_prefix}"),
            ("win_settings", f"系统设置 {cfg.win_settings_prefix}"),
            ("app", f"程序 {cfg.apps_prefix}"),
            ("favorites", f"收藏 {cfg.favorites_prefix}"),
        ]

    def _should_allow_slash_drill(self, item: LauncherResult) -> bool:
        """Avoid hijacking '/' when typing arithmetic expressions or URLs/paths."""
        if item.kind == "calc":
            return False
        q = self.query.strip()
        if not q:
            return True
        if q[0].isdigit() or q[0] in ("(", "-", "+"):
            return False
        if "://" in q or ":/" in q or ":\\" in q:
            return False
        return True

    def _enter_actions_menu(self, item: LauncherResult, *, from_slash: bool = False) -> None:
        actions = self.launcher.get_item_actions(item, query=self.query)
        if not actions:
            self.toast("该项目没有更多扩展动作", "info")
            return
        self._drill_mode = "actions"
        self._drill_item = item
        self._drill_actions = actions
        self._drill_action_idx = 0
        self._drill_filter = ""
        self._drill_args_action = None
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 0
        self._swallow_leading_slash = from_slash
        log_event("LAUNCH", "ENTER_ACTIONS", id=item.id, count=len(actions))

    def _enter_args_mode(
        self,
        item: LauncherResult,
        *,
        hint: str,
        action: LauncherAction | None = None,
        return_mode: str = "list",
        from_slash: bool = False,
    ) -> None:
        self._drill_mode = "args"
        self._drill_item = item
        self._drill_args = ""
        self._drill_args_hint = hint or f"输入 {item.title} 的参数，回车运行…"
        self._drill_args_action = action
        self._drill_return_mode = return_mode
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 0
        self._swallow_leading_slash = from_slash
        log_event("LAUNCH", "ENTER_ARGS", id=item.id, action=action.id if action else "direct")

    def _enter_slash_drill(self, item: LauncherResult) -> None:
        can_args, hint = self.launcher.supports_direct_args(item)
        if can_args:
            self._enter_args_mode(item, hint=hint, action=None, return_mode="list", from_slash=True)
        else:
            self._enter_actions_menu(item, from_slash=True)

    def _leave_drill(self) -> None:
        if self._drill_mode == "args" and self._drill_return_mode == "actions" and self._drill_item is not None:
            self._drill_mode = "actions"
            self._drill_args = ""
            self._drill_args_action = None
            self._input_ver += 1
            self._want_focus = True
            self._focus_after_frames = 0
            return
        self._drill_mode = "list"
        self._drill_item = None
        self._drill_actions = []
        self._drill_action_idx = 0
        self._drill_filter = ""
        self._drill_args = ""
        self._drill_args_action = None
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 0

    def render(self, theme: ThemePalette, fonts: FontManager) -> None:
        self.icon_cache.poll_uploads()
        if self._drill_mode in ("actions", "args") and self._drill_item is not None:
            self._render_drill_view(theme, fonts)
            return

        cats = self._category_tabs()
        cat_ids = [c[0] for c in cats]
        if self.category not in cat_ids:
            self.category = "all"

        pref_cat, _ = self.launcher.parse_query_prefix(self.query)
        active_cat = pref_cat if pref_cat is not None else self.category

        items = self.launcher.search(
            self.query,
            category=self.category,
            target_win=self.target_win,
        )
        if items:
            self.selected_idx = max(0, min(self.selected_idx, len(items) - 1))
        else:
            self.selected_idx = 0

        # Trace Enter key state in Launcher for diagnosing double-Enter issues
        _top_ent_p = imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
        _top_ent_r = imgui.is_key_released(imgui.Key.enter) or imgui.is_key_released(imgui.Key.keypad_enter)
        if _top_ent_p or _top_ent_r:
            log_event(
                "LAUNCH",
                "KEY_ENTER",
                p=_top_ent_p,
                r=_top_ent_r,
                active=imgui.is_any_item_active(),
                q=self.query,
                n=len(items),
            )

        # Keyboard shortcuts inside Launcher
        io_top = imgui.get_io()
        if imgui.is_key_pressed(imgui.Key.f1, False):
            self.on_open_full_ui()
            return
        if imgui.is_key_pressed(imgui.Key.down_arrow, True) and items:
            self.selected_idx = (self.selected_idx + 1) % len(items)
            self._scroll_to_selected = True
        elif imgui.is_key_pressed(imgui.Key.up_arrow, True) and items:
            self.selected_idx = (self.selected_idx - 1) % len(items)
            self._scroll_to_selected = True
        elif imgui.is_key_pressed(imgui.Key.tab, False):
            shift = io_top.key_shift
            cur = cat_ids.index(self.category)
            self.category = cat_ids[(cur - 1 if shift else cur + 1) % len(cat_ids)]
            self.selected_idx = 0
            self._want_focus = True
        elif imgui.is_key_pressed(imgui.Key.t, False) and io_top.key_ctrl and items:
            self._toggle_topmost(items[self.selected_idx])
        elif imgui.is_key_pressed(imgui.Key.c, False) and io_top.key_ctrl and items:
            if not self.query:  # don't hijack Ctrl+C when copying query text
                sel = items[self.selected_idx]
                txt = str(sel.payload) if sel.kind == "calc" else sel.subtitle
                copy_text(txt)
                self.toast(f"已复制: {txt[:48]}", "info")
        elif (
            items
            and not io_top.key_ctrl
            and not io_top.key_alt
            and not io_top.key_shift
            and (imgui.is_key_pressed(imgui.Key.slash, False) or imgui.is_key_pressed(imgui.Key.keypad_divide, False))
            and self._should_allow_slash_drill(items[self.selected_idx])
        ):
            self._enter_slash_drill(items[self.selected_idx])
            return
        elif imgui.is_key_pressed(imgui.Key.escape, False):
            if self.query:
                self.query = ""
                self.selected_idx = 0
                self._input_ver += 1  # discard ImGui InputText revert-on-Esc buffer
                self._want_focus = True
                self._focus_after_frames = 0
            else:
                self.on_dismiss(True)
                return
        elif (
            io_top.key_ctrl
            and (imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False))
            and items
        ):
            self._enter_actions_menu(items[self.selected_idx])
            return
        elif (
            imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
        ) and items:
            log_event(
                "LAUNCH",
                "ENTER_TOP",
                q=self.query,
                sel=self.selected_idx,
                n=len(items),
                item=items[self.selected_idx].id,
            )
            self._execute_item(items[self.selected_idx])
            return

        # Use native base_sz for input_sz (avoid non-native base_sz+2 dynamic ImFontBaked glyph size mismatch)
        cfg_sz = int(getattr(self.launcher.config, "font_size", 0) or 0)
        base_sz = int(cfg_sz) if cfg_sz >= 12 else int(round(fonts.ui_size))
        input_sz = float(max(12, base_sz))
        title_sz = float(max(12, base_sz))
        sub_sz = float(max(11, base_sz - 3))
        pill_sz = float(max(11, base_sz - 3))

        # ---- 1. Search Input Row (clean full-width input + gear settings icon button) ----
        btn_w = 38.0
        in_w = max(200.0, imgui.get_content_region_avail().x - btn_w - 8.0)

        # One-shot focus: never call set_keyboard_focus_here() repeatedly (which resets cursor blink)
        popup_open = imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        io = imgui.get_io()
        if not popup_open and not imgui.is_any_item_active() and (
            io.input_queue_characters.size() > 0 or imgui.is_key_pressed(imgui.Key.backspace, False)
        ):
            self._want_focus = True
            self._focus_after_frames = 0

        do_focus = False
        if self._want_focus and not popup_open:
            if self._focus_after_frames > 0:
                self._focus_after_frames -= 1
            else:
                do_focus = True
                self._want_focus = False

        cfg = self.launcher.config
        font_ctx = fonts.use_ui_variant("launcher_input") if cfg_sz < 12 else fonts.use_ui(input_sz)
        with font_ctx:
            if do_focus:
                imgui.set_keyboard_focus_here()
            imgui.set_next_item_width(in_w)
            imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(12.0, 9.0))
            ch, nv = imgui.input_text_with_hint(
                f"##kd_launcher_q_{self._input_ver}",
                f"搜索窗口、程序、收藏、设置、算式…  (前导: {cfg.windows_prefix} / {cfg.commander_prefix} / {cfg.win_settings_prefix} / {cfg.apps_prefix} / {cfg.favorites_prefix} + 空格)",
                self.query,
            )
            if ch:
                self.query = nv
                self.selected_idx = 0
                items = self.launcher.search(
                    self.query,
                    category=self.category,
                    target_win=self.target_win,
                )
                log_event("LAUNCH", "QUERY_CHG", q=self.query, n=len(items))
            in_h = imgui.get_item_rect_size().y
            ent_p = imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
            ent_d = imgui.is_key_down(imgui.Key.enter) or imgui.is_key_down(imgui.Key.keypad_enter)
            ent_r = imgui.is_key_released(imgui.Key.enter) or imgui.is_key_released(imgui.Key.keypad_enter)
            is_deact = imgui.is_item_deactivated()
            deactivated_by_enter = (
                is_deact
                and not popup_open
                and not imgui.is_mouse_clicked(0)
                and not imgui.is_mouse_clicked(1)
                and (ent_p or ent_d or ent_r)
            )
            imgui.pop_style_var()
            if is_deact:
                log_event(
                    "LAUNCH",
                    "INPUT_DEACT",
                    deact_ent=deactivated_by_enter,
                    ent_p=ent_p,
                    ent_d=ent_d,
                    ent_r=ent_r,
                    m0=imgui.is_mouse_clicked(0),
                    q=self.query,
                    n=len(items),
                )
            if deactivated_by_enter and items:
                log_event(
                    "LAUNCH",
                    "ENTER_DEACT",
                    q=self.query,
                    sel=self.selected_idx,
                    item=items[self.selected_idx].id,
                )
                self._execute_item(items[self.selected_idx])
                return

        imgui.same_line(0.0, 8.0)
        set_pos = imgui.get_cursor_screen_pos()
        if imgui.button("##kd_full_ui", ImVec2(btn_w, in_h)):
            self.on_open_full_ui()
            return
        set_hov = imgui.is_item_hovered()
        set_col = u32(theme.text if set_hov else theme.text_muted)
        draw_gear_icon(
            imgui.get_window_draw_list(),
            set_pos.x + btn_w * 0.5,
            set_pos.y + in_h * 0.5,
            min(btn_w, in_h) * 0.56,
            set_col,
        )
        if set_hov:
            imgui.set_tooltip("打开 KeyDeck 启动器设置与完整界面 (F1)")

        imgui.spacing()

        # ---- 2. Category Filter Pills (5 big categories + subtle target window pill on right) ----
        target_badge = Path(self.target_win.process).stem if (self.target_win and self.target_win.process) else ""
        self._render_category_pills(theme, fonts, cats, pill_sz, active_cat, target_badge)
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
                        if item.kind in ("app", "favorite"):
                            raw_p = item.payload.path if item.kind == "app" else item.payload.command.split(";")[0].strip().strip('"')
                            p_obj = Path(raw_p)
                            folder_target = str(p_obj if p_obj.is_dir() else p_obj.parent) if p_obj.exists() else ""
                            if folder_target and imgui.menu_item_simple("打开所在目录"):
                                self.on_dismiss(False)
                                self.launcher.open_folder_with_opener(
                                    folder_target,
                                    on_done=lambda ok, msg: self.toast(msg, "ok" if ok else "err"),
                                )
                        imgui.end_popup()

                    if imgui.is_item_hovered() and not sel:
                        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.05)), 7.0)

                    # Real program icon for scanned apps; unified vector badge for other categories
                    icon_sz = min(34.0, max(24.0, base_sz * 1.75))
                    ix = p0.x + 12.0
                    iy = p0.y + (row_h - icon_sz) * 0.5
                    tex_id = 0
                    if item.kind == "app":
                        tex_id = self.icon_cache.get_texture_id(item.payload.path)
                    elif item.kind == "window" and item.payload.exe_path:
                        tex_id = self.icon_cache.get_texture_id(item.payload.exe_path)
                    if tex_id > 0:
                        dl.add_image(
                            imgui.ImTextureRef(tex_id),
                            ImVec2(ix, iy),
                            ImVec2(ix + icon_sz, iy + icon_sz),
                        )
                    else:
                        draw_launcher_icon(dl, ix, iy, icon_sz, item.icon_key, item.color_key, theme)

                    # Right-side group pill (+ optional Topmost star badge)
                    col_vec = resolve_icon_color(theme, item.color_key)
                    with fonts.use_ui(pill_sz):
                        glbl = item.group_label
                        gsz = imgui.calc_text_size(glbl)
                        gw = gsz.x + 12.0
                        gh = gsz.y + 5.0
                        gx1 = p1.x - 10.0
                        gx0 = gx1 - gw
                        gy0 = p0.y + (row_h - gh) * 0.5
                        dl.add_rect_filled(ImVec2(gx0, gy0), ImVec2(gx1, gy0 + gh), u32(with_alpha(col_vec, 0.16)), 4.0)
                        dl.add_text(ImVec2(gx0 + 6.0, gy0 + 2.5), u32(col_vec), glbl)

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
            imgui.text_colored(theme.text_muted, "↑↓ 选择 · Enter 运行 · / 输参数 · Ctrl+Enter 更多动作 · Tab 切分类 · Esc 关闭")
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
        active_cat: str = "all",
        target_badge: str = "",
    ) -> None:
        with fonts.use_ui(pill_sz):
            imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(9.0, 3.5))
            imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(6.0, 4.0))
            for idx, (cid, label) in enumerate(cats):
                if idx > 0:
                    imgui.same_line()
                active = active_cat == cid
                if active:
                    with accent_button(theme):
                        if imgui.button(f"{label}##cat_{cid}"):
                            self.category = cid
                            self.selected_idx = 0
                            self._want_focus = True
                else:
                    if imgui.button(f"{label}##cat_{cid}"):
                        self.category = cid
                        self.selected_idx = 0
                        self._want_focus = True
            if target_badge:
                badge_txt = f"窗口: {target_badge}"
                bsz = imgui.calc_text_size(badge_txt)
                bw = bsz.x + 14.0
                bh = bsz.y + 7.0
                rx = imgui.get_window_width() - imgui.get_style().window_padding.x - bw
                imgui.same_line()
                if rx > imgui.get_cursor_pos_x() + 10.0:
                    imgui.set_cursor_pos_x(rx)
                    p = imgui.get_cursor_screen_pos()
                    dl = imgui.get_window_draw_list()
                    dl.add_rect_filled(p, ImVec2(p.x + bw, p.y + bh), u32(with_alpha(theme.teal, 0.14)), 5.0)
                    dl.add_rect(p, ImVec2(p.x + bw, p.y + bh), u32(with_alpha(theme.teal, 0.35)), 5.0, 1.0)
                    dl.add_text(ImVec2(p.x + 7.0, p.y + 3.5), u32(theme.teal), badge_txt)
                    imgui.dummy(ImVec2(bw, bh))
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(f"当前捕获的前台窗口进程：{target_badge}\n输入 {self.launcher.config.commander_prefix}+空格 可搜索其专属窗口命令")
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
        log_event(
            "LAUNCH",
            "EXEC",
            id=item.id,
            kind=item.kind,
            title=item.title,
            target_hwnd=self.target_win.hwnd if self.target_win else 0,
        )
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
            on_done=lambda ok, res_msg: (
                log_event("LAUNCH", "EXEC_DONE", level="ok" if ok else "err", id=item.id, ok=ok, detail=res_msg),
                self.toast(res_msg, "ok" if ok else "err"),
            ),
        )

    def _execute_drill_action(self, item: LauncherResult, action: LauncherAction, *, args_text: str = "") -> None:
        if action.ask_args and not args_text and self._drill_mode == "actions":
            self._enter_args_mode(
                item,
                hint=action.args_hint or f"输入「{action.title}」的参数，回车执行…",
                action=action,
                return_mode="actions",
            )
            return
        log_event("LAUNCH", "EXEC_ACTION", id=item.id, action=action.id, args=args_text)
        keep_open = action.kind == "toggle_topmost"
        if not keep_open:
            self.on_dismiss(False)
        self.launcher.execute_item_action(
            item,
            action,
            args_text=args_text,
            query=self.query,
            on_copy=copy_text,
            on_done=lambda ok, res_msg: (
                log_event("LAUNCH", "ACTION_DONE", level="ok" if ok else "err", action=action.id, ok=ok, detail=res_msg),
                self.toast(res_msg, "ok" if ok else "err"),
            ),
        )
        if keep_open:
            self._drill_actions = self.launcher.get_item_actions(item, query=self.query)

    def _render_drill_view(self, theme: ThemePalette, fonts: FontManager) -> None:
        """Render Level-2 Action Menu (Ctrl+Enter) or Level-3 Direct Argument Input (/)."""
        item = self._drill_item
        assert item is not None

        cfg_sz = int(getattr(self.launcher.config, "font_size", 0) or 0)
        base_sz = int(cfg_sz) if cfg_sz >= 12 else int(round(fonts.ui_size))
        input_sz = float(max(12, base_sz))
        title_sz = float(max(12, base_sz))
        sub_sz = float(max(11, base_sz - 3))
        pill_sz = float(max(11, base_sz - 3))

        is_args = self._drill_mode == "args"
        filtered_actions = (
            []
            if is_args
            else self.launcher.filter_item_actions(self._drill_actions, self._drill_filter)
        )
        if filtered_actions:
            self._drill_action_idx = max(0, min(self._drill_action_idx, len(filtered_actions) - 1))
        else:
            self._drill_action_idx = 0

        # Keyboard handling in drill mode
        io = imgui.get_io()
        if imgui.is_key_pressed(imgui.Key.f1, False):
            self.on_open_full_ui()
            return
        if imgui.is_key_pressed(imgui.Key.escape, False):
            self._leave_drill()
            return
        cur_buf = self._drill_args if is_args else self._drill_filter
        if not cur_buf and imgui.is_key_pressed(imgui.Key.backspace, False):
            self._leave_drill()
            return

        if not is_args:
            if imgui.is_key_pressed(imgui.Key.down_arrow, True) and filtered_actions:
                self._drill_action_idx = (self._drill_action_idx + 1) % len(filtered_actions)
                self._scroll_to_selected = True
            elif imgui.is_key_pressed(imgui.Key.up_arrow, True) and filtered_actions:
                self._drill_action_idx = (self._drill_action_idx - 1) % len(filtered_actions)
                self._scroll_to_selected = True
            elif (
                imgui.is_key_pressed(imgui.Key.enter, False)
                or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
            ) and filtered_actions:
                self._execute_drill_action(item, filtered_actions[self._drill_action_idx])
                return
        else:
            if imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False):
                if self._drill_args_action is not None:
                    self._execute_drill_action(item, self._drill_args_action, args_text=self._drill_args)
                else:
                    args_val = self._drill_args
                    self.on_dismiss(False)
                    self.launcher.execute_with_args(
                        item,
                        args_val,
                        on_done=lambda ok, res_msg: (
                            log_event("LAUNCH", "ARGS_DONE", level="ok" if ok else "err", id=item.id, ok=ok, detail=res_msg),
                            self.toast(res_msg, "ok" if ok else "err"),
                        ),
                    )
                return

        # ---- 1. Breadcrumb Header + Sub-Input ----
        with fonts.use_ui(pill_sz):
            if imgui.small_button("← 返回##kd_drill_back"):
                self._leave_drill()
                return
            imgui.same_line(0.0, 8.0)
            crumb = (
                f"{item.title}  ›  {self._drill_args_action.title if self._drill_args_action else '带参数运行'}"
                if is_args
                else f"{item.title}  ›  更多动作"
            )
            imgui.align_text_to_frame_padding()
            imgui.text_colored(theme.accent, trim_label(crumb, max(160.0, imgui.get_content_region_avail().x - 16.0)))

        imgui.spacing()

        do_focus = False
        if self._want_focus:
            if self._focus_after_frames > 0:
                self._focus_after_frames -= 1
            else:
                do_focus = True
                self._want_focus = False

        font_ctx = fonts.use_ui_variant("launcher_input") if cfg_sz < 12 else fonts.use_ui(input_sz)
        with font_ctx:
            if do_focus:
                imgui.set_keyboard_focus_here()
            imgui.set_next_item_width(-1.0)
            imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(12.0, 9.0))
            if is_args:
                ch, nv = imgui.input_text_with_hint(
                    f"##kd_launcher_args_{self._input_ver}",
                    self._drill_args_hint,
                    self._drill_args,
                )
                if ch:
                    if self._swallow_leading_slash and nv == "/":
                        nv = ""
                        self._swallow_leading_slash = False
                        self._input_ver += 1
                        self._want_focus = True
                    else:
                        self._swallow_leading_slash = False
                    self._drill_args = nv
            else:
                ch, nv = imgui.input_text_with_hint(
                    f"##kd_launcher_actf_{self._input_ver}",
                    "搜索动作（支持中文拼音/英文）…",
                    self._drill_filter,
                )
                if ch:
                    if self._swallow_leading_slash and nv == "/":
                        nv = ""
                        self._swallow_leading_slash = False
                        self._input_ver += 1
                        self._want_focus = True
                    else:
                        self._swallow_leading_slash = False
                    self._drill_filter = nv
                    self._drill_action_idx = 0
            imgui.pop_style_var()

        imgui.spacing()
        imgui.separator()

        # ---- 2. Body: Action Cards or Argument Preview ----
        footer_h = max(22.0, sub_sz + 10.0)
        body_h = max(80.0, imgui.get_content_region_avail().y - footer_h - 6.0)
        imgui.begin_child("##kd_drill_body", ImVec2(0.0, body_h), imgui.ChildFlags_.none)
        try:
            if is_args:
                imgui.spacing()
                with fonts.use_ui(title_sz):
                    imgui.text_colored(theme.teal, "即将执行的命令：")
                imgui.spacing()
                preview_base = (
                    self._drill_args_action.subtitle
                    if self._drill_args_action is not None
                    else (item.subtitle or item.title)
                )
                preview_cmd = f"{preview_base}  {self._drill_args}".strip()
                with fonts.use_ui(sub_sz):
                    imgui.text_wrapped(preview_cmd)
                imgui.spacing()
                with fonts.use_ui(sub_sz):
                    imgui.text_colored(theme.text_muted, "支持动态变量：{date} / {time} / {clipboard} · 按 Enter 立即执行，按 Esc 返回。")
            elif not filtered_actions:
                imgui.spacing()
                with fonts.use_ui(title_sz):
                    imgui.text_colored(theme.text_muted, "  没有匹配的动作。")
            else:
                dl = imgui.get_window_draw_list()
                row_h = max(46.0, base_sz * 2.95)
                for idx, act in enumerate(filtered_actions):
                    sel = idx == self._drill_action_idx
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

                    if imgui.invisible_button(f"##l_act_{idx}", ImVec2(row_w, row_h)):
                        self._drill_action_idx = idx
                        self._execute_drill_action(item, act)
                        break

                    if imgui.is_item_hovered() and not sel:
                        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.05)), 7.0)

                    icon_sz = min(32.0, max(24.0, base_sz * 1.85))
                    ix = p0.x + 12.0
                    iy = p0.y + (row_h - icon_sz) * 0.5
                    draw_launcher_icon(dl, ix, iy, icon_sz, act.icon_key, act.color_key, theme)

                    tx = ix + icon_sz + 12.0
                    max_tw = max(80.0, p1.x - tx - 14.0)
                    with fonts.use_ui(title_sz):
                        dl.add_text(ImVec2(tx, p0.y + row_h * 0.13), u32(theme.text), trim_label(act.title, max_tw))
                    with fonts.use_ui(sub_sz):
                        dl.add_text(ImVec2(tx, p0.y + row_h * 0.55), u32(theme.text_muted), trim_label(act.subtitle, max_tw))
        finally:
            imgui.end_child()

        # ---- 3. Footer ----
        with fonts.use_ui(sub_sz):
            hint_txt = (
                "Enter 带参数运行 · Esc / Backspace 返回上一级"
                if is_args
                else f"↑↓ 选择动作 · Enter 执行 · Esc / Backspace 返回列表 · 共 {len(filtered_actions)} 个动作"
            )
            imgui.text_colored(theme.text_muted, hint_txt)
