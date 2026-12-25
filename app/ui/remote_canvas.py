"""Interactive vector G20S PRO remote control canvas drawn with ImDrawList."""

from __future__ import annotations

import math
import time
from typing import Callable

from imgui_bundle import imgui
from imgui_kit import FontManager, ThemePalette, blend_vec4, u32, with_alpha

from ..core.keymap import (
    G20S_BY_ID,
    MEDIA_VKS,
    RemoteButtonDef,
    describe_action_spec,
    parse_key,
)
from ..core.toml_config import RemapperProfile


def _effective_action_for_button(
    profile: RemapperProfile,
    btn: RemoteButtonDef,
    rule_index: int | None,
) -> tuple[str, str, bool]:
    """Return (kind, label, is_scene_override) for a G20S button in current scene."""
    if btn.kind == "hardware":
        return ("hardware", "硬件专用键", False)

    if rule_index is not None:
        override = profile.get_action(btn.kind, btn.key_token, rule_index)
        if override is not None:
            k, lbl = describe_action_spec(override)
            return (k, lbl, True)

    global_spec = profile.get_action(btn.kind, btn.key_token, None)
    if global_spec is not None:
        k, lbl = describe_action_spec(global_spec)
        return (k, lbl, False)

    if btn.kind == "consumer":
        return ("none", "未配置 (无动作)", False)

    try:
        vk = parse_key(btn.key_token)
        if vk in MEDIA_VKS:
            k, lbl = describe_action_spec(profile.media_action)
            return (k, f"{lbl} (媒体默认)", False)
    except Exception:
        pass
    k, lbl = describe_action_spec(profile.default_action)
    return (k, f"{lbl} (全局默认)", False)


def _draw_power_icon(dl, cx: float, cy: float, r: float, col: int) -> None:
    # Open ring + top vertical bar
    steps = 16
    a0 = -math.pi * 0.25
    a1 = math.pi * 1.25
    pts = [
        imgui.ImVec2(cx + math.cos(a0 + (a1 - a0) * i / steps) * r,
                     cy + math.sin(a0 + (a1 - a0) * i / steps) * r)
        for i in range(steps + 1)
    ]
    dl.add_polyline(pts, col, max(1.4, r * 0.28), 0)
    dl.add_line(
        imgui.ImVec2(cx, cy - r * 1.15),
        imgui.ImVec2(cx, cy - r * 0.15),
        col,
        max(1.4, r * 0.28),
    )


def _draw_mute_icon(dl, cx: float, cy: float, r: float, col: int) -> None:
    # Speaker body + cross
    x0 = cx - r * 0.9
    dl.add_rect_filled(
        imgui.ImVec2(x0, cy - r * 0.35),
        imgui.ImVec2(x0 + r * 0.45, cy + r * 0.35),
        col,
        1.0,
    )
    dl.add_triangle_filled(
        imgui.ImVec2(x0 + r * 0.35, cy - r * 0.35),
        imgui.ImVec2(x0 + r * 0.95, cy - r * 0.8),
        imgui.ImVec2(x0 + r * 0.95, cy + r * 0.8),
        col,
    )
    dl.add_triangle_filled(
        imgui.ImVec2(x0 + r * 0.35, cy - r * 0.35),
        imgui.ImVec2(x0 + r * 0.35, cy + r * 0.35),
        imgui.ImVec2(x0 + r * 0.95, cy + r * 0.8),
        col,
    )
    t = max(1.3, r * 0.22)
    dl.add_line(imgui.ImVec2(cx + r * 0.25, cy - r * 0.4), imgui.ImVec2(cx + r * 0.9, cy + r * 0.4), col, t)
    dl.add_line(imgui.ImVec2(cx + r * 0.9, cy - r * 0.4), imgui.ImVec2(cx + r * 0.25, cy + r * 0.4), col, t)


def _draw_mouse_icon(dl, cx: float, cy: float, r: float, col: int) -> None:
    w, h = r * 0.72, r * 1.05
    t = max(1.2, r * 0.2)
    dl.add_rect(imgui.ImVec2(cx - w, cy - h), imgui.ImVec2(cx + w, cy + h), col, w, t)
    dl.add_line(imgui.ImVec2(cx, cy - h * 0.55), imgui.ImVec2(cx, cy - h * 0.05), col, t)


def _draw_return_icon(dl, cx: float, cy: float, r: float, col: int) -> None:
    t = max(1.4, r * 0.22)
    dl.add_line(imgui.ImVec2(cx - r * 0.65, cy - r * 0.25), imgui.ImVec2(cx + r * 0.55, cy - r * 0.25), col, t)
    dl.add_line(imgui.ImVec2(cx + r * 0.55, cy - r * 0.25), imgui.ImVec2(cx + r * 0.55, cy + r * 0.45), col, t)
    dl.add_line(imgui.ImVec2(cx + r * 0.55, cy + r * 0.45), imgui.ImVec2(cx - r * 0.15, cy + r * 0.45), col, t)
    # Arrowhead left
    dl.add_triangle_filled(
        imgui.ImVec2(cx - r * 0.95, cy - r * 0.25),
        imgui.ImVec2(cx - r * 0.45, cy - r * 0.65),
        imgui.ImVec2(cx - r * 0.45, cy + r * 0.15),
        col,
    )


def _draw_home_icon(dl, cx: float, cy: float, r: float, col: int) -> None:
    t = max(1.4, r * 0.22)
    roof = [
        imgui.ImVec2(cx - r * 0.85, cy - r * 0.05),
        imgui.ImVec2(cx, cy - r * 0.85),
        imgui.ImVec2(cx + r * 0.85, cy - r * 0.05),
    ]
    dl.add_polyline(roof, col, t, 0)
    dl.add_rect(
        imgui.ImVec2(cx - r * 0.58, cy - r * 0.05),
        imgui.ImVec2(cx + r * 0.58, cy + r * 0.72),
        col,
        1.0,
        t,
    )


def _draw_mic_icon(dl, cx: float, cy: float, r: float, col: int) -> None:
    t = max(1.3, r * 0.22)
    dl.add_rect_filled(
        imgui.ImVec2(cx - r * 0.34, cy - r * 0.85),
        imgui.ImVec2(cx + r * 0.34, cy + r * 0.05),
        col,
        r * 0.34,
    )
    # U-stand arc
    pts = [
        imgui.ImVec2(cx + math.cos(math.pi * i / 10) * r * 0.62,
                     cy - r * 0.05 + math.sin(math.pi * i / 10) * r * 0.58)
        for i in range(11)
    ]
    dl.add_polyline(pts, col, t, 0)
    dl.add_line(imgui.ImVec2(cx, cy + r * 0.53), imgui.ImVec2(cx, cy + r * 0.9), col, t)
    dl.add_line(imgui.ImVec2(cx - r * 0.4, cy + r * 0.9), imgui.ImVec2(cx + r * 0.4, cy + r * 0.9), col, t)


def _draw_media_icon(dl, kind: str, cx: float, cy: float, r: float, col: int) -> None:
    if kind == "prev":
        dl.add_rect_filled(imgui.ImVec2(cx - r * 0.75, cy - r * 0.55), imgui.ImVec2(cx - r * 0.48, cy + r * 0.55), col, 0.5)
        dl.add_triangle_filled(
            imgui.ImVec2(cx - r * 0.42, cy),
            imgui.ImVec2(cx + r * 0.2, cy - r * 0.55),
            imgui.ImVec2(cx + r * 0.2, cy + r * 0.55),
            col,
        )
        dl.add_triangle_filled(
            imgui.ImVec2(cx + r * 0.12, cy),
            imgui.ImVec2(cx + r * 0.75, cy - r * 0.55),
            imgui.ImVec2(cx + r * 0.75, cy + r * 0.55),
            col,
        )
    elif kind == "next":
        dl.add_triangle_filled(
            imgui.ImVec2(cx - r * 0.75, cy - r * 0.55),
            imgui.ImVec2(cx - r * 0.75, cy + r * 0.55),
            imgui.ImVec2(cx - r * 0.12, cy),
            col,
        )
        dl.add_triangle_filled(
            imgui.ImVec2(cx - r * 0.2, cy - r * 0.55),
            imgui.ImVec2(cx - r * 0.2, cy + r * 0.55),
            imgui.ImVec2(cx + r * 0.42, cy),
            col,
        )
        dl.add_rect_filled(imgui.ImVec2(cx + r * 0.48, cy - r * 0.55), imgui.ImVec2(cx + r * 0.75, cy + r * 0.55), col, 0.5)
    else:  # play_pause
        dl.add_triangle_filled(
            imgui.ImVec2(cx - r * 0.75, cy - r * 0.55),
            imgui.ImVec2(cx - r * 0.75, cy + r * 0.55),
            imgui.ImVec2(cx + r * 0.05, cy),
            col,
        )
        dl.add_rect_filled(imgui.ImVec2(cx + r * 0.22, cy - r * 0.55), imgui.ImVec2(cx + r * 0.44, cy + r * 0.55), col, 0.5)
        dl.add_rect_filled(imgui.ImVec2(cx + r * 0.56, cy - r * 0.55), imgui.ImVec2(cx + r * 0.78, cy + r * 0.55), col, 0.5)


def _draw_sun_icon(dl, cx: float, cy: float, r: float, col: int) -> None:
    dl.add_circle(imgui.ImVec2(cx, cy), r * 0.42, col, 14, max(1.2, r * 0.2))
    for i in range(8):
        ang = i * math.pi / 4.0
        dl.add_line(
            imgui.ImVec2(cx + math.cos(ang) * r * 0.62, cy + math.sin(ang) * r * 0.62),
            imgui.ImVec2(cx + math.cos(ang) * r * 0.95, cy + math.sin(ang) * r * 0.95),
            col,
            max(1.1, r * 0.18),
        )


def _draw_arrow_tri(dl, direction: str, cx: float, cy: float, r: float, col: int) -> None:
    if direction == "up":
        dl.add_triangle_filled(imgui.ImVec2(cx, cy - r), imgui.ImVec2(cx - r, cy + r * 0.7), imgui.ImVec2(cx + r, cy + r * 0.7), col)
    elif direction == "down":
        dl.add_triangle_filled(imgui.ImVec2(cx, cy + r), imgui.ImVec2(cx - r, cy - r * 0.7), imgui.ImVec2(cx + r, cy - r * 0.7), col)
    elif direction == "left":
        dl.add_triangle_filled(imgui.ImVec2(cx - r, cy), imgui.ImVec2(cx + r * 0.7, cy - r), imgui.ImVec2(cx + r * 0.7, cy + r), col)
    else:
        dl.add_triangle_filled(imgui.ImVec2(cx + r, cy), imgui.ImVec2(cx - r * 0.7, cy - r), imgui.ImVec2(cx - r * 0.7, cy + r), col)


class G20SRemoteCanvas:
    """Renders an interactive G20S PRO remote control inside an ImGui region."""

    def render(
        self,
        *,
        theme: ThemePalette,
        fonts: FontManager,
        profile: RemapperProfile,
        rule_index: int | None,
        selected_id: str,
        is_remote_mode: bool,
        flash_until: dict[str, float],
        on_select: Callable[[str], None],
    ) -> None:
        avail = imgui.get_content_region_avail()
        origin = imgui.get_cursor_screen_pos()
        dl = imgui.get_window_draw_list()
        mouse = imgui.get_mouse_pos()
        hovered_win = imgui.is_window_hovered()
        clicked_mouse = hovered_win and imgui.is_mouse_clicked(0)
        now = time.perf_counter()

        # Fit remote body (112 x 336 virtual units) centered in available area
        virt_w, virt_h = 112.0, 336.0
        pad = 10.0
        scale = min(
            max(0.75, (avail.x - pad * 2.0) / virt_w),
            max(0.75, (avail.y - pad * 2.0 - 22.0) / virt_h),
        )
        scale = min(scale, 1.85)
        body_w = virt_w * scale
        body_h = virt_h * scale
        ox = origin.x + max(0.0, (avail.x - body_w) * 0.5)
        oy = origin.y + max(0.0, (avail.y - body_h - 22.0) * 0.5)

        def pt(vx: float, vy: float) -> imgui.ImVec2:
            return imgui.ImVec2(ox + vx * scale, oy + vy * scale)

        # Derive theme-aware colors
        if theme.is_dark:
            body_bg = blend_vec4(theme.window_bg, imgui.ImVec4(0.0, 0.0, 0.0, 1.0), 0.35)
            btn_base = theme.input_bg
            dpad_ring_bg = blend_vec4(theme.input_bg, body_bg, 0.35)
        else:
            body_bg = blend_vec4(theme.card_bg, theme.border, 0.28)
            btn_base = theme.card_bg
            dpad_ring_bg = blend_vec4(theme.card_bg, theme.border, 0.14)

        col_shadow = u32(with_alpha(imgui.ImVec4(0.0, 0.0, 0.0, 1.0), 0.28 if theme.is_dark else 0.12))
        col_body_bg = u32(body_bg)
        col_body_border = u32(theme.accent if is_remote_mode else theme.border)
        col_border = u32(theme.border)
        col_sel = u32(theme.cyan if theme.is_dark else theme.accent)
        col_hover = u32(theme.accent_hover)
        col_text = u32(theme.text)
        col_muted = u32(theme.text_muted)
        col_on_accent = u32(theme.text_on_accent)
        col_red = u32(theme.red)
        col_teal = u32(theme.teal)
        col_amber = u32(theme.amber)
        col_purple = u32(theme.purple)

        # Remote chassis shadow & body
        dl.add_rect_filled(
            imgui.ImVec2(ox + 3.0, oy + 5.0),
            imgui.ImVec2(ox + body_w + 3.0, oy + body_h + 5.0),
            col_shadow,
            18.0 * scale,
        )
        dl.add_rect_filled(
            imgui.ImVec2(ox, oy),
            imgui.ImVec2(ox + body_w, oy + body_h),
            col_body_bg,
            18.0 * scale,
        )
        dl.add_rect(
            imgui.ImVec2(ox, oy),
            imgui.ImVec2(ox + body_w, oy + body_h),
            col_body_border,
            18.0 * scale,
            2.0 if is_remote_mode else 1.5,
        )

        # Mic pinhole & live mode LED
        dl.add_circle_filled(pt(56.0, 12.0), 2.0 * scale, col_muted, 12)
        led_col = u32(theme.green) if is_remote_mode else u32(with_alpha(theme.text_muted, 0.35))
        dl.add_circle_filled(pt(56.0, 21.0), 3.2 * scale, led_col, 14)

        hovered_btn: RemoteButtonDef | None = None
        hovered_info: tuple[str, str, bool] | None = None

        def button_colors(btn_id: str, base_vec: imgui.ImVec4 | None = None) -> tuple[int, int, float, int, tuple[str, str, bool]]:
            btn = G20S_BY_ID[btn_id]
            eff = _effective_action_for_button(profile, btn, rule_index)
            kind, _, is_override = eff
            flashing = bool(btn.key_token and now < flash_until.get(btn.key_token, 0.0))
            is_sel = selected_id == btn_id

            bv = base_vec if base_vec is not None else btn_base
            if flashing:
                fill = u32(theme.accent)
                fg = col_on_accent
            elif kind in ("key", "macro", "python", "show_window", "launch"):
                tint = theme.teal if is_override else theme.accent
                fill = u32(blend_vec4(bv, tint, 0.32 if theme.is_dark else 0.22))
                fg = col_text
            elif kind == "none":
                fill = u32(blend_vec4(bv, theme.red, 0.14))
                fg = col_muted
            elif kind == "hardware":
                fill = u32(blend_vec4(bv, body_bg, 0.35))
                fg = col_muted
            else:
                fill = u32(bv)
                fg = col_text

            b_col = col_sel if is_sel else (u32(theme.teal) if is_override else col_border)
            b_thick = 2.2 if is_sel else (1.5 if is_override else 1.1)
            return fill, b_col, b_thick, fg, eff

        def draw_circle_btn(
            btn_id: str,
            vx: float,
            vy: float,
            vr: float,
            *,
            label: str = "",
            icon: str = "",
            icon_col: int | None = None,
            base_vec: imgui.ImVec4 | None = None,
        ) -> None:
            nonlocal hovered_btn, hovered_info
            c = pt(vx, vy)
            r = vr * scale
            dist = math.hypot(mouse.x - c.x, mouse.y - c.y)
            is_hov = hovered_win and dist <= r
            fill, b_col, b_thick, fg, eff = button_colors(btn_id, base_vec)
            if is_hov:
                b_col = col_hover
                b_thick = max(b_thick, 1.8)
                hovered_btn = G20S_BY_ID[btn_id]
                hovered_info = eff
                if clicked_mouse:
                    on_select(btn_id)

            dl.add_circle_filled(c, r, fill, 28)
            dl.add_circle(c, r, b_col, 28, b_thick)

            # Small dot indicator for custom or blocked state
            kind, _, is_ov = eff
            if kind in ("key", "macro", "python", "show_window", "launch"):
                dl.add_circle_filled(imgui.ImVec2(c.x + r * 0.65, c.y - r * 0.65), 2.3 * scale, u32(theme.teal if is_ov else theme.accent), 10)
            elif kind == "none" and btn_id != "power" and btn_id != "mouse":
                dl.add_circle_filled(imgui.ImVec2(c.x + r * 0.65, c.y - r * 0.65), 2.0 * scale, u32(with_alpha(theme.red, 0.75)), 10)

            ic = icon_col if icon_col is not None else fg
            if icon == "power":
                _draw_power_icon(dl, c.x, c.y, r * 0.48, col_red)
            elif icon == "mute":
                _draw_mute_icon(dl, c.x, c.y, r * 0.52, ic)
            elif icon == "mouse":
                _draw_mouse_icon(dl, c.x, c.y, r * 0.48, col_teal)
            elif icon == "mic":
                _draw_mic_icon(dl, c.x, c.y, r * 0.48, col_purple if eff[0] != "none" else fg)
            elif icon in ("prev", "play_pause", "next"):
                _draw_media_icon(dl, icon, c.x, c.y, r * 0.52, ic)
            elif label:
                fsize = max(9.5, min(13.0, r * 0.85))
                with fonts.use_ui(fsize):
                    ts = imgui.calc_text_size(label)
                    dl.add_text(imgui.ImVec2(c.x - ts.x * 0.5, c.y - ts.y * 0.5), ic, label)

        def draw_rect_btn(
            btn_id: str,
            vx: float,
            vy: float,
            vw: float,
            vh: float,
            *,
            rounding: float = 5.0,
            label: str = "",
            icon: str = "",
            label_col: int | None = None,
        ) -> None:
            nonlocal hovered_btn, hovered_info
            p0 = pt(vx, vy)
            p1 = pt(vx + vw, vy + vh)
            is_hov = hovered_win and (p0.x <= mouse.x <= p1.x) and (p0.y <= mouse.y <= p1.y)
            fill, b_col, b_thick, fg, eff = button_colors(btn_id)
            if is_hov:
                b_col = col_hover
                b_thick = max(b_thick, 1.8)
                hovered_btn = G20S_BY_ID[btn_id]
                hovered_info = eff
                if clicked_mouse:
                    on_select(btn_id)

            dl.add_rect_filled(p0, p1, fill, rounding * scale)
            dl.add_rect(p0, p1, b_col, rounding * scale, b_thick)

            kind, _, is_ov = eff
            if kind in ("key", "macro", "python", "show_window", "launch"):
                dl.add_circle_filled(imgui.ImVec2(p1.x - 3.5 * scale, p0.y + 3.5 * scale), 2.1 * scale, u32(theme.teal if is_ov else theme.accent), 10)
            elif kind == "none":
                dl.add_circle_filled(imgui.ImVec2(p1.x - 3.5 * scale, p0.y + 3.5 * scale), 1.9 * scale, u32(with_alpha(theme.red, 0.75)), 10)

            cx = (p0.x + p1.x) * 0.5
            cy = (p0.y + p1.y) * 0.5
            ic = label_col if label_col is not None else fg
            if icon == "return":
                _draw_return_icon(dl, cx, cy, min(vw, vh) * scale * 0.36, ic)
            elif icon == "home":
                _draw_home_icon(dl, cx, cy, min(vw, vh) * scale * 0.38, ic)
            elif icon == "sun":
                _draw_sun_icon(dl, cx, cy, min(vw, vh) * scale * 0.36, col_teal)
            elif label:
                fsize = max(9.5, min(13.0, vh * scale * 0.62))
                with fonts.use_ui(fsize):
                    ts = imgui.calc_text_size(label)
                    dl.add_text(imgui.ImVec2(cx - ts.x * 0.5, cy - ts.y * 0.5), ic, label)

        # Row 1: Power & Mute
        draw_circle_btn("power", 26.0, 22.0, 10.5, icon="power")
        draw_circle_btn("mute", 86.0, 22.0, 10.5, icon="mute")

        # Row 2: Pg+ / Mouse / Pg-
        draw_circle_btn("pageup", 26.0, 49.0, 10.5, label="Pg+")
        draw_circle_btn("mouse", 56.0, 49.0, 10.5, icon="mouse")
        draw_circle_btn("pagedown", 86.0, 49.0, 10.5, label="Pg-")

        # D-Pad Ring (4 independent clickable sectors) + Center OK
        dc = pt(56.0, 101.0)
        r_outer = 35.5 * scale
        r_inner = 16.0 * scale
        dl.add_circle_filled(dc, r_outer, u32(dpad_ring_bg), 40)
        dl.add_circle(dc, r_outer, col_border, 40, 1.3)

        # Hit test D-Pad ring sectors
        dx = mouse.x - dc.x
        dy = mouse.y - dc.y
        ddist = math.hypot(dx, dy)
        dpad_hov_id: str | None = None
        if hovered_win and r_inner < ddist <= r_outer:
            ang = math.atan2(dy, dx)
            if -math.pi * 0.75 <= ang < -math.pi * 0.25:
                dpad_hov_id = "up"
            elif math.pi * 0.25 <= ang < math.pi * 0.75:
                dpad_hov_id = "down"
            elif abs(ang) >= math.pi * 0.75:
                dpad_hov_id = "left"
            else:
                dpad_hov_id = "right"

        # Subtle diagonal dividers on D-Pad
        for a in (math.pi * 0.25, math.pi * 0.75, -math.pi * 0.75, -math.pi * 0.25):
            dl.add_line(
                imgui.ImVec2(dc.x + math.cos(a) * r_inner, dc.y + math.sin(a) * r_inner),
                imgui.ImVec2(dc.x + math.cos(a) * r_outer, dc.y + math.sin(a) * r_outer),
                u32(with_alpha(theme.border, 0.55)),
                1.0,
            )

        dpad_positions = {
            "up": (56.0, 75.5),
            "down": (56.0, 126.5),
            "left": (30.5, 101.0),
            "right": (81.5, 101.0),
        }
        for did, (vx, vy) in dpad_positions.items():
            sc = pt(vx, vy)
            fill, b_col, b_thick, fg, eff = button_colors(did, dpad_ring_bg)
            is_hov = dpad_hov_id == did
            if is_hov:
                hovered_btn = G20S_BY_ID[did]
                hovered_info = eff
                if clicked_mouse:
                    on_select(did)
            if selected_id == did or is_hov or eff[0] in ("key", "macro", "python", "show_window", "launch") or (now < flash_until.get(did, 0.0)):
                dl.add_circle_filled(sc, 8.8 * scale, fill, 20)
                dl.add_circle(sc, 8.8 * scale, col_hover if is_hov else b_col, 20, max(1.4, b_thick))
            _draw_arrow_tri(dl, did, sc.x, sc.y, 3.8 * scale, fg)

        # Center OK button
        draw_circle_btn("ok", 56.0, 101.0, 15.0, label="OK", icon_col=col_teal)

        # Row 4: Return & Home
        draw_rect_btn("browser_back", 16.0, 143.0, 34.0, 19.0, rounding=6.0, icon="return")
        draw_rect_btn("browser_home", 62.0, 143.0, 34.0, 19.0, rounding=6.0, icon="home")

        # Row 5: V- / MIC / V+
        draw_circle_btn("volume_down", 26.0, 179.0, 10.5, label="V-")
        draw_circle_btn("voice", 56.0, 179.0, 11.5, icon="mic")
        draw_circle_btn("volume_up", 86.0, 179.0, 10.5, label="V+")

        # Row 6: Media Prev / Play-Pause / Next
        draw_circle_btn("media_prev", 26.0, 207.0, 10.0, icon="prev")
        draw_circle_btn("media_play_pause", 56.0, 207.0, 10.0, icon="play_pause")
        draw_circle_btn("media_next", 86.0, 207.0, 10.0, icon="next")

        # Rows 7-9: Numpad 1-9
        for idx, num in enumerate("123456789"):
            col = idx % 3
            row = idx // 3
            draw_rect_btn(num, 15.0 + col * 29.0, 226.0 + row * 22.5, 24.0, 17.5, rounding=4.5, label=num)

        # Row 10: DEL / 0 / Menu
        draw_rect_btn("backspace", 15.0, 293.5, 24.0, 17.5, rounding=4.5, label="DEL", label_col=col_amber)
        draw_rect_btn("0", 44.0, 293.5, 24.0, 17.5, rounding=4.5, label="0")
        draw_rect_btn("appkey", 73.0, 293.5, 24.0, 17.5, rounding=4.5, icon="sun")

        # Bottom label
        with fonts.use_ui(max(9.0, 9.5 * scale)):
            brand = "G20S PRO"
            bsz = imgui.calc_text_size(brand)
            dl.add_text(imgui.ImVec2(ox + (body_w - bsz.x) * 0.5, oy + 318.0 * scale), col_muted, brand)

        # Reserve layout space so ImGui knows bounds
        imgui.dummy(imgui.ImVec2(max(1.0, avail.x), max(1.0, body_h + 10.0)))

        # Compact legend under remote
        with fonts.use_ui(max(11.0, fonts.ui_size * 0.85)):
            legend = "点击任意键配置 · 蓝/青点=已自定义 · 红点=已屏蔽"
            lsz = imgui.calc_text_size(legend)
            lx = origin.x + max(0.0, (avail.x - lsz.x) * 0.5)
            dl.add_text(imgui.ImVec2(lx, oy + body_h + 7.0), col_muted, legend)

        # Hover tooltip
        if hovered_btn is not None and hovered_info is not None:
            _, eff_label, is_ov = hovered_info
            imgui.begin_tooltip()
            imgui.text(hovered_btn.display_name)
            imgui.separator()
            scope_note = "（本场景专属）" if is_ov else ""
            imgui.text_colored(theme.accent if is_ov else theme.text, f"当前动作：{eff_label}{scope_note}")
            if hovered_btn.note:
                imgui.text_colored(theme.text_muted, hovered_btn.note)
            imgui.end_tooltip()
