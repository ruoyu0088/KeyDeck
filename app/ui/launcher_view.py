"""Polished floating Launcher overlay view rendered in KeyDeck's Launcher window mode."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import (
    CommandArgChoice,
    FontManager,
    GLTexture,
    ThemePalette,
    accent_button,
    copy_text,
    draw_gear_icon,
    trim_label,
    u32,
    with_alpha,
)

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

from ..core.app_log import log_event
from ..core.keymap import WindowInfo
from ..launcher.provider import LauncherAction, LauncherEngine, LauncherResult
from .app_icon_cache import AppIconCache
from .launcher_icons import draw_launcher_icon, resolve_icon_color


@dataclass
class _DrillFrame:
    """Single level in LauncherOverlayView's recursive drill-down navigation stack."""

    mode: str  # "actions" | "args"
    item: LauncherResult
    actions: list[LauncherAction] = field(default_factory=list)
    selected_idx: int = 0
    filter_text: str = ""
    args_text: str = ""
    args_hint: str = ""
    args_action: LauncherAction | None = None
    query_ctx: str = ""
    choices: list[CommandArgChoice] = field(default_factory=list)
    choices_source: str = ""  # "" | "clipboard" | "dynamic_live" | "dynamic_cache" | "static"
    allow_custom_args: bool = True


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
        self._img_thumb_cache: dict[str, GLTexture | None] = {}

        # Recursive drill-down navigation stack (empty => top-level search list)
        self._drill_stack: list[_DrillFrame] = []
        self._swallow_leading_slash: bool = False

    def _get_image_thumb(self, path_str: str) -> GLTexture | None:
        """Load and cache a GLTexture for an image file path (clipboard images or image files)."""
        p_clean = (path_str or "").strip().strip('"')
        if not p_clean or "\n" in p_clean or ";" in p_clean:
            return None
        if Path(p_clean).suffix.lower() not in _IMAGE_EXTS:
            return None
        if p_clean in self._img_thumb_cache:
            return self._img_thumb_cache[p_clean]
        if not Path(p_clean).is_file():
            self._img_thumb_cache[p_clean] = None
            return None
        if len(self._img_thumb_cache) >= 64:
            old_k, old_v = next(iter(self._img_thumb_cache.items()))
            del self._img_thumb_cache[old_k]
            if old_v is not None:
                try:
                    old_v.destroy()
                except Exception:
                    pass
        try:
            tex = GLTexture(nearest=False)
            if tex.update_from_file(p_clean) and tex.tex_id > 0:
                self._img_thumb_cache[p_clean] = tex
                return tex
            tex.destroy()
        except Exception:
            pass
        self._img_thumb_cache[p_clean] = None
        return None

    @property
    def _drill_mode(self) -> str:
        return self._drill_stack[-1].mode if self._drill_stack else "list"

    @property
    def _drill_actions(self) -> list[LauncherAction]:
        return self._drill_stack[-1].actions if self._drill_stack else []

    def destroy(self) -> None:
        self.icon_cache.destroy()
        for tex in self._img_thumb_cache.values():
            if tex is not None:
                try:
                    tex.destroy()
                except Exception:
                    pass
        self._img_thumb_cache.clear()

    def reset_for_open(self, target_win: WindowInfo | None) -> None:
        self.target_win = target_win
        self.query = ""
        self.category = "all"
        self.selected_idx = 0
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 1  # fire once after OS WM_SETFOCUS settles
        self._scroll_to_selected = False
        self._drill_stack.clear()
        self._swallow_leading_slash = False
        self.launcher.refresh_windows(exclude_pid=os.getpid())
        self.launcher.refresh_external_apps()
        log_event(
            "LAUNCH",
            "OPEN",
            target_proc=target_win.process if target_win else "",
            target_hwnd=target_win.hwnd if target_win else 0,
            open_wins=len(self.launcher.open_windows),
            ext_apps=len(self.launcher.external_apps),
        )

    def _category_tabs(self) -> list[tuple[str, str]]:
        cfg = self.launcher.config
        return [
            ("all", "全部"),
            ("windows", f"窗口 {cfg.windows_prefix}"),
            ("external", f"应用命令 {cfg.external_prefix}"),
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

    def _enter_actions_menu(self, item: LauncherResult, *, from_slash: bool = False, query_ctx: str | None = None) -> None:
        q_ctx = self.query if query_ctx is None else query_ctx
        actions = self.launcher.get_item_actions(item, query=q_ctx)
        if not actions:
            self.toast("该项目没有更多扩展动作", "info")
            return
        self._drill_stack.append(
            _DrillFrame(
                mode="actions",
                item=item,
                actions=actions,
                selected_idx=0,
                filter_text="",
                query_ctx=q_ctx,
            )
        )
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 0
        self._swallow_leading_slash = from_slash
        log_event("LAUNCH", "ENTER_ACTIONS", id=item.id, depth=len(self._drill_stack), count=len(actions))

    def _enter_args_mode(
        self,
        item: LauncherResult,
        *,
        hint: str,
        action: LauncherAction | None = None,
        from_slash: bool = False,
        query_ctx: str | None = None,
    ) -> None:
        q_ctx = self.query if query_ctx is None else query_ctx
        choices_src = ""
        choices_list: list[CommandArgChoice] = []
        allow_custom = True
        eff_hint = hint or f"输入 {item.title} 的参数，回车运行…"
        if item.kind == "external_cmd" and (action is None or action.kind == "run_args"):
            ext_app, ext_cmd = item.payload
            choices_src, choices_list, allow_custom = self.launcher.get_external_arg_choices(ext_app, ext_cmd)
            if choices_src == "clipboard":
                eff_hint = "搜索最近剪贴板历史（支持拼音），回车传入；或直接输入文本…"
            elif choices_src in ("dynamic_live", "dynamic_cache", "static"):
                eff_hint = "搜索候选项（支持拼音），回车执行…"
        self._drill_stack.append(
            _DrillFrame(
                mode="args",
                item=item,
                args_text="",
                args_hint=eff_hint,
                args_action=action,
                query_ctx=q_ctx,
                choices=choices_list,
                choices_source=choices_src,
                allow_custom_args=allow_custom,
            )
        )
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 0
        self._swallow_leading_slash = from_slash
        log_event(
            "LAUNCH",
            "ENTER_ARGS",
            id=item.id,
            depth=len(self._drill_stack),
            action=action.id if action else "direct",
            choices_src=choices_src,
            choices_n=len(choices_list),
        )

    def _enter_slash_drill(self, item: LauncherResult, *, query_ctx: str | None = None) -> None:
        can_args, hint = self.launcher.supports_direct_args(item)
        if can_args:
            self._enter_args_mode(item, hint=hint, action=None, from_slash=True, query_ctx=query_ctx)
        else:
            self._enter_actions_menu(item, from_slash=True, query_ctx=query_ctx)

    def _leave_drill(self) -> None:
        if self._drill_stack:
            self._drill_stack.pop()
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 0
        self._scroll_to_selected = True

    def render(self, theme: ThemePalette, fonts: FontManager) -> None:
        self.icon_cache.poll_uploads()
        if self._drill_stack:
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
                f"搜索窗口、应用命令、程序、收藏、设置、算式…  (前导: {cfg.windows_prefix} / {cfg.external_prefix} / {cfg.commander_prefix} / {cfg.win_settings_prefix} / {cfg.apps_prefix} / {cfg.favorites_prefix} + 空格)",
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
        restore_prev = item.kind == "commander"
        if item.kind == "external_cmd":
            ext_app, ext_cmd = item.payload
            restore_prev = not self.launcher.should_focus_external(ext_app.app_id, ext_cmd.id)
        self.on_dismiss(restore_prev)
        self.launcher.execute(
            item,
            target_hwnd=target_hwnd,
            on_copy=copy_text,
            on_done=lambda ok, res_msg: (
                log_event("LAUNCH", "EXEC_DONE", level="ok" if ok else "err", id=item.id, ok=ok, detail=res_msg),
                self.toast(res_msg, "ok" if ok else "err"),
            ),
        )

    def _drill_into_action(self, frame: _DrillFrame, action: LauncherAction, *, from_slash: bool = False) -> bool:
        """Drill deeper from an action row when pressing '/' or Ctrl+Enter inside a drill view."""
        if action.kind in ("fs_dir", "browse_dir"):
            sub_item = self.launcher.make_fs_result(str(action.payload), is_dir=True)
            self._enter_actions_menu(sub_item, from_slash=from_slash, query_ctx="")
            return True
        if action.kind == "fs_file":
            sub_item = self.launcher.make_fs_result(str(action.payload), is_dir=False)
            if from_slash:
                self._enter_slash_drill(sub_item, query_ctx="")
            else:
                self._enter_actions_menu(sub_item, from_slash=False, query_ctx="")
            return True
        if from_slash and action.ask_args:
            self._enter_args_mode(
                frame.item,
                hint=action.args_hint or f"输入「{action.title}」的参数，回车执行…",
                action=action,
                from_slash=True,
                query_ctx=frame.query_ctx,
            )
            return True
        return False

    def _execute_drill_action(self, frame: _DrillFrame, action: LauncherAction, *, args_text: str = "") -> None:
        if action.kind == "browse_dir":
            sub_item = self.launcher.make_fs_result(str(action.payload), is_dir=True)
            self._enter_actions_menu(sub_item, from_slash=False, query_ctx="")
            return
        if action.ask_args and not args_text and frame.mode == "actions":
            self._enter_args_mode(
                frame.item,
                hint=action.args_hint or f"输入「{action.title}」的参数，回车执行…",
                action=action,
                query_ctx=frame.query_ctx,
            )
            return
        log_event("LAUNCH", "EXEC_ACTION", id=frame.item.id, action=action.id, args=args_text)
        keep_open = action.kind in ("toggle_topmost", "ext_toggle_focus")
        if not keep_open:
            restore_prev = False
            if action.kind == "ext_run_alt_focus":
                restore_prev = not bool(action.payload[2])
            elif action.kind == "run_args" and frame.item.kind == "external_cmd":
                ext_app, ext_cmd = frame.item.payload
                restore_prev = not self.launcher.should_focus_external(ext_app.app_id, ext_cmd.id)
            self.on_dismiss(restore_prev)
        self.launcher.execute_item_action(
            frame.item,
            action,
            args_text=args_text,
            query=frame.query_ctx,
            on_copy=copy_text,
            on_done=lambda ok, res_msg: (
                log_event("LAUNCH", "ACTION_DONE", level="ok" if ok else "err", action=action.id, ok=ok, detail=res_msg),
                self.toast(res_msg, "ok" if ok else "err"),
            ),
        )
        if keep_open:
            frame.actions = self.launcher.get_item_actions(frame.item, query=frame.query_ctx)

    def _format_breadcrumb(self) -> str:
        segs: list[str] = []
        for idx, fr in enumerate(self._drill_stack):
            if idx == len(self._drill_stack) - 1 and fr.mode == "args":
                segs.append(fr.item.title)
                if fr.choices_source == "clipboard":
                    segs.append("选择剪贴板")
                elif fr.choices_source == "dynamic_live":
                    segs.append("实时列表")
                elif fr.choices_source == "dynamic_cache":
                    segs.append("离线缓存列表")
                elif fr.choices_source == "static":
                    segs.append("选择候选项")
                else:
                    segs.append(fr.args_action.title if fr.args_action else "带参数运行")
            else:
                segs.append(fr.item.title)
        if len(segs) > 4:
            segs = [segs[0], "…", segs[-2], segs[-1]]
        return "  ›  ".join(segs)

    def _submit_args_value(self, frame: _DrillFrame, args_val: str) -> None:
        item = frame.item
        if frame.args_action is not None:
            self._execute_drill_action(frame, frame.args_action, args_text=args_val)
            return
        restore_prev = False
        if item.kind == "external_cmd":
            ext_app, ext_cmd = item.payload
            restore_prev = not self.launcher.should_focus_external(ext_app.app_id, ext_cmd.id)
        self.on_dismiss(restore_prev)
        self.launcher.execute_with_args(
            item,
            args_val,
            on_done=lambda ok, res_msg: (
                log_event("LAUNCH", "ARGS_DONE", level="ok" if ok else "err", id=item.id, ok=ok, detail=res_msg),
                self.toast(res_msg, "ok" if ok else "err"),
            ),
        )

    def _render_drill_view(self, theme: ThemePalette, fonts: FontManager) -> None:
        """Render the top frame of the recursive drill-down stack (actions / folder browser / args)."""
        frame = self._drill_stack[-1]
        item = frame.item

        cfg_sz = int(getattr(self.launcher.config, "font_size", 0) or 0)
        base_sz = int(cfg_sz) if cfg_sz >= 12 else int(round(fonts.ui_size))
        input_sz = float(max(12, base_sz))
        title_sz = float(max(12, base_sz))
        sub_sz = float(max(11, base_sz - 3))
        pill_sz = float(max(11, base_sz - 3))

        is_args = frame.mode == "args"
        has_choices_ui = is_args and bool(frame.choices_source)
        filtered_actions = (
            []
            if is_args
            else self.launcher.filter_item_actions(frame.actions, frame.filter_text)
        )
        filtered_choices = (
            self.launcher.filter_arg_choices(frame.choices, frame.args_text)
            if has_choices_ui
            else []
        )
        active_list_len = len(filtered_choices) if has_choices_ui else len(filtered_actions)
        if active_list_len > 0:
            frame.selected_idx = max(0, min(frame.selected_idx, active_list_len - 1))
        else:
            frame.selected_idx = 0

        # Keyboard handling in drill mode
        io = imgui.get_io()
        if imgui.is_key_pressed(imgui.Key.f1, False):
            self.on_open_full_ui()
            return
        if imgui.is_key_pressed(imgui.Key.escape, False):
            self._leave_drill()
            return
        cur_buf = frame.args_text if is_args else frame.filter_text
        if not cur_buf and imgui.is_key_pressed(imgui.Key.backspace, False):
            self._leave_drill()
            return

        if not is_args:
            if imgui.is_key_pressed(imgui.Key.down_arrow, True) and filtered_actions:
                frame.selected_idx = (frame.selected_idx + 1) % len(filtered_actions)
                self._scroll_to_selected = True
            elif imgui.is_key_pressed(imgui.Key.up_arrow, True) and filtered_actions:
                frame.selected_idx = (frame.selected_idx - 1) % len(filtered_actions)
                self._scroll_to_selected = True
            elif (
                filtered_actions
                and not io.key_ctrl
                and not io.key_alt
                and not io.key_shift
                and (imgui.is_key_pressed(imgui.Key.slash, False) or imgui.is_key_pressed(imgui.Key.keypad_divide, False))
            ):
                if self._drill_into_action(frame, filtered_actions[frame.selected_idx], from_slash=True):
                    return
            elif (
                io.key_ctrl
                and (imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False))
                and filtered_actions
            ):
                if self._drill_into_action(frame, filtered_actions[frame.selected_idx], from_slash=False):
                    return
            elif (
                imgui.is_key_pressed(imgui.Key.enter, False)
                or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
            ) and filtered_actions:
                self._execute_drill_action(frame, filtered_actions[frame.selected_idx])
                return
        else:
            if has_choices_ui:
                if imgui.is_key_pressed(imgui.Key.down_arrow, True) and filtered_choices:
                    frame.selected_idx = (frame.selected_idx + 1) % len(filtered_choices)
                    self._scroll_to_selected = True
                elif imgui.is_key_pressed(imgui.Key.up_arrow, True) and filtered_choices:
                    frame.selected_idx = (frame.selected_idx - 1) % len(filtered_choices)
                    self._scroll_to_selected = True
            if imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False):
                if has_choices_ui:
                    if io.key_shift and frame.allow_custom_args:
                        self._submit_args_value(frame, frame.args_text)
                        return
                    if filtered_choices:
                        self._submit_args_value(frame, filtered_choices[frame.selected_idx].value)
                        return
                    if frame.allow_custom_args:
                        self._submit_args_value(frame, frame.args_text)
                        return
                    self.toast("没有匹配的候选项", "info")
                    return
                self._submit_args_value(frame, frame.args_text)
                return

        # ---- 1. Breadcrumb Header + Sub-Input ----
        with fonts.use_ui(pill_sz):
            if imgui.small_button("← 返回##kd_drill_back"):
                self._leave_drill()
                return
            imgui.same_line(0.0, 8.0)
            crumb = self._format_breadcrumb()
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
                    frame.args_hint,
                    frame.args_text,
                )
                if ch:
                    if self._swallow_leading_slash and nv == "/":
                        nv = ""
                        self._swallow_leading_slash = False
                        self._input_ver += 1
                        self._want_focus = True
                    else:
                        self._swallow_leading_slash = False
                    frame.args_text = nv
                    if has_choices_ui:
                        frame.selected_idx = 0
            else:
                has_fs = any(a.kind in ("fs_dir", "fs_file") for a in frame.actions)
                hint_str = "搜索文件、子文件夹或动作（支持拼音/英文）…" if has_fs else "搜索动作（支持中文拼音/英文）…"
                ch, nv = imgui.input_text_with_hint(
                    f"##kd_launcher_actf_{self._input_ver}",
                    hint_str,
                    frame.filter_text,
                )
                if ch:
                    if self._swallow_leading_slash and nv == "/":
                        nv = ""
                        self._swallow_leading_slash = False
                        self._input_ver += 1
                        self._want_focus = True
                    else:
                        self._swallow_leading_slash = False
                    frame.filter_text = nv
                    frame.selected_idx = 0
            imgui.pop_style_var()

        imgui.spacing()
        imgui.separator()

        # ---- 2. Body: Action / Directory / Choices Cards (+ Right Image Preview when selected is image) ----
        footer_h = max(22.0, sub_sz + 10.0)
        body_h = max(80.0, imgui.get_content_region_avail().y - footer_h - 6.0)
        sel_img_tex: GLTexture | None = None
        sel_img_choice: CommandArgChoice | None = None
        if is_args and has_choices_ui and filtered_choices:
            sel_ch = filtered_choices[frame.selected_idx]
            if frame.choices_source == "clipboard" or Path(sel_ch.value).suffix.lower() in _IMAGE_EXTS:
                sel_img_tex = self._get_image_thumb(sel_ch.value)
                if sel_img_tex is not None and sel_img_tex.tex_id > 0:
                    sel_img_choice = sel_ch

        avail_w = imgui.get_content_region_avail().x
        preview_w = 0.0
        list_w = 0.0
        if sel_img_tex is not None and avail_w >= 460.0:
            preview_w = max(200.0, min(300.0, avail_w * 0.38))
            list_w = max(220.0, avail_w - preview_w - 10.0)

        imgui.begin_child("##kd_drill_body", ImVec2(list_w, body_h), imgui.ChildFlags_.none)
        try:
            if is_args and has_choices_ui:
                if not filtered_choices:
                    imgui.spacing()
                    with fonts.use_ui(title_sz):
                        if frame.allow_custom_args and frame.args_text.strip():
                            imgui.text_colored(theme.teal, f"  无匹配候选项，按 Enter 将直接传入文本：「{frame.args_text.strip()[:48]}」")
                        elif frame.choices_source == "clipboard":
                            imgui.text_colored(theme.text_muted, "  暂无匹配的剪贴板历史。")
                        else:
                            imgui.text_colored(theme.text_muted, "  没有匹配的候选项。")
                else:
                    dl = imgui.get_window_draw_list()
                    row_h = max(46.0, base_sz * 2.95)
                    for idx, ch_item in enumerate(filtered_choices):
                        sel = idx == frame.selected_idx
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

                        if imgui.invisible_button(f"##l_ch_{idx}", ImVec2(row_w, row_h)):
                            frame.selected_idx = idx
                            self._submit_args_value(frame, ch_item.value)
                            break

                        if imgui.is_item_hovered() and not sel:
                            dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.05)), 7.0)

                        icon_sz = min(34.0, max(24.0, base_sz * 1.95))
                        ix = p0.x + 12.0
                        iy = p0.y + (row_h - icon_sz) * 0.5
                        if frame.choices_source == "clipboard":
                            ikey = "copy" if "文本" in ch_item.badge else ("folder" if "文件" in ch_item.badge else "device")
                            ckey = "teal" if "图片" in ch_item.badge else ("amber" if "文件" in ch_item.badge else "accent")
                        else:
                            ikey = "play"
                            ckey = "purple" if frame.choices_source == "dynamic_live" else "cyan"

                        thumb_tex = (
                            self._get_image_thumb(ch_item.value)
                            if (frame.choices_source == "clipboard" or Path(ch_item.value).suffix.lower() in _IMAGE_EXTS)
                            else None
                        )
                        if thumb_tex is not None and thumb_tex.tex_id > 0:
                            tw = max(1, int(thumb_tex.width or 1))
                            th = max(1, int(thumb_tex.height or 1))
                            sc = min(icon_sz / tw, icon_sz / th)
                            dw, dh = tw * sc, th * sc
                            dx = ix + (icon_sz - dw) * 0.5
                            dy = iy + (icon_sz - dh) * 0.5
                            dl.add_rect_filled(
                                ImVec2(ix, iy),
                                ImVec2(ix + icon_sz, iy + icon_sz),
                                u32(with_alpha(theme.text, 0.08)),
                                4.0,
                            )
                            dl.add_image(
                                imgui.ImTextureRef(thumb_tex.tex_id),
                                ImVec2(dx, dy),
                                ImVec2(dx + dw, dy + dh),
                            )
                            dl.add_rect(
                                ImVec2(ix, iy),
                                ImVec2(ix + icon_sz, iy + icon_sz),
                                u32(with_alpha(theme.border, 0.75)),
                                4.0,
                                1.0,
                            )
                        else:
                            draw_launcher_icon(dl, ix, iy, icon_sz, ikey, ckey, theme)

                        right_edge = p1.x - 10.0
                        if ch_item.badge:
                            col_vec = resolve_icon_color(theme, ckey)
                            with fonts.use_ui(pill_sz):
                                bsz = imgui.calc_text_size(ch_item.badge)
                                bw = bsz.x + 12.0
                                bh = bsz.y + 5.0
                                bx1 = right_edge
                                bx0 = bx1 - bw
                                by0 = p0.y + (row_h - bh) * 0.5
                                dl.add_rect_filled(ImVec2(bx0, by0), ImVec2(bx1, by0 + bh), u32(with_alpha(col_vec, 0.16)), 4.0)
                                dl.add_text(ImVec2(bx0 + 6.0, by0 + 2.5), u32(col_vec), ch_item.badge)
                                right_edge = bx0 - 6.0

                        tx = ix + icon_sz + 12.0
                        max_tw = max(80.0, right_edge - tx - 8.0)
                        with fonts.use_ui(title_sz):
                            dl.add_text(ImVec2(tx, p0.y + row_h * 0.13), u32(theme.text), trim_label(ch_item.title, max_tw))
                        with fonts.use_ui(sub_sz):
                            dl.add_text(ImVec2(tx, p0.y + row_h * 0.55), u32(theme.text_muted), trim_label(ch_item.subtitle or ch_item.value, max_tw))
            elif is_args:
                imgui.spacing()
                with fonts.use_ui(title_sz):
                    imgui.text_colored(theme.teal, "即将执行的命令：")
                imgui.spacing()
                preview_base = (
                    frame.args_action.subtitle
                    if frame.args_action is not None
                    else (item.subtitle or item.title)
                )
                preview_cmd = f"{preview_base}  {frame.args_text}".strip()
                with fonts.use_ui(sub_sz):
                    imgui.text_wrapped(preview_cmd)
                imgui.spacing()
                with fonts.use_ui(sub_sz):
                    imgui.text_colored(theme.text_muted, "支持动态变量：{date} / {time} / {clipboard} · 按 Enter 立即执行，按 Esc 返回。")
            elif not filtered_actions:
                imgui.spacing()
                with fonts.use_ui(title_sz):
                    imgui.text_colored(theme.text_muted, "  没有匹配的项目。")
            else:
                dl = imgui.get_window_draw_list()
                row_h = max(46.0, base_sz * 2.95)
                for idx, act in enumerate(filtered_actions):
                    sel = idx == frame.selected_idx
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
                        frame.selected_idx = idx
                        self._execute_drill_action(frame, act)
                        break

                    if imgui.is_item_hovered() and not sel:
                        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.05)), 7.0)

                    icon_sz = min(32.0, max(24.0, base_sz * 1.85))
                    ix = p0.x + 12.0
                    iy = p0.y + (row_h - icon_sz) * 0.5
                    tex_id = 0
                    if act.kind == "fs_file" and str(act.payload).lower().endswith((".exe", ".lnk")):
                        tex_id = self.icon_cache.get_texture_id(str(act.payload))
                    if tex_id > 0:
                        dl.add_image(
                            imgui.ImTextureRef(tex_id),
                            ImVec2(ix, iy),
                            ImVec2(ix + icon_sz, iy + icon_sz),
                        )
                    else:
                        draw_launcher_icon(dl, ix, iy, icon_sz, act.icon_key, act.color_key, theme)

                    right_edge = p1.x - 10.0
                    if act.badge:
                        col_vec = resolve_icon_color(theme, act.color_key)
                        with fonts.use_ui(pill_sz):
                            bsz = imgui.calc_text_size(act.badge)
                            bw = bsz.x + 12.0
                            bh = bsz.y + 5.0
                            bx1 = right_edge
                            bx0 = bx1 - bw
                            by0 = p0.y + (row_h - bh) * 0.5
                            dl.add_rect_filled(ImVec2(bx0, by0), ImVec2(bx1, by0 + bh), u32(with_alpha(col_vec, 0.16)), 4.0)
                            dl.add_text(ImVec2(bx0 + 6.0, by0 + 2.5), u32(col_vec), act.badge)
                            right_edge = bx0 - 6.0

                    tx = ix + icon_sz + 12.0
                    max_tw = max(80.0, right_edge - tx - 8.0)
                    with fonts.use_ui(title_sz):
                        dl.add_text(ImVec2(tx, p0.y + row_h * 0.13), u32(theme.text), trim_label(act.title, max_tw))
                    with fonts.use_ui(sub_sz):
                        dl.add_text(ImVec2(tx, p0.y + row_h * 0.55), u32(theme.text_muted), trim_label(act.subtitle, max_tw))
        finally:
            imgui.end_child()

        if sel_img_tex is not None and sel_img_choice is not None and preview_w > 0.0:
            imgui.same_line(0.0, 10.0)
            imgui.begin_child(
                "##kd_drill_img_preview",
                ImVec2(preview_w, body_h),
                imgui.ChildFlags_.borders,
                imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
            )
            try:
                inner_w = max(40.0, imgui.get_content_region_avail().x)
                caption_h = sub_sz * 2.6 + 12.0
                max_img_h = max(60.0, imgui.get_content_region_avail().y - caption_h)
                tw = max(1, int(sel_img_tex.width or 1))
                th = max(1, int(sel_img_tex.height or 1))
                sc = min(inner_w / tw, max_img_h / th, 1.0)
                dw, dh = max(1.0, tw * sc), max(1.0, th * sc)
                pad_x = max(0.0, (inner_w - dw) * 0.5)
                pad_y = max(0.0, (max_img_h - dh) * 0.5)
                if pad_y > 0.0:
                    imgui.set_cursor_pos_y(imgui.get_cursor_pos_y() + pad_y)
                if pad_x > 0.0:
                    imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + pad_x)
                imgui.image(imgui.ImTextureRef(sel_img_tex.tex_id), ImVec2(dw, dh))
                imgui.spacing()
                with fonts.use_ui(sub_sz):
                    imgui.text_colored(theme.text, trim_label(sel_img_choice.title, inner_w))
                    imgui.text_colored(theme.text_muted, f"{tw} × {th}")
            finally:
                imgui.end_child()

        # ---- 3. Footer ----
        with fonts.use_ui(sub_sz):
            if is_args and has_choices_ui:
                n_ch = len(filtered_choices)
                custom_tip = " · Shift+Enter 传自由文本" if frame.allow_custom_args else ""
                if frame.choices_source == "clipboard":
                    hint_txt = f"↑↓ 选择剪贴板 · Enter 传入{custom_tip} · Esc 返回 · 共 {n_ch} 条"
                elif frame.choices_source == "dynamic_live":
                    hint_txt = f"实时列表 · ↑↓ 选择 · Enter 执行{custom_tip} · Esc 返回 · 共 {n_ch} 项"
                elif frame.choices_source == "dynamic_cache":
                    hint_txt = f"离线缓存列表 · ↑↓ 选择 · Enter 启动并执行{custom_tip} · Esc 返回 · 共 {n_ch} 项"
                else:
                    hint_txt = f"↑↓ 选择候选项 · Enter 执行{custom_tip} · Esc 返回 · 共 {n_ch} 项"
            elif is_args:
                hint_txt = "Enter 带参数运行 · Esc / Backspace 返回上一级"
            else:
                has_fs = any(a.kind in ("fs_dir", "fs_file") for a in frame.actions)
                total_n = len(frame.actions)
                shown_n = len(filtered_actions)
                cnt = f"显示 {shown_n} / 共 {total_n} 项" if (not frame.filter_text.strip() and total_n > shown_n) else f"共 {shown_n} 项"
                if has_fs:
                    hint_txt = f"↑↓ 选择 · Enter 打开/执行 · / 进入下一级或输参 · Ctrl+Enter 更多动作 · Esc 返回 · {cnt}"
                else:
                    hint_txt = f"↑↓ 选择动作 · Enter 执行 · Esc / Backspace 返回上一级 · {cnt}"
            imgui.text_colored(theme.text_muted, hint_txt)
