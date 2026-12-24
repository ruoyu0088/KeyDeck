"""Interactive 87-key TKL mechanical keyboard canvas for main-keyboard testing & debouncing."""

from __future__ import annotations

import time
from dataclasses import dataclass

from imgui_bundle import imgui
from imgui_kit import FontManager, ThemePalette, blend_vec4, u32, with_alpha

from ..core.debouncer import DebouncerEngine, LAYOUT_87, TOTAL_COLS


@dataclass(frozen=True)
class KeyboardColors:
    kb_chassis: imgui.ImVec4
    kb_chassis_border: imgui.ImVec4
    key_idle: imgui.ImVec4
    key_idle_test: imgui.ImVec4
    key_idle_hit: imgui.ImVec4
    key_press: imgui.ImVec4
    key_press_hit: imgui.ImVec4
    key_border: imgui.ImVec4
    key_border_hover: imgui.ImVec4
    key_shadow: imgui.ImVec4
    key_fg: imgui.ImVec4
    key_press_fg: imgui.ImVec4
    key_state_press_fg: imgui.ImVec4
    key_test_fg: imgui.ImVec4
    key_hit_fg: imgui.ImVec4


def derive_keyboard_colors(t: ThemePalette) -> KeyboardColors:
    if t.is_dark:
        kb_chassis = blend_vec4(t.window_bg, imgui.ImVec4(0.0, 0.0, 0.0, 1.0), 0.25)
        key_idle = t.input_bg
        key_idle_test = blend_vec4(t.input_bg, t.green, 0.24)
        key_idle_hit = blend_vec4(t.input_bg, t.red, 0.34)
        key_shadow = with_alpha(blend_vec4(t.window_bg, imgui.ImVec4(0.0, 0.0, 0.0, 1.0), 0.60), 0.70)
    else:
        kb_chassis = blend_vec4(t.window_bg, t.border, 0.45)
        key_idle = t.card_bg
        key_idle_test = blend_vec4(t.card_bg, t.green, 0.18)
        key_idle_hit = blend_vec4(t.card_bg, t.red, 0.18)
        key_shadow = with_alpha(t.border, 0.55)
    return KeyboardColors(
        kb_chassis=kb_chassis,
        kb_chassis_border=t.border,
        key_idle=key_idle,
        key_idle_test=key_idle_test,
        key_idle_hit=key_idle_hit,
        key_press=t.accent,
        key_press_hit=t.red,
        key_border=t.border,
        key_border_hover=t.accent_hover,
        key_shadow=key_shadow,
        key_fg=t.text,
        key_press_fg=t.text_on_accent,
        key_state_press_fg=blend_vec4(t.text_on_accent, t.accent_hover, 0.25),
        key_test_fg=t.green,
        key_hit_fg=t.red,
    )


def _fmt_time(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int((t % 1) * 1000):03d}"


def render_tkl_keyboard(
    *,
    theme: ThemePalette,
    fonts: FontManager,
    debouncer: DebouncerEngine,
) -> None:
    avail_w = imgui.get_content_region_avail().x
    pad_outer = 14.0
    inner_w = max(620.0, avail_w - pad_outer * 2.0)
    unit = inner_w / TOTAL_COLS
    key_h = max(36.0, min(58.0, unit * 3.8))
    gap_row_h = max(8.0, key_h * 0.26)
    row_gap = 4.0
    col_gap = 4.0

    kb_content_h = 6 * key_h + 5 * row_gap + gap_row_h + row_gap
    panel_h = kb_content_h + pad_outer * 2.0 + 4.0

    kb_col = derive_keyboard_colors(theme)
    imgui.push_style_color(imgui.Col_.child_bg, kb_col.kb_chassis)
    imgui.push_style_color(imgui.Col_.border, kb_col.kb_chassis_border)
    imgui.begin_child(
        "##TklKeyboardPanel",
        imgui.ImVec2(0.0, panel_h),
        imgui.ChildFlags_.borders,
        imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
    )
    try:
        origin = imgui.get_cursor_screen_pos()
        kb_w = unit * TOTAL_COLS
        start_x = origin.x + max(0.0, (imgui.get_content_region_avail().x - kb_w) * 0.5)
        start_y = origin.y + 2.0

        row_y: dict[int, float] = {}
        cur_y = start_y
        for r in range(7):
            row_y[r] = cur_y
            cur_y += (gap_row_h + row_gap) if r == 1 else (key_h + row_gap)

        dl = imgui.get_window_draw_list()
        mouse_pos = imgui.get_mouse_pos()
        hovered_window = imgui.is_window_hovered()

        col_shadow = u32(kb_col.key_shadow)
        col_border = u32(kb_col.key_border)
        col_border_hover = u32(kb_col.key_border_hover)
        col_idle = u32(kb_col.key_idle)
        col_idle_test = u32(kb_col.key_idle_test)
        col_idle_hit = u32(kb_col.key_idle_hit)
        col_press = u32(kb_col.key_press)
        col_press_hit = u32(kb_col.key_press_hit)
        col_fg = u32(kb_col.key_fg)
        col_press_fg = u32(kb_col.key_press_fg)
        col_state_press_fg = u32(kb_col.key_state_press_fg)
        col_test_fg = u32(kb_col.key_test_fg)
        col_hit_fg = u32(kb_col.key_hit_fg)

        main_size = max(11.0, min(fonts.ui_size, key_h * 0.31))
        small_size = max(9.5, min(fonts.ui_size * 0.76, key_h * 0.24))

        now_perf = time.perf_counter()
        hovered_kid: str | None = None
        label_items: list[tuple[float, float, float, float, str, int]] = []
        badge_items: list[tuple[float, float, float, float, str, int, str, int]] = []

        for r, c, span, text, kid in LAYOUT_87:
            k = debouncer.keys[kid]
            x0 = start_x + c * unit + col_gap * 0.5
            y0 = row_y[r]
            x1 = start_x + (c + span) * unit - col_gap * 0.5
            y1 = y0 + key_h

            is_hovered = hovered_window and (x0 <= mouse_pos.x <= x1) and (y0 <= mouse_pos.y <= y1)
            if is_hovered:
                hovered_kid = kid

            vis_down = k.down or (now_perf < k.flash_until)
            if vis_down:
                bg_u32 = col_press_hit if k.count else col_press
                fg_u32 = col_press_fg
                state_txt = "按下"
                state_u32 = col_state_press_fg
                cnt_u32 = col_press_fg
                press_offset = 1.5
            else:
                if k.count:
                    bg_u32 = col_idle_hit
                elif k.press_total > 0:
                    bg_u32 = col_idle_test
                else:
                    bg_u32 = col_idle
                fg_u32 = col_fg
                state_txt = f"✓{k.press_total}" if k.press_total > 0 else ""
                state_u32 = col_test_fg
                cnt_u32 = col_hit_fg
                press_offset = 0.0

            if not vis_down:
                dl.add_rect_filled(imgui.ImVec2(x0, y0 + 2.5), imgui.ImVec2(x1, y1 + 2.5), col_shadow, 6.0)

            p0 = imgui.ImVec2(x0, y0 + press_offset)
            p1 = imgui.ImVec2(x1, y1 + press_offset)
            dl.add_rect_filled(p0, p1, bg_u32, 6.0)
            dl.add_rect(p0, p1, col_border_hover if is_hovered else col_border, 6.0, 1.5 if is_hovered else 1.0)

            label_items.append((p0.x, p0.y, p1.x, p1.y, text, fg_u32))
            cnt_txt = f"×{k.count}" if k.count > 0 else ""
            if state_txt or cnt_txt:
                badge_items.append((p0.x, p0.y, p1.x, p1.y, state_txt, state_u32, cnt_txt, cnt_u32))

        with fonts.use_ui(main_size):
            for px0, py0, px1, py1, text, fg_u32 in label_items:
                tsz = imgui.calc_text_size(text)
                dl.add_text(
                    imgui.ImVec2(px0 + ((px1 - px0) - tsz.x) * 0.5, py0 + (py1 - py0) * 0.36 - tsz.y * 0.5),
                    fg_u32,
                    text,
                )

        if badge_items:
            with fonts.use_ui(small_size):
                for px0, py0, px1, py1, st_txt, st_u32, cn_txt, cn_u32 in badge_items:
                    if st_txt:
                        ssz = imgui.calc_text_size(st_txt)
                        dl.add_text(imgui.ImVec2(px0 + 4.0, py1 - ssz.y - 3.0), st_u32, st_txt)
                    if cn_txt:
                        csz = imgui.calc_text_size(cn_txt)
                        dl.add_text(imgui.ImVec2(px1 - csz.x - 4.0, py1 - csz.y - 3.0), cn_u32, cn_txt)

        if hovered_kid is not None:
            hk = debouncer.keys[hovered_kid]
            imgui.begin_tooltip()
            imgui.text(f"主键盘按键：{hk.label}  ({hovered_kid})")
            imgui.separator()
            imgui.text(f"累计触发：{hk.press_total} 次")
            imgui.text(f"双击次数：{hk.count} 次")
            if hk.last_release is not None:
                imgui.text(f"最近释放：{_fmt_time(hk.last_release)}")
            imgui.end_tooltip()
    finally:
        imgui.end_child()
        imgui.pop_style_color(2)
