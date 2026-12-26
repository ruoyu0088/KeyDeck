"""Unified vector icon badges for KeyDeck Launcher groups and item types."""

from __future__ import annotations

from imgui_bundle import ImVec2, imgui
from imgui_kit import ThemePalette, u32, with_alpha

ICON_KEYS: tuple[tuple[str, str], ...] = (
    ("folder", "文件夹"),
    ("config", "配置 / 滑块"),
    ("dev", "开发 / 终端"),
    ("tools", "工具 / 闪电"),
    ("device", "硬件 / 屏幕"),
    ("win_settings", "系统设置"),
    ("commander", "窗口命令"),
    ("calc", "计算器"),
    ("app", "应用程序"),
)

COLOR_KEYS: tuple[tuple[str, str], ...] = (
    ("accent", "主题蓝"),
    ("cyan", "青色"),
    ("teal", "蓝绿"),
    ("purple", "紫色"),
    ("amber", "琥珀黄"),
    ("green", "绿色"),
)


def resolve_icon_color(theme: ThemePalette, color_key: str) -> imgui.ImVec4:
    return {
        "accent": theme.accent,
        "cyan": theme.cyan,
        "teal": theme.teal,
        "purple": theme.purple,
        "amber": theme.amber,
        "green": theme.green,
        "red": theme.red,
    }.get(color_key, theme.accent)


def draw_launcher_icon(
    dl: imgui.ImDrawList,
    x: float,
    y: float,
    size: float,
    icon_key: str,
    color_key: str,
    theme: ThemePalette,
) -> None:
    """Draw a unified squircle icon badge (consistent 1.6px vector stroke)."""
    col_vec = resolve_icon_color(theme, color_key)
    bg_alpha = 0.20 if theme.is_dark else 0.14
    bd_alpha = 0.45 if theme.is_dark else 0.35

    p0 = ImVec2(x, y)
    p1 = ImVec2(x + size, y + size)
    rounding = max(5.0, size * 0.25)
    dl.add_rect_filled(p0, p1, u32(with_alpha(col_vec, bg_alpha)), rounding)
    dl.add_rect(p0, p1, u32(with_alpha(col_vec, bd_alpha)), rounding, 1.0)

    cx = x + size * 0.5
    cy = y + size * 0.5
    r = size * 0.27
    fg = u32(col_vec)
    t = max(1.4, size * 0.058)

    if icon_key == "folder":
        # Folder outline with top-left tab
        pts = [
            ImVec2(cx - r, cy - r * 0.75),
            ImVec2(cx - r * 0.15, cy - r * 0.75),
            ImVec2(cx + r * 0.08, cy - r * 0.42),
            ImVec2(cx + r, cy - r * 0.42),
            ImVec2(cx + r, cy + r * 0.78),
            ImVec2(cx - r, cy + r * 0.78),
            ImVec2(cx - r, cy - r * 0.75),
        ]
        dl.add_polyline(pts, fg, t, 0)

    elif icon_key == "config":
        # Two horizontal sliders
        y1, y2 = cy - r * 0.42, cy + r * 0.42
        dl.add_line(ImVec2(cx - r, y1), ImVec2(cx + r, y1), fg, t)
        dl.add_line(ImVec2(cx - r, y2), ImVec2(cx + r, y2), fg, t)
        dl.add_circle_filled(ImVec2(cx - r * 0.3, y1), t * 1.45, fg, 12)
        dl.add_circle_filled(ImVec2(cx + r * 0.35, y2), t * 1.45, fg, 12)

    elif icon_key == "dev":
        # Terminal prompt >_
        dl.add_polyline(
            [
                ImVec2(cx - r * 0.85, cy - r * 0.52),
                ImVec2(cx - r * 0.18, cy),
                ImVec2(cx - r * 0.85, cy + r * 0.52),
            ],
            fg,
            t,
            0,
        )
        dl.add_line(ImVec2(cx + r * 0.08, cy + r * 0.52), ImVec2(cx + r * 0.88, cy + r * 0.52), fg, t)

    elif icon_key == "tools":
        # Crisp lightning bolt
        pts = [
            ImVec2(cx + r * 0.15, cy - r * 0.92),
            ImVec2(cx - r * 0.68, cy + r * 0.08),
            ImVec2(cx + r * 0.02, cy + r * 0.08),
            ImVec2(cx - r * 0.18, cy + r * 0.92),
            ImVec2(cx + r * 0.68, cy - r * 0.12),
            ImVec2(cx - r * 0.02, cy - r * 0.12),
            ImVec2(cx + r * 0.15, cy - r * 0.92),
        ]
        dl.add_polyline(pts, fg, t, 0)

    elif icon_key == "device":
        # Desktop / handheld screen + stand
        dl.add_rect(ImVec2(cx - r, cy - r * 0.78), ImVec2(cx + r, cy + r * 0.35), fg, 2.0, t)
        dl.add_line(ImVec2(cx, cy + r * 0.35), ImVec2(cx, cy + r * 0.80), fg, t)
        dl.add_line(ImVec2(cx - r * 0.5, cy + r * 0.80), ImVec2(cx + r * 0.5, cy + r * 0.80), fg, t)

    elif icon_key == "calc":
        # + and = grid symbol
        # Plus on top-left
        dl.add_line(ImVec2(cx - r * 0.85, cy - r * 0.38), ImVec2(cx - r * 0.1, cy - r * 0.38), fg, t)
        dl.add_line(ImVec2(cx - r * 0.48, cy - r * 0.75), ImVec2(cx - r * 0.48, cy), fg, t)
        # Equals on bottom-right
        dl.add_line(ImVec2(cx + r * 0.08, cy + r * 0.22), ImVec2(cx + r * 0.85, cy + r * 0.22), fg, t)
        dl.add_line(ImVec2(cx + r * 0.08, cy + r * 0.62), ImVec2(cx + r * 0.85, cy + r * 0.62), fg, t)

    elif icon_key == "commander":
        # Double chevron >>
        for dx in (-r * 0.38, r * 0.22):
            dl.add_polyline(
                [
                    ImVec2(cx + dx - r * 0.35, cy - r * 0.55),
                    ImVec2(cx + dx + r * 0.25, cy),
                    ImVec2(cx + dx - r * 0.35, cy + r * 0.55),
                ],
                fg,
                t,
                0,
            )

    elif icon_key == "win_settings":
        # 2x2 Windows grid
        g = r * 0.16
        dl.add_rect_filled(ImVec2(cx - r * 0.82, cy - r * 0.82), ImVec2(cx - g, cy - g), fg, 1.2)
        dl.add_rect_filled(ImVec2(cx + g, cy - r * 0.82), ImVec2(cx + r * 0.82, cy - g), fg, 1.2)
        dl.add_rect_filled(ImVec2(cx - r * 0.82, cy + g), ImVec2(cx - g, cy + r * 0.82), fg, 1.2)
        dl.add_rect_filled(ImVec2(cx + g, cy + g), ImVec2(cx + r * 0.82, cy + r * 0.82), fg, 1.2)

    else:  # "app"
        # App window frame
        dl.add_rect(ImVec2(cx - r * 0.9, cy - r * 0.78), ImVec2(cx + r * 0.9, cy + r * 0.78), fg, 2.5, t)
        dl.add_line(ImVec2(cx - r * 0.9, cy - r * 0.28), ImVec2(cx + r * 0.9, cy - r * 0.28), fg, t * 0.85)
        dl.add_circle_filled(ImVec2(cx - r * 0.52, cy - r * 0.53), t * 0.7, fg, 8)
