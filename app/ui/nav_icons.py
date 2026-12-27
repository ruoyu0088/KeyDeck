"""Domain vector icons for KeyDeck's main titlebar tabs (rendered via imgui-kit TabControl icon_compact)."""

from __future__ import annotations

from imgui_bundle import ImVec2, imgui
from imgui_kit import IconDrawFn, TabControl, ThemePalette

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


def _draw_nav_icon(dl: imgui.ImDrawList, key: str, cx: float, cy: float, col: int) -> None:
    """Draw a crisp ~14x14 vector icon centered at (cx, cy)."""
    r = 6.0
    if key == "remote":
        dl.add_rect(ImVec2(cx - 4.0, cy - 6.5), ImVec2(cx + 4.0, cy + 6.5), col, 2.0, 1.4)
        dl.add_circle_filled(ImVec2(cx, cy - 2.5), 1.6, col, 8)
        dl.add_line(ImVec2(cx - 1.8, cy + 2.2), ImVec2(cx + 1.8, cy + 2.2), col, 1.3)
        dl.add_line(ImVec2(cx - 1.8, cy + 4.4), ImVec2(cx + 1.8, cy + 4.4), col, 1.3)
    elif key == "tester":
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
        dl.add_line(ImVec2(cx + 1.5, cy - 6.5), ImVec2(cx - 3.5, cy + 0.5), col, 1.6)
        dl.add_line(ImVec2(cx - 3.5, cy + 0.5), ImVec2(cx + 1.0, cy + 0.5), col, 1.6)
        dl.add_line(ImVec2(cx + 1.0, cy + 0.5), ImVec2(cx - 2.0, cy + 6.5), col, 1.6)
    elif key == "ime":
        dl.add_rect(ImVec2(cx - 6.0, cy - 5.5), ImVec2(cx + 6.0, cy + 5.5), col, 2.5, 1.4)
        dl.add_line(ImVec2(cx - 2.8, cy + 3.2), ImVec2(cx, cy - 3.2), col, 1.4)
        dl.add_line(ImVec2(cx, cy - 3.2), ImVec2(cx + 2.8, cy + 3.2), col, 1.4)
        dl.add_line(ImVec2(cx - 1.8, cy + 1.0), ImVec2(cx + 1.8, cy + 1.0), col, 1.2)
    elif key == "launcher":
        dl.add_circle(ImVec2(cx - 1.5, cy - 1.5), 4.5, col, 14, 1.5)
        dl.add_line(ImVec2(cx + 1.8, cy + 1.8), ImVec2(cx + 6.0, cy + 6.0), col, 1.8)
    elif key == "clipboard":
        dl.add_rect(ImVec2(cx - 5.0, cy - 5.0), ImVec2(cx + 5.0, cy + 6.2), col, 1.8, 1.4)
        dl.add_rect_filled(ImVec2(cx - 2.6, cy - 6.6), ImVec2(cx + 2.6, cy - 3.6), col, 1.0)
        dl.add_line(ImVec2(cx - 2.6, cy + 0.2), ImVec2(cx + 2.6, cy + 0.2), col, 1.2)
        dl.add_line(ImVec2(cx - 2.6, cy + 2.8), ImVec2(cx + 1.6, cy + 2.8), col, 1.2)
    elif key == "screenshot":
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
        dl.add_line(ImVec2(cx - 2.0, cy - 4.5), ImVec2(cx - 6.0, cy), col, 1.5)
        dl.add_line(ImVec2(cx - 6.0, cy), ImVec2(cx - 2.0, cy + 4.5), col, 1.5)
        dl.add_line(ImVec2(cx + 2.0, cy - 4.5), ImVec2(cx + 6.0, cy), col, 1.5)
        dl.add_line(ImVec2(cx + 6.0, cy), ImVec2(cx + 2.0, cy + 4.5), col, 1.5)
    else:
        dl.add_rect(ImVec2(cx - 4.2, cy - 4.2), ImVec2(cx + 4.2, cy + 4.2), col, 1.2, 1.4)
        for d in (-2.0, 2.0):
            dl.add_line(ImVec2(cx + d, cy - 6.4), ImVec2(cx + d, cy - 4.2), col, 1.2)
            dl.add_line(ImVec2(cx + d, cy + 4.2), ImVec2(cx + d, cy + 6.4), col, 1.2)
            dl.add_line(ImVec2(cx - 6.4, cy + d), ImVec2(cx - 4.2, cy + d), col, 1.2)
            dl.add_line(ImVec2(cx + 4.2, cy + d), ImVec2(cx + 6.4, cy + d), col, 1.2)


def make_nav_icon_fn(key: str) -> IconDrawFn:
    """Return an ``imgui_kit.IconDrawFn`` drawing KeyDeck's vector icon for *key*."""
    return lambda dl, cx, cy, _size, col, _k=key: _draw_nav_icon(dl, _k, cx, cy, col)


def nav_tab_meta(key: str) -> tuple[str, str]:
    """Return ``(short_label, description)`` for main tab *key*."""
    return _TAB_META.get(key, (key, ""))


def measure_icon_tabs(tabs: TabControl) -> float:
    return tabs.measure_width("icon_compact", group_every=4)


def render_icon_tabs(tabs: TabControl, theme: ThemePalette) -> None:
    tabs.render_tabs("icon_compact", group_every=4, theme=theme)
