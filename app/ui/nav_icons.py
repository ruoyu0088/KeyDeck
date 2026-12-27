"""Compact vector-icon titlebar tab strip for KeyDeck's main window."""

from __future__ import annotations

from imgui_bundle import ImVec2, imgui
from imgui_kit import TabControl, ThemePalette, u32, with_alpha

_TAB_META: dict[str, tuple[str, str]] = {
    "remote": ("遥控器", "G20S PRO 遥控器按键映射与窗口规则"),
    "tester": ("防抖", "主键盘双击拦截与按键测试"),
    "enhancer": ("增强", "F13 / j 键双角色宏层与应用热键"),
    "hotstrings": ("短语", "文本展开短语与动态变量"),
    "ime": ("输入法", "鼠标旁输入法状态悬浮指示器"),
    "launcher": ("启动器", "快速启动器、收藏、系统设置与窗口命令"),
    "clipboard": ("剪贴板", "剪贴板历史、固定片段与样式"),
    "screenshot": ("截图", "截图工作区、UIA 树、智能选区与 OCR"),
    "toml": ("TOML", "双层配置文件内置编辑器"),
    "devices": ("设备", "HID / Raw Input 设备列表与监听"),
}

_ICON_BTN_W = 32.0
_BTN_H = 26.0
_GAP = 4.0
_GROUP_GAP = 14.0  # keyboard F1-F4 | F5-F8 | F9-F12 cluster spacing


def _draw_nav_icon(dl: imgui.ImDrawList, key: str, cx: float, cy: float, col: int) -> None:
    """Draw a crisp ~14x14 vector icon centered at (cx, cy)."""
    r = 6.0
    if key == "remote":
        # Slim vertical remote body + D-pad dot
        dl.add_rect(ImVec2(cx - 4.0, cy - 6.5), ImVec2(cx + 4.0, cy + 6.5), col, 2.0, 1.4)
        dl.add_circle_filled(ImVec2(cx, cy - 2.5), 1.6, col, 8)
        dl.add_line(ImVec2(cx - 1.8, cy + 2.2), ImVec2(cx + 1.8, cy + 2.2), col, 1.3)
        dl.add_line(ImVec2(cx - 1.8, cy + 4.4), ImVec2(cx + 1.8, cy + 4.4), col, 1.3)
    elif key == "tester":
        # Debounce waveform pulse
        pts = [
            ImVec2(cx - 6.5, cy + 1.0),
            ImVec2(cx - 3.2, cy + 1.0),
            ImVec2(cx - 1.2, cy - 5.2),
            ImVec2(cx + 1.4, cy + 5.0),
            ImVec2(cx + 3.4, cy + 1.0),
            ImVec2(cx + 6.5, cy + 1.0),
        ]
        for a, b in zip(pts, pts[1:]):
            dl.add_line(a, b, col, 1.5)
    elif key == "enhancer":
        # Layered keycaps / stack
        dl.add_quad(
            ImVec2(cx, cy - 6.0),
            ImVec2(cx + 6.5, cy - 2.0),
            ImVec2(cx, cy + 2.0),
            ImVec2(cx - 6.5, cy - 2.0),
            col,
            1.4,
        )
        dl.add_line(ImVec2(cx - 5.8, cy + 1.5), ImVec2(cx, cy + 5.2), col, 1.4)
        dl.add_line(ImVec2(cx, cy + 5.2), ImVec2(cx + 5.8, cy + 1.5), col, 1.4)
    elif key == "hotstrings":
        # Lightning bolt
        dl.add_line(ImVec2(cx + 1.5, cy - 6.5), ImVec2(cx - 3.5, cy + 0.5), col, 1.6)
        dl.add_line(ImVec2(cx - 3.5, cy + 0.5), ImVec2(cx + 1.0, cy + 0.5), col, 1.6)
        dl.add_line(ImVec2(cx + 1.0, cy + 0.5), ImVec2(cx - 2.0, cy + 6.5), col, 1.6)
    elif key == "ime":
        # Language badge frame with 'A'
        dl.add_rect(ImVec2(cx - 6.0, cy - 5.5), ImVec2(cx + 6.0, cy + 5.5), col, 2.5, 1.4)
        dl.add_line(ImVec2(cx - 2.8, cy + 3.2), ImVec2(cx, cy - 3.2), col, 1.4)
        dl.add_line(ImVec2(cx, cy - 3.2), ImVec2(cx + 2.8, cy + 3.2), col, 1.4)
        dl.add_line(ImVec2(cx - 1.8, cy + 1.0), ImVec2(cx + 1.8, cy + 1.0), col, 1.2)
    elif key == "launcher":
        # Magnifying glass
        dl.add_circle(ImVec2(cx - 1.5, cy - 1.5), 4.5, col, 14, 1.5)
        dl.add_line(ImVec2(cx + 1.8, cy + 1.8), ImVec2(cx + 6.0, cy + 6.0), col, 1.8)
    elif key == "clipboard":
        # Clipboard board + top clip
        dl.add_rect(ImVec2(cx - 5.0, cy - 5.0), ImVec2(cx + 5.0, cy + 6.2), col, 1.8, 1.4)
        dl.add_rect_filled(ImVec2(cx - 2.6, cy - 6.6), ImVec2(cx + 2.6, cy - 3.6), col, 1.0)
        dl.add_line(ImVec2(cx - 2.6, cy + 0.2), ImVec2(cx + 2.6, cy + 0.2), col, 1.2)
        dl.add_line(ImVec2(cx - 2.6, cy + 2.8), ImVec2(cx + 1.6, cy + 2.8), col, 1.2)
    elif key == "screenshot":
        # Crop / viewfinder corners + center dot
        L = 3.2
        dl.add_line(ImVec2(cx - r, cy - r), ImVec2(cx - r + L, cy - r), col, 1.5)
        dl.add_line(ImVec2(cx - r, cy - r), ImVec2(cx - r, cy - r + L), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy - r), ImVec2(cx + r - L, cy - r), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy - r), ImVec2(cx + r, cy - r + L), col, 1.5)
        dl.add_line(ImVec2(cx - r, cy + r), ImVec2(cx - r + L, cy + r), col, 1.5)
        dl.add_line(ImVec2(cx - r, cy + r), ImVec2(cx - r, cy + r - L), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy + r), ImVec2(cx + r - L, cy + r), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy + r), ImVec2(cx + r, cy + r - L), col, 1.5)
        dl.add_circle_filled(ImVec2(cx, cy), 1.8, col, 8)
    elif key == "toml":
        # Code brackets < >
        dl.add_line(ImVec2(cx - 2.0, cy - 4.5), ImVec2(cx - 6.0, cy), col, 1.5)
        dl.add_line(ImVec2(cx - 6.0, cy), ImVec2(cx - 2.0, cy + 4.5), col, 1.5)
        dl.add_line(ImVec2(cx + 2.0, cy - 4.5), ImVec2(cx + 6.0, cy), col, 1.5)
        dl.add_line(ImVec2(cx + 6.0, cy), ImVec2(cx + 2.0, cy + 4.5), col, 1.5)
    else:
        # Devices / chip
        dl.add_rect(ImVec2(cx - 4.2, cy - 4.2), ImVec2(cx + 4.2, cy + 4.2), col, 1.2, 1.4)
        for d in (-2.0, 2.0):
            dl.add_line(ImVec2(cx + d, cy - 6.4), ImVec2(cx + d, cy - 4.2), col, 1.2)
            dl.add_line(ImVec2(cx + d, cy + 4.2), ImVec2(cx + d, cy + 6.4), col, 1.2)
            dl.add_line(ImVec2(cx - 6.4, cy + d), ImVec2(cx - 4.2, cy + d), col, 1.2)
            dl.add_line(ImVec2(cx + 4.2, cy + d), ImVec2(cx + 6.4, cy + d), col, 1.2)


def _tab_width(tabs: TabControl, key: str) -> float:
    if tabs.active_key == key:
        lbl = _TAB_META.get(key, (key, ""))[0]
        return 26.0 + imgui.calc_text_size(lbl).x + 10.0
    return _ICON_BTN_W


def _gap_before(idx: int) -> float:
    if idx <= 0:
        return 0.0
    return _GROUP_GAP if (idx % 4 == 0) else _GAP


def measure_icon_tabs(tabs: TabControl) -> float:
    if not tabs.tabs:
        return 0.0
    total = sum(_tab_width(tabs, t.key) for t in tabs.tabs)
    gaps = sum(_gap_before(i) for i in range(1, len(tabs.tabs)))
    return total + gaps


def render_icon_tabs(tabs: TabControl, theme: ThemePalette) -> None:
    dl = imgui.get_window_draw_list()
    for idx, tab in enumerate(tabs.tabs):
        if idx > 0:
            gap = _gap_before(idx)
            imgui.same_line(0.0, gap)
        active = tabs.active_key == tab.key
        w = _tab_width(tabs, tab.key)
        p0 = imgui.get_cursor_screen_pos()
        p1 = ImVec2(p0.x + w, p0.y + _BTN_H)

        # Subtle vertical divider centered in the F4|F5 and F8|F9 cluster gaps
        if idx > 0 and idx % 4 == 0:
            gx = p0.x - _GROUP_GAP * 0.5
            dl.add_line(
                ImVec2(gx, p0.y + 6.0),
                ImVec2(gx, p1.y - 6.0),
                u32(with_alpha(theme.text_muted, 0.28)),
                1.0,
            )

        clicked = imgui.invisible_button(f"##nav_tab_{tab.key}", ImVec2(w, _BTN_H))
        hovered = imgui.is_item_hovered()

        if active:
            bg = with_alpha(theme.accent, 0.24 if theme.is_dark else 0.16)
            dl.add_rect_filled(p0, p1, u32(bg), 6.0)
            dl.add_rect(p0, p1, u32(with_alpha(theme.accent, 0.55)), 6.0, 1.0)
            fg = u32(theme.accent)
        elif hovered:
            dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.09)), 6.0)
            fg = u32(theme.text)
        else:
            fg = u32(theme.text_muted)

        cy = p0.y + _BTN_H * 0.5
        if active:
            lbl = _TAB_META.get(tab.key, (tab.key, ""))[0]
            _draw_nav_icon(dl, tab.key, p0.x + 14.0, cy, fg)
            ty = p0.y + (_BTN_H - imgui.get_text_line_height()) * 0.5
            dl.add_text(ImVec2(p0.x + 25.0, ty), u32(theme.text), lbl)
        else:
            _draw_nav_icon(dl, tab.key, p0.x + w * 0.5, cy, fg)

        if hovered:
            name, desc = _TAB_META.get(tab.key, (tab.key, ""))
            fkey = f"F{idx + 1}" if idx < 12 else ""
            title = f"{name} ({fkey})" if fkey else name
            imgui.set_tooltip(f"{title}\n{desc}" if desc else title)
        if clicked:
            tabs.select(tab.key)
