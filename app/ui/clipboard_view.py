"""Docked side-panel Clipboard Manager overlay (Ditto-style, with ; group jump & multi-select merge)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, ImVec4, imgui
from imgui_kit import (
    FontManager,
    GLTexture,
    ThemePalette,
    accent_button,
    contrast_text,
    copy_text,
    hex_to_vec4,
    trim_label,
    u32,
    with_alpha,
)

from ..clipboard.config import ClipGroup, ClipboardStyleConfig
from ..clipboard.engine import ClipSearchResult, ClipboardEngine, format_relative_time
from ..clipboard.store import HistoryEntry
from .launcher_icons import draw_launcher_icon, resolve_icon_color

_CIRCLED_NUMS = ("①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩")


def _draw_gear_icon(
    dl: imgui.ImDrawList,
    cx: float,
    cy: float,
    size: float,
    col: int,
) -> None:
    """Draw a crisp 8-tooth vector settings gear icon."""
    import math
    r_inner = size * 0.21
    r_ring = size * 0.36
    r_tip = size * 0.50
    t = max(1.4, size * 0.11)
    dl.add_circle(ImVec2(cx, cy), r_ring, col, 20, t)
    dl.add_circle(ImVec2(cx, cy), r_inner, col, 16, max(1.2, t * 0.78))
    for k in range(8):
        ang = k * (math.pi / 4.0)
        ca, sa = math.cos(ang), math.sin(ang)
        dl.add_line(
            ImVec2(cx + ca * (r_ring + t * 0.2), cy + sa * (r_ring + t * 0.2)),
            ImVec2(cx + ca * r_tip, cy + sa * r_tip),
            col,
            max(1.8, t * 1.15),
        )


def _draw_pin_icon(
    dl: imgui.ImDrawList,
    cx: float,
    cy: float,
    size: float,
    col: int,
    pinned: bool,
) -> None:
    """Draw a crisp vector pushpin icon (upright filled when pinned, tilted 45° when unpinned)."""
    r = size * 0.44
    t = max(1.4, size * 0.09)
    if pinned:
        # Upright solid pushpin pointing straight down
        dl.add_rect_filled(ImVec2(cx - r * 0.55, cy - r * 0.92), ImVec2(cx + r * 0.55, cy - r * 0.52), col, 1.5)
        dl.add_quad_filled(
            ImVec2(cx - r * 0.36, cy - r * 0.52),
            ImVec2(cx + r * 0.36, cy - r * 0.52),
            ImVec2(cx + r * 0.72, cy + r * 0.14),
            ImVec2(cx - r * 0.72, cy + r * 0.14),
            col,
        )
        dl.add_line(ImVec2(cx, cy + r * 0.12), ImVec2(cx, cy + r * 0.96), col, t * 1.15)
    else:
        # Tilted 45° pushpin (top-right head -> bottom-left needle)
        import math
        c, s = math.cos(math.pi / 4.0), math.sin(math.pi / 4.0)

        def rot(dx: float, dy: float) -> ImVec2:
            return ImVec2(cx + dx * c - dy * s, cy + dx * s + dy * c)

        dl.add_line(rot(-r * 0.52, -r * 0.85), rot(r * 0.52, -r * 0.85), col, t * 1.15)
        dl.add_line(rot(-r * 0.34, -r * 0.85), rot(-r * 0.56, r * 0.12), col, t)
        dl.add_line(rot(r * 0.34, -r * 0.85), rot(r * 0.56, r * 0.12), col, t)
        dl.add_line(rot(-r * 0.74, r * 0.14), rot(r * 0.74, r * 0.14), col, t * 1.15)
        dl.add_line(rot(0.0, r * 0.14), rot(0.0, r * 0.96), col, t * 1.15)


def resolve_style_color(hex_str: str, fallback: ImVec4) -> ImVec4:
    """Parse '#RRGGBB' (or '#RRGGBBAA') into ImVec4, falling back to theme color if empty/invalid."""
    s = (hex_str or "").strip()
    if not s:
        return fallback
    try:
        if not s.startswith("#"):
            s = "#" + s
        if len(s) in (7, 9):
            return hex_to_vec4(s)
    except Exception:
        pass
    return fallback


def _calc_w(text: str) -> float:
    return float(imgui.calc_text_size(text, False).x)


def _trim_exact(text: str, max_w: float) -> str:
    if max_w <= 8.0 or _calc_w(text) <= max_w:
        return text
    lo, hi = 1, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _calc_w(text[:mid] + "…") <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def _wrap_body_lines(raw_lines: list[str], max_w: float, max_lines: int, *, wrap: bool) -> list[str]:
    """Wrap or truncate body lines within ``max_w`` pixels up to ``max_lines`` visual lines.

    Must be called while the target body font/size is active.
    """
    if not raw_lines:
        return [""]
    if not wrap or max_w <= 24.0:
        out = [_trim_exact(ln, max_w) for ln in raw_lines[:max_lines]]
        if len(raw_lines) > max_lines and out and not out[-1].endswith("…"):
            out[-1] = _trim_exact(out[-1] + " …", max_w)
        return out or [""]

    out: list[str] = []
    for r_idx, raw_ln in enumerate(raw_lines):
        if len(out) >= max_lines:
            break
        if not raw_ln:
            out.append("")
            continue
        rem = raw_ln
        while rem and len(out) < max_lines:
            has_more_after = (r_idx < len(raw_lines) - 1)
            is_last_slot = (len(out) == max_lines - 1)
            if _calc_w(rem) <= max_w:
                if is_last_slot and has_more_after:
                    out.append(_trim_exact(rem + " …", max_w))
                else:
                    out.append(rem)
                rem = ""
                break
            if is_last_slot:
                out.append(_trim_exact(rem, max_w))
                rem = ""
                break
            # Find longest prefix that fits in max_w
            lo, hi = 1, len(rem)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if _calc_w(rem[:mid]) <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            out.append(rem[:lo])
            rem = rem[lo:]
    return out or [""]


def render_clip_tooltip(
    item: ClipSearchResult,
    *,
    theme: ThemePalette,
    fonts: FontManager,
    style: ClipboardStyleConfig,
    thumb_tex_id: int = 0,
) -> None:
    """Render a wrapped, readable hover tooltip for a clipboard item (text or image)."""
    if item.source == "group_dir":
        return
    is_image = item.kind == "image" and item.source == "history"
    full = item.full_text or ""
    if not is_image and not full.strip():
        return

    vp = imgui.get_main_viewport()
    wrap_w = max(340.0, min(560.0, vp.work_size.x * 0.40))
    limit = int(style.tooltip_max_chars)
    eff_limit = 20000 if limit <= 0 else max(100, limit)
    truncated = len(full) > eff_limit
    shown = full[:eff_limit] if truncated else full

    imgui.begin_tooltip()
    try:
        if is_image and thumb_tex_id > 0:
            iw = max(1, int(getattr(item.payload, "image_w", 0) or 1))
            ih = max(1, int(getattr(item.payload, "image_h", 0) or 1))
            scale = min(320.0 / iw, 220.0 / ih, 1.0)
            imgui.image(imgui.ImTextureRef(thumb_tex_id), ImVec2(iw * scale, ih * scale))
            imgui.text_colored(theme.text_muted, f"{iw}×{ih} · {item.source_label or '图片'}")
        else:
            imgui.push_text_wrap_pos(wrap_w)
            try:
                imgui.text_unformatted(shown)
            finally:
                imgui.pop_text_wrap_pos()
            if truncated:
                imgui.separator()
                imgui.text_colored(
                    theme.text_muted,
                    f"…… 共 {len(full)} 字，已显示前 {eff_limit} 字（剩余 {len(full) - eff_limit} 字）",
                )
    finally:
        imgui.end_tooltip()


def draw_clip_card(
    item: ClipSearchResult,
    *,
    widget_id: str,
    theme: ThemePalette,
    fonts: FontManager,
    style: ClipboardStyleConfig,
    base_font_size: float,
    selected: bool = False,
    multi_pos: int = -1,
    thumb_tex_id: int = 0,
    scroll_to_me: bool = False,
    interactive: bool = True,
) -> tuple[bool, bool, ImVec2, ImVec2]:
    """Render a single unified adaptive-height clipboard card (used by both overlay & style preview).

    Returns ``(clicked, hovered, p0, p1)``.
    """
    dl = imgui.get_window_draw_list()
    p0 = imgui.get_cursor_screen_pos()
    row_w = max(120.0, imgui.get_content_region_avail().x)

    body_sz = float(style.body_font_size) if style.body_font_size >= 10 else max(12.0, base_font_size - 0.5)
    meta_sz = float(style.meta_font_size) if style.meta_font_size >= 9 else max(10.0, body_sz - 3.0)
    line_gap = float(max(0, style.body_line_spacing))

    # Group directory entry (when browsing ";" or "分组 ;")
    if item.source == "group_dir":
        row_h = max(48.0, body_sz * 2.95)
        p1 = ImVec2(p0.x + row_w, p0.y + row_h)
        if selected:
            dl.add_rect_filled(p0, p1, u32(with_alpha(theme.accent, 0.20 if theme.is_dark else 0.13)), 6.0)
            dl.add_rect_filled(ImVec2(p0.x, p0.y + 5.0), ImVec2(p0.x + 3.0, p1.y - 5.0), u32(theme.accent), 2.0)
            if scroll_to_me:
                imgui.set_scroll_here_y(0.5)
        if interactive:
            imgui.invisible_button(widget_id, ImVec2(row_w, row_h))
            clicked = imgui.is_item_clicked(imgui.MouseButton_.left)
            hovered = imgui.is_item_hovered()
        else:
            imgui.dummy(ImVec2(row_w, row_h))
            clicked, hovered = False, False
        if hovered and not selected:
            dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.05)), 6.0)

        icon_sz = min(30.0, max(22.0, body_sz * 1.7))
        ix = p0.x + 10.0
        iy = p0.y + (row_h - icon_sz) * 0.5
        icon_key = getattr(item.payload, "icon", "folder") or "folder"
        draw_launcher_icon(dl, ix, iy, icon_sz, icon_key, item.color_key, theme)

        col_vec = resolve_icon_color(theme, item.color_key)
        with fonts.use_ui(meta_sz):
            blbl = item.badge
            bsz = imgui.calc_text_size(blbl)
            bw, bh = bsz.x + 10.0, bsz.y + 4.0
            bx1 = p1.x - 8.0
            bx0 = bx1 - bw
            by0 = p0.y + (row_h - bh) * 0.5
            dl.add_rect_filled(ImVec2(bx0, by0), ImVec2(bx1, by0 + bh), u32(with_alpha(col_vec, 0.16)), 4.0)
            dl.add_text(ImVec2(bx0 + 5.0, by0 + 2.0), u32(col_vec), blbl)

        tx = ix + icon_sz + 10.0
        max_tw = max(60.0, bx0 - tx - 8.0)
        with fonts.use_ui(body_sz):
            dl.add_text(ImVec2(tx, p0.y + row_h * 0.14), u32(theme.text), trim_label(item.title, max_tw))
        with fonts.use_ui(meta_sz):
            dl.add_text(ImVec2(tx, p0.y + row_h * 0.56), u32(theme.text_muted), trim_label(item.preview, max_tw))
        return clicked, hovered, p0, p1

    # ---- Unified Content Card (History & Group Clips) ----
    is_clip = item.source == "clip"
    is_image = item.kind == "image" and item.source == "history"
    max_lines = max(1, min(8, int(style.body_max_lines)))
    src_lines = item.body_lines if item.body_lines else [item.title or ""]
    thumb_sz = 38.0 if is_image else 0.0

    # Compute left text offset & available body width BEFORE wrapping so height adapts accurately
    left_pad = 10.0
    if multi_pos >= 0:
        left_pad = 9.0 + 24.0 + 8.0
    elif is_image:
        left_pad = 10.0 + thumb_sz + 10.0
    max_tw = max(60.0, row_w - left_pad - 10.0)

    with fonts.use_ui(body_sz):
        body_lh = imgui.get_text_line_height()
        vis_lines = _wrap_body_lines(src_lines, max_tw, max_lines, wrap=bool(style.body_wrap))
    with fonts.use_ui(meta_sz):
        meta_lh = imgui.get_text_line_height()

    pad_top = 7.0
    pad_bot = 7.0
    body_meta_gap = 5.0
    body_h = len(vis_lines) * body_lh + max(0, len(vis_lines) - 1) * line_gap
    has_meta = bool(style.meta_fields) or (item.source == "history" and item.pinned)
    meta_block_h = (body_meta_gap + meta_lh + 2.0) if has_meta else 0.0
    min_h = max(34.0, (thumb_sz + 12.0) if is_image else 0.0)
    row_h = max(min_h, pad_top + body_h + meta_block_h + pad_bot)
    p1 = ImVec2(p0.x + row_w, p0.y + row_h)

    grp_col = resolve_icon_color(theme, item.color_key)
    body_col = resolve_style_color(style.body_color, theme.text)
    meta_col = resolve_style_color(style.meta_color, theme.text_muted)

    # 1. Background & orthogonal focus/multi-select indicators:
    #    - Multi-selected: amber tint + ①②③ badge on left
    #    - Current focus: accent border (1.5px) + left accent bar (+ accent tint when not multi-selected)
    if multi_pos >= 0 and selected:
        bg = with_alpha(theme.amber, 0.24 if theme.is_dark else 0.16)
        dl.add_rect_filled(p0, p1, u32(bg), 6.0)
        dl.add_rect(p0, p1, u32(with_alpha(theme.accent, 0.90)), 6.0, 1.5)
        dl.add_rect_filled(ImVec2(p0.x, p0.y + 4.0), ImVec2(p0.x + 3.5, p1.y - 4.0), u32(theme.accent), 2.0)
        if scroll_to_me:
            imgui.set_scroll_here_y(0.5)
    elif multi_pos >= 0:
        bg = with_alpha(theme.amber, 0.20 if theme.is_dark else 0.13)
        dl.add_rect_filled(p0, p1, u32(bg), 6.0)
        dl.add_rect(p0, p1, u32(with_alpha(theme.amber, 0.35)), 6.0, 1.0)
    elif selected:
        bg = with_alpha(theme.accent, 0.22 if theme.is_dark else 0.14)
        dl.add_rect_filled(p0, p1, u32(bg), 6.0)
        dl.add_rect(p0, p1, u32(with_alpha(theme.accent, 0.70)), 6.0, 1.5)
        dl.add_rect_filled(ImVec2(p0.x, p0.y + 4.0), ImVec2(p0.x + 3.5, p1.y - 4.0), u32(theme.accent), 2.0)
        if scroll_to_me:
            imgui.set_scroll_here_y(0.5)
    else:
        # Unselected card: clean subtle bottom divider
        dl.add_line(
            ImVec2(p0.x + 8.0, p1.y),
            ImVec2(p1.x - 8.0, p1.y),
            u32(with_alpha(theme.border, 0.35)),
            1.0,
        )

    if interactive:
        imgui.invisible_button(widget_id, ImVec2(row_w, row_h))
        clicked = imgui.is_item_clicked(imgui.MouseButton_.left)
        hovered = imgui.is_item_hovered()
    else:
        imgui.dummy(ImVec2(row_w, row_h))
        clicked, hovered = False, False

    if hovered and not selected and multi_pos < 0:
        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.05)), 6.0)

    # 2. Optional left slot (multi-select badge or image thumbnail)
    tx = p0.x + 10.0
    if multi_pos >= 0:
        bsz_w = 24.0
        bx = p0.x + 9.0
        by = p0.y + (row_h - bsz_w) * 0.5
        dl.add_rect_filled(
            ImVec2(bx, by),
            ImVec2(bx + bsz_w, by + bsz_w),
            u32(theme.amber),
            5.0,
        )
        num_s = str(multi_pos + 1)
        num_col = u32(contrast_text(theme.amber))
        with fonts.use_ui(max(14.0, body_sz + 1.5)):
            nsz = imgui.calc_text_size(num_s)
            dl.add_text(
                ImVec2(bx + (bsz_w - nsz.x) * 0.5, by + (bsz_w - nsz.y) * 0.5),
                num_col,
                num_s,
            )
        tx = bx + bsz_w + 8.0
    elif is_image:
        ix = p0.x + 10.0
        iy = p0.y + (row_h - thumb_sz) * 0.5
        if thumb_tex_id > 0:
            dl.add_image(
                imgui.ImTextureRef(thumb_tex_id),
                ImVec2(ix, iy),
                ImVec2(ix + thumb_sz, iy + thumb_sz),
            )
        else:
            draw_launcher_icon(dl, ix, iy, thumb_sz, "device", "teal", theme)
        tx = ix + thumb_sz + 10.0

    max_tw = max(60.0, p1.x - tx - 10.0)

    # 3. Body lines (already wrapped/trimmed to max_tw, clipped to card bounds)
    dl.push_clip_rect(p0, p1, True)
    try:
        cy = p0.y + pad_top
        with fonts.use_ui(body_sz):
            for ln in vis_lines:
                if ln:
                    dl.add_text(ImVec2(tx, cy), u32(body_col), ln)
                cy += body_lh + line_gap
    finally:
        dl.pop_clip_rect()

    # 4. Bottom customizable meta line
    if has_meta:
        my = p0.y + pad_top + body_h + body_meta_gap
        cx = tx
        max_x = p1.x - 10.0
        sep = style.meta_separator
        first_seg = True

        with fonts.use_ui(meta_sz):
            if item.source == "history" and item.pinned:
                star_txt = "★ "
                dl.add_text(ImVec2(cx, my), u32(theme.amber), star_txt)
                cx += imgui.calc_text_size(star_txt).x

            for fkey in style.meta_fields:
                if cx >= max_x - 12.0:
                    break
                val = ""
                as_group_pill = False
                if fkey == "source":
                    val = item.source_label
                    as_group_pill = is_clip and bool(val) and style.clip_group_badge
                elif fkey == "title":
                    val = item.clip_title if is_clip else ""
                elif fkey == "kind":
                    val = item.kind_label
                elif fkey == "time":
                    val = format_relative_time(item.timestamp)
                elif fkey == "chars":
                    val = item.size_label
                elif fkey == "lines":
                    val = f"{item.line_count}行" if item.line_count > 1 else ""

                if not val:
                    continue

                if not first_seg and sep:
                    sep_w = imgui.calc_text_size(sep).x
                    if cx + sep_w >= max_x:
                        break
                    dl.add_text(ImVec2(cx, my), u32(meta_col), sep)
                    cx += sep_w

                if as_group_pill:
                    rem_w = max_x - cx - 10.0
                    if rem_w < 16.0:
                        break
                    lbl = trim_label(val, rem_w)
                    lsz = imgui.calc_text_size(lbl)
                    pw = lsz.x + 8.0
                    ph = lsz.y + 2.0
                    dl.add_rect_filled(
                        ImVec2(cx, my - 1.0),
                        ImVec2(cx + pw, my - 1.0 + ph),
                        u32(with_alpha(grp_col, 0.20 if theme.is_dark else 0.14)),
                        3.5,
                    )
                    dl.add_text(ImVec2(cx + 4.0, my), u32(grp_col), lbl)
                    cx += pw
                else:
                    rem_w = max_x - cx
                    if rem_w < 12.0:
                        break
                    lbl = trim_label(val, rem_w)
                    seg_col = theme.text if (fkey == "title" and is_clip) else meta_col
                    dl.add_text(ImVec2(cx, my), u32(seg_col), lbl)
                    cx += imgui.calc_text_size(lbl).x

                first_seg = False

    return clicked, hovered, p0, p1


class ClipboardOverlayView:
    """Dockable left/right clipboard sidebar with fuzzy-pinyin search, ; groups, and merge paste."""

    def __init__(
        self,
        *,
        clipboard: ClipboardEngine,
        on_open_full_ui: Callable[[], None],
        on_dismiss: Callable[[bool], None],  # arg: restore_prev_focus
        on_focus_target: Callable[[], None] | None = None,
        toast: Callable[[str, str], None],
    ) -> None:
        self.clipboard = clipboard
        self.on_open_full_ui = on_open_full_ui
        self.on_dismiss = on_dismiss
        self.on_focus_target = on_focus_target
        self.toast = toast

        self.query: str = ""
        self.filter_kind: str = "all"  # "all" | "groups" | "text" | "image" | "files"
        self.active_group_id: str = ""
        self.selected_idx: int = 0
        self.multi_selected: list[str] = []  # ordered list of ClipSearchResult.uid
        self._last_click_idx: int = -1
        self.pinned_open: bool = False  # Pin button: stay visible on blur for multi-paste
        self._want_focus: bool = False
        self._focus_after_frames: int = 0
        self._scroll_to_selected: bool = False
        self._input_ver: int = 0
        self._opened_ts: float = 0.0
        self._order_freeze: list[str] = []
        self._freeze_key: tuple[str, str, str] = ("", "", "")
        self._dbg_log_path: Path = self.clipboard.data_dir / "clipboard_debug.log"

        # Lazy OpenGL thumbnail cache for clipboard PNG images
        self._thumb_cache: dict[str, GLTexture | None] = {}

    def _dbg(self, event: str, **kv) -> None:
        try:
            ts = time.strftime("%H:%M:%S")
            dt_ms = int((time.perf_counter() - self._opened_ts) * 1000) if self._opened_ts else 0
            pairs = " ".join(f"{k}={v!r}" for k, v in kv.items())
            line = f"[{ts} +{dt_ms}ms] {event:<12} {pairs}\n"
            self._dbg_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._dbg_log_path.open("a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass

    def destroy(self) -> None:
        for tex in self._thumb_cache.values():
            if tex is not None:
                try:
                    tex.destroy()
                except Exception:
                    pass
        self._thumb_cache.clear()

    def reset_for_open(self) -> None:
        self.query = ""
        self.filter_kind = "all"
        self.active_group_id = ""
        self.selected_idx = 0
        self.multi_selected.clear()
        self._last_click_idx = -1
        self._input_ver += 1
        self._opened_ts = time.perf_counter()
        self._order_freeze.clear()
        self._freeze_key = ("", "", "")
        self._want_focus = True
        self._focus_after_frames = 1
        self._scroll_to_selected = False
        self._dbg("OPEN", ver=self._input_ver, groups=len(self.clipboard.groups), hist=self.clipboard.store.count())

    def _clear_query_and_refocus(self) -> None:
        self.query = ""
        self._input_ver += 1
        self._want_focus = True
        self._focus_after_frames = 0

    def _get_thumb_tex(self, img_path: str) -> int:
        if not img_path:
            return 0
        if img_path in self._thumb_cache:
            t = self._thumb_cache[img_path]
            return t.tex_id if t is not None else 0
        if not Path(img_path).is_file():
            self._thumb_cache[img_path] = None
            return 0
        try:
            tex = GLTexture(nearest=False)
            if tex.update_from_file(img_path):
                self._thumb_cache[img_path] = tex
                return tex.tex_id
            tex.destroy()
        except Exception:
            pass
        self._thumb_cache[img_path] = None
        return 0

    def _toggle_multi(self, uid: str) -> None:
        if uid in self.multi_selected:
            self.multi_selected.remove(uid)
        else:
            self.multi_selected.append(uid)

    def _badge_num(self, pos: int) -> str:
        return _CIRCLED_NUMS[pos] if 0 <= pos < len(_CIRCLED_NUMS) else f"[{pos + 1}]"

    def render(self, theme: ThemePalette, fonts: FontManager) -> None:
        cats = [
            ("all", "全部"),
            ("groups", "分组 ;"),
            ("text", "文本"),
            ("image", "图片"),
            ("files", "文件"),
        ]
        cat_ids = [c[0] for c in cats]

        raw_items = self.clipboard.search(
            self.query,
            filter_kind=self.filter_kind,
            active_group_id=self.active_group_id,
        )
        cur_key = (self.query, self.filter_kind, self.active_group_id)
        if cur_key != self._freeze_key or not self._order_freeze:
            self._freeze_key = cur_key
            self._order_freeze = [it.uid for it in raw_items]
            items = raw_items
        else:
            rank = {uid: i for i, uid in enumerate(self._order_freeze)}
            new_items = [it for it in raw_items if it.uid not in rank]
            old_items = sorted((it for it in raw_items if it.uid in rank), key=lambda it: rank[it.uid])
            items = new_items + old_items
            if new_items:
                self._order_freeze = [it.uid for it in items]

        if items:
            self.selected_idx = max(0, min(self.selected_idx, len(items) - 1))
        else:
            self.selected_idx = 0

        # Keyboard shortcuts (guard first 150ms after open against stray trigger/release events)
        io = imgui.get_io()
        popup_open = imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        ready_for_action = (time.perf_counter() - self._opened_ts) > 0.15
        # Diagnostic trace for key events
        any_enter = (
            imgui.is_key_pressed(imgui.Key.enter, False)
            or imgui.is_key_released(imgui.Key.enter)
            or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
            or imgui.is_key_released(imgui.Key.keypad_enter)
        )
        if any_enter or imgui.is_key_pressed(imgui.Key.tab, False) or imgui.is_key_pressed(imgui.Key.space, False) or imgui.is_key_pressed(imgui.Key.down_arrow, False) or imgui.is_key_pressed(imgui.Key.up_arrow, False) or imgui.is_key_pressed(imgui.Key.escape, False):
            self._dbg(
                "KEY",
                ready=ready_for_action,
                popup=popup_open,
                any_act=imgui.is_any_item_active(),
                q=self.query,
                flt=self.filter_kind,
                grp=self.active_group_id,
                sel=self.selected_idx,
                n=len(items),
                ms=len(self.multi_selected),
                ent_p=imgui.is_key_pressed(imgui.Key.enter, False),
                ent_d=imgui.is_key_down(imgui.Key.enter),
                ent_r=imgui.is_key_released(imgui.Key.enter),
                tab_p=imgui.is_key_pressed(imgui.Key.tab, False),
                spc_p=imgui.is_key_pressed(imgui.Key.space, False),
                dn_p=imgui.is_key_pressed(imgui.Key.down_arrow, False),
                up_p=imgui.is_key_pressed(imgui.Key.up_arrow, False),
                esc_p=imgui.is_key_pressed(imgui.Key.escape, False),
            )

        if imgui.is_key_pressed(imgui.Key.f1, False):
            self.on_open_full_ui()
            return
        if not popup_open and imgui.is_key_pressed(imgui.Key.f2, False):
            self.pinned_open = not self.pinned_open
            self.toast("已固定侧边栏 (F2 取消)" if self.pinned_open else "已取消固定侧边栏", "info")
        if not popup_open and imgui.is_key_pressed(imgui.Key.down_arrow, True) and items:
            if io.key_shift and items[self.selected_idx].source != "group_dir":
                uid = items[self.selected_idx].uid
                if uid not in self.multi_selected:
                    self.multi_selected.append(uid)
            self.selected_idx = (self.selected_idx + 1) % len(items)
            self._scroll_to_selected = True
        elif not popup_open and imgui.is_key_pressed(imgui.Key.up_arrow, True) and items:
            if io.key_shift and items[self.selected_idx].source != "group_dir":
                uid = items[self.selected_idx].uid
                if uid not in self.multi_selected:
                    self.multi_selected.append(uid)
            self.selected_idx = (self.selected_idx - 1) % len(items)
            self._scroll_to_selected = True
        elif ready_for_action and not popup_open and imgui.is_key_pressed(imgui.Key.tab, False):
            cur = cat_ids.index(self.filter_kind) if self.filter_kind in cat_ids else 0
            self.filter_kind = cat_ids[(cur - 1 if io.key_shift else cur + 1) % len(cat_ids)]
            self.active_group_id = ""
            self.selected_idx = 0
            if self.filter_kind == "groups" and self.query and not self.query.startswith(";"):
                self._clear_query_and_refocus()
            else:
                self._want_focus = True
            self._dbg("TAB_SWITCH", flt=self.filter_kind, q=self.query, grp=self.active_group_id)
        elif (
            ready_for_action
            and not popup_open
            and (imgui.is_key_pressed(imgui.Key.space, False) or imgui.is_key_pressed(imgui.Key.insert, False))
            and items
            and items[self.selected_idx].source != "group_dir"
        ):
            self._toggle_multi(items[self.selected_idx].uid)
            if self.selected_idx + 1 < len(items):
                self.selected_idx += 1
                self._scroll_to_selected = True
        elif ready_for_action and not popup_open and imgui.is_key_pressed(imgui.Key.escape, False):
            if self.multi_selected:
                self.multi_selected.clear()
            elif self.query:
                self._clear_query_and_refocus()
                self.selected_idx = 0
            elif self.active_group_id:
                self.active_group_id = ""
                self.selected_idx = 0
                self._want_focus = True
            else:
                self.on_dismiss(True)
                return
        elif ready_for_action and not popup_open and (
            imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
        ) and items:
            self._dbg("ENTER_TOP", sel=self.selected_idx, ms=len(self.multi_selected))
            self._activate_selected(items, plain_only=bool(io.key_shift))
            return

        # Dynamic font scale
        cfg_sz = int(getattr(self.clipboard.config, "font_size", 0) or 0)
        base_sz = float(cfg_sz) if cfg_sz >= 12 else float(fonts.ui_size)
        input_sz = max(13.0, base_sz + 1.0)
        title_sz = max(12.0, base_sz - 0.5)
        sub_sz = max(10.5, base_sz - 3.0)
        pill_sz = max(10.5, base_sz - 3.5)

        # ---- 1. Search Bar + Pin + F1 Settings ----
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

        set_w = 34.0
        pin_w = 34.0
        in_w = max(140.0, imgui.get_content_region_avail().x - set_w - pin_w - 12.0)

        with fonts.use_ui(input_sz):
            if do_focus:
                imgui.set_keyboard_focus_here()
            imgui.set_next_item_width(in_w)
            imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(10.0, 7.0))
            ch, nv = imgui.input_text_with_hint(
                f"##kd_clip_q_{self._input_ver}",
                "搜索历史与分组…  (输入 ; 快速选分组)",
                self.query,
            )
            if ch:
                cleaned = nv.replace(" ", "")
                if cleaned != nv:
                    # Space is reserved for multi-select; strip it cleanly via new widget ID
                    self.query = cleaned
                    self._input_ver += 1
                    self._want_focus = True
                    self._focus_after_frames = 0
                else:
                    self.query = nv
                    self.selected_idx = 0
            in_h = imgui.get_item_rect_size().y
            deactivated_by_enter = (
                ready_for_action
                and imgui.is_item_deactivated()
                and not popup_open
                and not imgui.is_mouse_clicked(0)
                and not imgui.is_mouse_clicked(1)
                and (
                    imgui.is_key_pressed(imgui.Key.enter, False)
                    or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
                )
            )
            imgui.pop_style_var()
            if imgui.is_item_deactivated():
                self._dbg(
                    "INPUT_DEACT",
                    ready=ready_for_action,
                    deact_ent=deactivated_by_enter,
                    ent_d=imgui.is_key_down(imgui.Key.enter),
                    ent_p=imgui.is_key_pressed(imgui.Key.enter, False),
                    ent_r=imgui.is_key_released(imgui.Key.enter),
                    m0=imgui.is_mouse_clicked(0),
                    q=self.query,
                    n=len(items),
                )
            if deactivated_by_enter and items:
                self._dbg("ENTER_DEACT", sel=self.selected_idx, ms=len(self.multi_selected))
                self._activate_selected(items, plain_only=bool(io.key_shift))
                return

        imgui.same_line(0.0, 6.0)
        with fonts.use_ui(max(11.0, base_sz - 2.0)):
            # 1. Settings gear icon (F1)
            set_pos = imgui.get_cursor_screen_pos()
            if imgui.button("##clip_set", ImVec2(set_w, in_h)):
                self.on_open_full_ui()
                return
            set_hov = imgui.is_item_hovered()
            set_col = u32(theme.text if set_hov else theme.text_muted)
            _draw_gear_icon(
                imgui.get_window_draw_list(),
                set_pos.x + set_w * 0.5,
                set_pos.y + in_h * 0.5,
                min(set_w, in_h) * 0.58,
                set_col,
            )
            if set_hov:
                imgui.set_tooltip("打开剪贴板设置与分组管理 (F1)")

            # 2. Pushpin icon (F2)
            imgui.same_line(0.0, 6.0)
            pin_pos = imgui.get_cursor_screen_pos()
            if self.pinned_open:
                with accent_button(theme):
                    if imgui.button("##clip_pin", ImVec2(pin_w, in_h)):
                        self.pinned_open = False
                pin_col = u32(contrast_text(theme.accent))
            else:
                if imgui.button("##clip_pin", ImVec2(pin_w, in_h)):
                    self.pinned_open = True
                pin_col = u32(theme.text if imgui.is_item_hovered() else theme.text_muted)
            _draw_pin_icon(
                imgui.get_window_draw_list(),
                pin_pos.x + pin_w * 0.5,
                pin_pos.y + in_h * 0.5,
                min(pin_w, in_h) * 0.56,
                pin_col,
                self.pinned_open,
            )
            if imgui.is_item_hovered():
                imgui.set_tooltip("固定侧边栏 (F2)：点亮后失焦不自动隐藏，便于连续粘贴")

        imgui.spacing()

        # ---- 2. Category Filter Pills OR Active Group Breadcrumb ----
        with fonts.use_ui(pill_sz):
            imgui.push_style_var(imgui.StyleVar_.frame_padding, ImVec2(7.0, 3.0))
            imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(5.0, 4.0))
            if self.active_group_id:
                grp = self.clipboard.group_map().get(self.active_group_id)
                gname = grp.name if grp else self.active_group_id
                if imgui.button("← 全部##exit_grp"):
                    self.active_group_id = ""
                    self.selected_idx = 0
                    self._want_focus = True
                imgui.same_line()
                imgui.align_text_to_frame_padding()
                imgui.text_colored(theme.accent, f"分组：{gname}")
            else:
                eff_cat = "groups" if self.query.lstrip().startswith(";") else self.filter_kind
                for idx, (cid, lbl) in enumerate(cats):
                    if idx > 0:
                        imgui.same_line()
                    if eff_cat == cid:
                        with accent_button(theme):
                            if imgui.button(f"{lbl}##cc_{cid}"):
                                self.filter_kind = cid
                                self.selected_idx = 0
                                self._want_focus = True
                    else:
                        if imgui.button(f"{lbl}##cc_{cid}"):
                            self.filter_kind = cid
                            self.selected_idx = 0
                            if cid == "groups" and self.query and not self.query.startswith(";"):
                                self._clear_query_and_refocus()
                            else:
                                self._want_focus = True
            imgui.pop_style_var(2)

        # ---- 2b. Multi-select Banner ----
        if self.multi_selected:
            with fonts.use_ui(sub_sz):
                imgui.text_colored(theme.amber, f"已选 {len(self.multi_selected)} 项 · Enter 合并粘贴 · Shift+Enter 纯文本合并")
                imgui.same_line()
                if imgui.small_button("清空##ms_clr"):
                    self.multi_selected.clear()

        imgui.separator()

        # ---- 3. Results List ----
        footer_h = max(22.0, sub_sz + 10.0)
        list_h = max(80.0, imgui.get_content_region_avail().y - footer_h - 6.0)
        imgui.begin_child("##kd_clip_list", ImVec2(0.0, list_h), imgui.ChildFlags_.none)
        try:
            if not items:
                imgui.spacing()
                with fonts.use_ui(title_sz):
                    imgui.text_colored(theme.text_muted, "  暂无匹配内容。")
            else:
                card_style = self.clipboard.config.style
                imgui.push_style_var(imgui.StyleVar_.item_spacing, ImVec2(0.0, 3.0))
                try:
                    for idx, item in enumerate(items):
                        sel = idx == self.selected_idx
                        ms_pos = self.multi_selected.index(item.uid) if item.uid in self.multi_selected else -1
                        thumb_id = (
                            self._get_thumb_tex(item.payload.image_path)
                            if (item.kind == "image" and item.source == "history")
                            else 0
                        )
                        do_scroll = sel and self._scroll_to_selected
                        clicked, hovered, _, _ = draw_clip_card(
                            item,
                            widget_id=f"##c_item_{idx}",
                            theme=theme,
                            fonts=fonts,
                            style=card_style,
                            base_font_size=base_sz,
                            selected=sel,
                            multi_pos=ms_pos,
                            thumb_tex_id=thumb_id,
                            scroll_to_me=do_scroll,
                            interactive=True,
                        )
                        if do_scroll:
                            self._scroll_to_selected = False

                        if clicked:
                            if io.key_ctrl and item.source != "group_dir":
                                self._toggle_multi(item.uid)
                                self._last_click_idx = idx
                            elif io.key_shift and self._last_click_idx >= 0 and item.source != "group_dir":
                                lo, hi = sorted((self._last_click_idx, idx))
                                for j in range(lo, hi + 1):
                                    if items[j].source != "group_dir" and items[j].uid not in self.multi_selected:
                                        self.multi_selected.append(items[j].uid)
                            else:
                                self.selected_idx = idx
                                self._last_click_idx = idx
                                self._activate_selected(items, plain_only=False)
                                break

                        # Right-click context menu
                        if imgui.begin_popup_context_item(f"##c_ctx_{idx}"):
                            self.selected_idx = idx
                            if item.source == "group_dir":
                                if imgui.menu_item_simple("进入分组"):
                                    self.active_group_id = item.payload.id
                                    self.selected_idx = 0
                                    self._clear_query_and_refocus()
                            else:
                                if imgui.menu_item_simple("粘贴", "Enter"):
                                    self._paste_single(item, plain_only=False)
                                if imgui.menu_item_simple("纯文本粘贴", "Shift+Enter"):
                                    self._paste_single(item, plain_only=True)
                                ms_lbl = "取消多选" if ms_pos >= 0 else "加入多选合并"
                                if imgui.menu_item_simple(ms_lbl, "Space"):
                                    self._toggle_multi(item.uid)
                                if item.source == "history":
                                    ent: HistoryEntry = item.payload
                                    imgui.separator()
                                    if ent.kind in ("text", "rich") and imgui.begin_menu("收藏到分组"):
                                        for g in self.clipboard.groups:
                                            if imgui.menu_item_simple(g.name):
                                                self.clipboard.save_history_to_group(ent, g.id)
                                                self.toast(f"已收藏到分组「{g.name}」", "ok")
                                        imgui.end_menu()
                                    pin_lbl = "取消置顶" if ent.pinned else "置顶历史"
                                    if imgui.menu_item_simple(pin_lbl):
                                        self.clipboard.store.toggle_pin(ent.id)
                                    if imgui.menu_item_simple("删除此记录"):
                                        self.clipboard.store.delete(ent.id)
                                        if item.uid in self.multi_selected:
                                            self.multi_selected.remove(item.uid)
                            imgui.end_popup()

                        if hovered and item.source != "group_dir":
                            if item.kind == "image" or len(item.full_text) > 30 or item.line_count > 1:
                                render_clip_tooltip(
                                    item,
                                    theme=theme,
                                    fonts=fonts,
                                    style=card_style,
                                    thumb_tex_id=thumb_id,
                                )
                finally:
                    imgui.pop_style_var()
        finally:
            imgui.end_child()

        # ---- 4. Footer ----
        with fonts.use_ui(sub_sz):
            imgui.text_colored(theme.text_muted, "↑↓ 移动 · Space 多选 · Enter 粘贴 · Shift+Enter 纯文本 · ; 分组")
            cnt_txt = f"{len(items)}"
            cw = imgui.calc_text_size(cnt_txt).x
            rx = imgui.get_window_width() - imgui.get_style().window_padding.x - cw
            imgui.same_line()
            if rx > imgui.get_cursor_pos_x() + 8.0:
                imgui.set_cursor_pos_x(rx)
            imgui.text_colored(theme.text_muted, cnt_txt)

    def _activate_selected(self, items: list[ClipSearchResult], *, plain_only: bool) -> None:
        if self.multi_selected:
            by_uid = {it.uid: it for it in items}
            chosen = [by_uid[u] for u in self.multi_selected if u in by_uid]
            if chosen:
                self.multi_selected.clear()
                if not self.pinned_open:
                    self.on_dismiss(True)
                elif self.on_focus_target is not None:
                    self.on_focus_target()
                self.clipboard.paste_items(
                    chosen,
                    plain_only=plain_only,
                    send_ctrl_v=True,
                    on_done=lambda ok, msg: self.toast(msg, "ok" if ok else "err"),
                )
                return

        sel = items[self.selected_idx]
        if sel.source == "group_dir":
            self.active_group_id = sel.payload.id
            self.selected_idx = 0
            self._clear_query_and_refocus()
            return
        self._paste_single(sel, plain_only=plain_only)

    def _paste_single(self, item: ClipSearchResult, *, plain_only: bool) -> None:
        if not self.pinned_open:
            self.on_dismiss(True)
        elif self.on_focus_target is not None:
            self.on_focus_target()
        self.clipboard.paste_items(
            [item],
            plain_only=plain_only,
            send_ctrl_v=True,
            on_done=lambda ok, msg: self.toast(msg, "ok" if ok else "err"),
        )
