"""Crisp vector-icon toolbar buttons for Screenshot Studio (select, vector editor, OCR)."""

from __future__ import annotations

import math

from imgui_bundle import ImVec2, imgui
from imgui_kit import ThemePalette, u32, with_alpha


def draw_shot_icon(dl: imgui.ImDrawList, kind: str, cx: float, cy: float, col: int) -> None:
    """Draw a crisp ~14x14 vector icon centered at ``(cx, cy)``."""
    r = 6.0
    if kind == "uia":
        # Window frame + inner hierarchy nodes
        dl.add_rect(ImVec2(cx - 6.5, cy - 5.5), ImVec2(cx + 6.5, cy + 5.5), col, 1.8, 1.4)
        dl.add_line(ImVec2(cx - 6.5, cy - 2.2), ImVec2(cx + 6.5, cy - 2.2), col, 1.2)
        dl.add_rect(ImVec2(cx - 4.2, cy - 0.3), ImVec2(cx - 0.5, cy + 3.4), col, 0.8, 1.2)
        dl.add_rect(ImVec2(cx + 1.0, cy - 0.3), ImVec2(cx + 4.4, cy + 3.4), col, 0.8, 1.2)
    elif kind == "cv":
        # Magic wand / auto-detect sparkle + corner frame
        dl.add_line(ImVec2(cx - 5.5, cy + 5.5), ImVec2(cx + 1.8, cy - 1.8), col, 1.7)
        # 4-point sparkle at top-right
        sx, sy = cx + 3.2, cy - 3.2
        dl.add_line(ImVec2(sx, sy - 3.6), ImVec2(sx, sy + 3.6), col, 1.4)
        dl.add_line(ImVec2(sx - 3.6, sy), ImVec2(sx + 3.6, sy), col, 1.4)
        dl.add_circle_filled(ImVec2(cx - 3.2, cy - 3.2), 1.1, col, 8)
    elif kind == "manual":
        # Dashed marquee / crosshair
        L = 3.2
        dl.add_line(ImVec2(cx - r, cy - r), ImVec2(cx - r + L, cy - r), col, 1.5)
        dl.add_line(ImVec2(cx - r, cy - r), ImVec2(cx - r, cy - r + L), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy - r), ImVec2(cx + r - L, cy - r), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy - r), ImVec2(cx + r, cy - r + L), col, 1.5)
        dl.add_line(ImVec2(cx - r, cy + r), ImVec2(cx - r + L, cy + r), col, 1.5)
        dl.add_line(ImVec2(cx - r, cy + r), ImVec2(cx - r, cy + r - L), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy + r), ImVec2(cx + r - L, cy + r), col, 1.5)
        dl.add_line(ImVec2(cx + r, cy + r), ImVec2(cx + r, cy + r - L), col, 1.5)
        dl.add_line(ImVec2(cx - 2.4, cy), ImVec2(cx + 2.4, cy), col, 1.2)
        dl.add_line(ImVec2(cx, cy - 2.4), ImVec2(cx, cy + 2.4), col, 1.2)
    elif kind == "multi":
        # Overlapping selection squares + plus
        dl.add_rect(ImVec2(cx - 6.0, cy - 5.5), ImVec2(cx + 1.5, cy + 1.5), col, 1.2, 1.4)
        dl.add_rect(ImVec2(cx - 1.5, cy - 1.5), ImVec2(cx + 6.0, cy + 5.5), col, 1.2, 1.4)
    elif kind == "fullscreen":
        # Outward corner arrows
        dl.add_rect(ImVec2(cx - 6.2, cy - 5.0), ImVec2(cx + 6.2, cy + 5.0), col, 1.5, 1.4)
        dl.add_rect_filled(ImVec2(cx - 3.6, cy - 2.6), ImVec2(cx + 3.6, cy + 2.6), col, 0.8)
    elif kind == "clear":
        # Clean X inside subtle circle/frame
        dl.add_line(ImVec2(cx - 4.5, cy - 4.5), ImVec2(cx + 4.5, cy + 4.5), col, 1.7)
        dl.add_line(ImVec2(cx + 4.5, cy - 4.5), ImVec2(cx - 4.5, cy + 4.5), col, 1.7)
    elif kind == "back":
        # Left arrow
        dl.add_line(ImVec2(cx + 5.5, cy), ImVec2(cx - 5.0, cy), col, 1.7)
        dl.add_line(ImVec2(cx - 5.0, cy), ImVec2(cx - 0.5, cy - 4.5), col, 1.7)
        dl.add_line(ImVec2(cx - 5.0, cy), ImVec2(cx - 0.5, cy + 4.5), col, 1.7)
    elif kind == "select":
        # Pointer cursor arrow
        pts = [
            ImVec2(cx - 3.5, cy - 6.2),
            ImVec2(cx - 3.5, cy + 4.8),
            ImVec2(cx - 0.6, cy + 2.2),
            ImVec2(cx + 2.2, cy + 6.0),
            ImVec2(cx + 3.8, cy + 5.0),
            ImVec2(cx + 1.0, cy + 1.2),
            ImVec2(cx + 4.8, cy + 1.0),
        ]
        for a, b in zip(pts, pts[1:] + [pts[0]]):
            dl.add_line(a, b, col, 1.4)
    elif kind == "rect":
        dl.add_rect(ImVec2(cx - 6.0, cy - 4.6), ImVec2(cx + 6.0, cy + 4.6), col, 1.2, 1.7)
    elif kind == "ellipse":
        segs = 24
        pts = [
            ImVec2(cx + 6.2 * math.cos(2.0 * math.pi * i / segs), cy + 4.6 * math.sin(2.0 * math.pi * i / segs))
            for i in range(segs + 1)
        ]
        for a, b in zip(pts, pts[1:]):
            dl.add_line(a, b, col, 1.6)
    elif kind == "arrow":
        # Diagonal arrow bottom-left -> top-right
        p0 = ImVec2(cx - 5.5, cy + 5.5)
        p1 = ImVec2(cx + 5.2, cy - 5.2)
        dl.add_line(p0, p1, col, 1.7)
        dl.add_triangle_filled(
            ImVec2(cx + 6.0, cy - 6.0),
            ImVec2(cx + 0.4, cy - 5.6),
            ImVec2(cx + 5.6, cy - 0.4),
            col,
        )
    elif kind == "pen":
        # Freehand wave / pencil stroke
        pts = [
            ImVec2(cx - 6.0, cy + 3.5),
            ImVec2(cx - 2.5, cy - 3.5),
            ImVec2(cx + 1.5, cy + 3.0),
            ImVec2(cx + 6.0, cy - 3.5),
        ]
        for a, b in zip(pts, pts[1:]):
            dl.add_line(a, b, col, 1.8)
    elif kind == "mosaic":
        # 3x3 checkerboard grid
        sz = 3.8
        ox, oy = cx - sz * 1.5, cy - sz * 1.5
        for gy in range(3):
            for gx in range(3):
                if (gx + gy) % 2 == 0:
                    dl.add_rect_filled(
                        ImVec2(ox + gx * sz, oy + gy * sz),
                        ImVec2(ox + (gx + 1) * sz, oy + (gy + 1) * sz),
                        col,
                    )
        dl.add_rect(ImVec2(ox, oy), ImVec2(ox + sz * 3, oy + sz * 3), col, 0.8, 1.0)
    elif kind == "text":
        # Crisp serif 'T'
        dl.add_line(ImVec2(cx - 5.2, cy - 5.2), ImVec2(cx + 5.2, cy - 5.2), col, 1.9)
        dl.add_line(ImVec2(cx, cy - 5.2), ImVec2(cx, cy + 5.6), col, 1.9)
        dl.add_line(ImVec2(cx - 2.5, cy + 5.6), ImVec2(cx + 2.5, cy + 5.6), col, 1.5)
    elif kind == "undo":
        # Curved back arrow
        dl.add_line(ImVec2(cx - 5.0, cy - 1.5), ImVec2(cx + 2.2, cy - 1.5), col, 1.6)
        dl.add_line(ImVec2(cx + 2.2, cy - 1.5), ImVec2(cx + 5.2, cy + 1.5), col, 1.6)
        dl.add_line(ImVec2(cx + 5.2, cy + 1.5), ImVec2(cx + 2.2, cy + 4.8), col, 1.6)
        dl.add_line(ImVec2(cx + 2.2, cy + 4.8), ImVec2(cx - 2.5, cy + 4.8), col, 1.6)
        dl.add_line(ImVec2(cx - 5.0, cy - 1.5), ImVec2(cx - 1.8, cy - 4.8), col, 1.6)
        dl.add_line(ImVec2(cx - 5.0, cy - 1.5), ImVec2(cx - 1.8, cy + 1.8), col, 1.6)
    elif kind == "redo":
        # Mirrored curved forward arrow
        dl.add_line(ImVec2(cx + 5.0, cy - 1.5), ImVec2(cx - 2.2, cy - 1.5), col, 1.6)
        dl.add_line(ImVec2(cx - 2.2, cy - 1.5), ImVec2(cx - 5.2, cy + 1.5), col, 1.6)
        dl.add_line(ImVec2(cx - 5.2, cy + 1.5), ImVec2(cx - 2.2, cy + 4.8), col, 1.6)
        dl.add_line(ImVec2(cx - 2.2, cy + 4.8), ImVec2(cx + 2.5, cy + 4.8), col, 1.6)
        dl.add_line(ImVec2(cx + 5.0, cy - 1.5), ImVec2(cx + 1.8, cy - 4.8), col, 1.6)
        dl.add_line(ImVec2(cx + 5.0, cy - 1.5), ImVec2(cx + 1.8, cy + 1.8), col, 1.6)
    elif kind == "trash":
        # Trash can
        dl.add_line(ImVec2(cx - 5.2, cy - 3.6), ImVec2(cx + 5.2, cy - 3.6), col, 1.5)
        dl.add_line(ImVec2(cx - 2.0, cy - 5.6), ImVec2(cx + 2.0, cy - 5.6), col, 1.5)
        dl.add_rect(ImVec2(cx - 4.0, cy - 3.6), ImVec2(cx + 4.0, cy + 5.6), col, 1.0, 1.4)
        dl.add_line(ImVec2(cx - 1.5, cy - 1.2), ImVec2(cx - 1.5, cy + 3.4), col, 1.2)
        dl.add_line(ImVec2(cx + 1.5, cy - 1.2), ImVec2(cx + 1.5, cy + 3.4), col, 1.2)
    elif kind == "rerun":
        # Circular refresh arrow
        segs = 18
        pts = [
            ImVec2(
                cx + 5.2 * math.cos(math.radians(a)),
                cy + 5.2 * math.sin(math.radians(a)),
            )
            for a in range(-60, 250, 18)
        ]
        for a, b in zip(pts, pts[1:]):
            dl.add_line(a, b, col, 1.6)
        dl.add_triangle_filled(
            ImVec2(cx + 5.8, cy - 4.8),
            ImVec2(cx + 1.2, cy - 4.6),
            ImVec2(cx + 4.8, cy - 0.6),
            col,
        )
    elif kind == "copy":
        # Two overlapping document sheets
        dl.add_rect(ImVec2(cx - 5.0, cy - 5.5), ImVec2(cx + 1.8, cy + 2.2), col, 1.2, 1.3)
        dl.add_rect(ImVec2(cx - 1.8, cy - 2.2), ImVec2(cx + 5.0, cy + 5.5), col, 1.2, 1.4)
    elif kind == "edit_text":
        # Small T + pencil slash
        dl.add_line(ImVec2(cx - 5.5, cy - 4.8), ImVec2(cx + 1.5, cy - 4.8), col, 1.6)
        dl.add_line(ImVec2(cx - 2.0, cy - 4.8), ImVec2(cx - 2.0, cy + 4.8), col, 1.6)
        dl.add_line(ImVec2(cx + 1.5, cy + 5.0), ImVec2(cx + 5.8, cy - 1.5), col, 1.6)
    elif kind == "merge_bbox":
        # Outer bounding box enclosing two inner rects
        dl.add_rect(ImVec2(cx - 6.5, cy - 5.5), ImVec2(cx + 6.5, cy + 5.5), col, 1.5, 1.3)
        dl.add_rect_filled(ImVec2(cx - 4.5, cy - 3.5), ImVec2(cx - 0.5, cy - 0.2), col, 0.8)
        dl.add_rect_filled(ImVec2(cx + 0.5, cy + 0.2), ImVec2(cx + 4.5, cy + 3.5), col, 0.8)
    elif kind == "merge_v":
        # Vertical stack of two horizontal rects
        dl.add_rect_filled(ImVec2(cx - 5.2, cy - 5.8), ImVec2(cx + 5.2, cy - 1.0), col, 1.0)
        dl.add_rect_filled(ImVec2(cx - 5.2, cy + 1.0), ImVec2(cx + 5.2, cy + 5.8), col, 1.0)
    elif kind == "merge_h":
        # Horizontal row of two vertical rects
        dl.add_rect_filled(ImVec2(cx - 5.8, cy - 5.0), ImVec2(cx - 1.0, cy + 5.0), col, 1.0)
        dl.add_rect_filled(ImVec2(cx + 1.0, cy - 5.0), ImVec2(cx + 5.8, cy + 5.0), col, 1.0)
    elif kind == "merge_pack":
        # Balanced 2D bento/grid packing of 3 assorted rects
        dl.add_rect_filled(ImVec2(cx - 6.0, cy - 5.5), ImVec2(cx - 0.6, cy + 5.5), col, 1.0)
        dl.add_rect_filled(ImVec2(cx + 1.0, cy - 5.5), ImVec2(cx + 6.0, cy - 0.8), col, 1.0)
        dl.add_rect_filled(ImVec2(cx + 1.0, cy + 0.8), ImVec2(cx + 6.0, cy + 5.5), col, 1.0)


def shot_icon_button(
    btn_id: str,
    icon: str,
    theme: ThemePalette,
    *,
    active: bool = False,
    tone: str = "accent",
    disabled: bool = False,
    badge: str = "",
    label: str = "",
    tooltip: str = "",
    height: float = 26.0,
) -> bool:
    """Render a crisp vector-icon toolbar button with optional shortcut badge/label."""
    dl = imgui.get_window_draw_list()
    if label:
        w = 24.0 + imgui.calc_text_size(label).x + 8.0
    elif badge:
        w = 34.0
    else:
        w = 28.0

    p0 = imgui.get_cursor_screen_pos()
    p1 = ImVec2(p0.x + w, p0.y + height)

    if disabled:
        imgui.begin_disabled(True)
    clicked = imgui.invisible_button(btn_id, ImVec2(w, height))
    if disabled:
        imgui.end_disabled()

    hovered = imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled)
    accent_col = theme.teal if tone == "teal" else theme.accent

    if disabled:
        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.03)), 5.0)
        fg = u32(with_alpha(theme.text_muted, 0.45))
    elif active:
        bg = with_alpha(accent_col, 0.26 if theme.is_dark else 0.18)
        dl.add_rect_filled(p0, p1, u32(bg), 5.0)
        dl.add_rect(p0, p1, u32(with_alpha(accent_col, 0.65)), 5.0, 1.1)
        fg = u32(accent_col)
    elif hovered:
        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.10)), 5.0)
        fg = u32(theme.text)
    else:
        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.04)), 5.0)
        fg = u32(theme.text_muted)

    cy = p0.y + height * 0.5
    if label:
        draw_shot_icon(dl, icon, p0.x + 13.0, cy, fg)
        ty = p0.y + (height - imgui.get_text_line_height()) * 0.5
        txt_col = u32(theme.text) if not disabled else fg
        dl.add_text(ImVec2(p0.x + 24.0, ty), txt_col, label)
    elif badge:
        draw_shot_icon(dl, icon, p0.x + 12.0, cy, fg)
        # Tiny subtle shortcut badge at bottom-right
        fnt = imgui.get_font()
        dl.add_text(
            fnt,
            max(9.0, imgui.get_font_size() * 0.72),
            ImVec2(p0.x + 22.0, p0.y + height - 13.0),
            fg,
            badge,
        )
    else:
        draw_shot_icon(dl, icon, p0.x + w * 0.5, cy, fg)

    if hovered and tooltip:
        imgui.set_tooltip(tooltip)
    return (not disabled) and clicked


def shot_toolbar_sep(theme: ThemePalette, height: float = 20.0) -> None:
    """Draw a subtle vertical separator bar inside a horizontal icon toolbar."""
    imgui.same_line(0.0, 6.0)
    p = imgui.get_cursor_screen_pos()
    dl = imgui.get_window_draw_list()
    y0 = p.y + 3.0
    dl.add_line(ImVec2(p.x + 1.0, y0), ImVec2(p.x + 1.0, y0 + height), u32(with_alpha(theme.text_muted, 0.30)), 1.0)
    imgui.dummy(ImVec2(3.0, height + 6.0))
    imgui.same_line(0.0, 6.0)
