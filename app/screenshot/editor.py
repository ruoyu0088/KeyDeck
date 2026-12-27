"""Vector screenshot annotation model, hit-testing, transforms, snapshot undo/redo, and final PIL rasterizer."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont

AnnotationKind = Literal["rect", "ellipse", "arrow", "pen", "mosaic", "text"]
RGBA = tuple[int, int, int, int]

# Crisp high-contrast annotation palette
ANNOTATION_COLORS: tuple[tuple[str, RGBA], ...] = (
    ("红", (239, 68, 68, 255)),
    ("橙", (245, 158, 11, 255)),
    ("绿", (34, 197, 94, 255)),
    ("蓝", (59, 130, 246, 255)),
    ("白", (255, 255, 255, 255)),
    ("黑", (24, 24, 27, 255)),
)

_FONT_CANDIDATES: tuple[str, ...] = (
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)
_FONT_CACHE: dict[int, ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    sz = max(10, min(96, int(size)))
    cached = _FONT_CACHE.get(sz)
    if cached is not None:
        return cached
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            try:
                fnt = ImageFont.truetype(p, sz)
                _FONT_CACHE[sz] = fnt
                return fnt
            except Exception:
                continue
    fnt = ImageFont.load_default()
    _FONT_CACHE[sz] = fnt
    return fnt


@dataclass
class Annotation:
    """Single vector annotation stored in source-image pixel coordinates."""

    kind: AnnotationKind
    color: RGBA = (239, 68, 68, 255)
    thickness: int = 3
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    points: list[tuple[int, int]] = field(default_factory=list)
    text: str = ""
    font_size: int = 24
    mosaic_size: int = 12


class AnnotationHistory:
    """Full state-snapshot Undo/Redo history supporting add, move, resize, restyle, edit, delete."""

    def __init__(self, max_snapshots: int = 80) -> None:
        self.items: list[Annotation] = []
        self._undo_stack: list[list[Annotation]] = []
        self._redo_stack: list[list[Annotation]] = []
        self._max_snapshots = max(10, int(max_snapshots))

    def snapshot(self) -> None:
        """Record current state onto the undo stack before mutating *items*."""
        self._undo_stack.append(copy.deepcopy(self.items))
        if len(self._undo_stack) > self._max_snapshots:
            del self._undo_stack[0]
        self._redo_stack.clear()

    def push(self, item: Annotation) -> int:
        """Append a new annotation with an automatic undo snapshot; returns its index."""
        self.snapshot()
        self.items.append(item)
        return len(self.items) - 1

    def delete(self, idx: int) -> bool:
        if 0 <= idx < len(self.items):
            self.snapshot()
            del self.items[idx]
            return True
        return False

    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(copy.deepcopy(self.items))
        self.items = self._undo_stack.pop()
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(copy.deepcopy(self.items))
        self.items = self._redo_stack.pop()
        return True

    def clear(self, *, record_undo: bool = True) -> None:
        if record_undo and self.items:
            self.snapshot()
        elif not record_undo:
            self._undo_stack.clear()
            self._redo_stack.clear()
        self.items = []


# ---------------------------------------------------------------------------
# Vector geometry, hit-testing, and interactive handle helpers
# ---------------------------------------------------------------------------
def _norm_rect(r: tuple[int, int, int, int], w: int, h: int) -> tuple[int, int, int, int]:
    x1 = max(0, min(w, min(r[0], r[2])))
    y1 = max(0, min(h, min(r[1], r[3])))
    x2 = max(0, min(w, max(r[0], r[2])))
    y2 = max(0, min(h, max(r[1], r[3])))
    return (x1, y1, x2, y2)


def _point_to_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx = x2 - x1
    dy = y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-6:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def annotation_bbox(a: Annotation) -> tuple[int, int, int, int]:
    """Return axis-aligned bounding box ``(x1, y1, x2, y2)`` in image pixels."""
    if a.kind == "pen":
        if not a.points:
            return (0, 0, 0, 0)
        xs = [p[0] for p in a.points]
        ys = [p[1] for p in a.points]
        return (min(xs), min(ys), max(xs), max(ys))
    if a.kind == "text":
        tx, ty = a.rect[0], a.rect[1]
        lines = (a.text or "A").splitlines() or ["A"]
        # Approximate width using CJK-aware char count (fast, no PIL draw needed)
        max_w = 0.0
        for ln in lines:
            lw = sum(a.font_size * (1.02 if ord(ch) > 127 else 0.58) for ch in ln)
            if lw > max_w:
                max_w = lw
        tw = max(24, int(round(max_w + 8)))
        th = max(a.font_size + 4, int(round(len(lines) * (a.font_size * 1.25))))
        return (tx, ty, tx + tw, ty + th)
    x1, y1, x2, y2 = a.rect
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def get_annotation_handles(a: Annotation) -> list[tuple[str, int, int]]:
    """Return interactive control handles ``[(handle_id, px, py), ...]`` for *a*."""
    if a.kind == "arrow":
        x1, y1, x2, y2 = a.rect
        return [("start", x1, y1), ("end", x2, y2)]
    if a.kind in ("rect", "ellipse", "mosaic"):
        x1, y1, x2, y2 = annotation_bbox(a)
        mx = (x1 + x2) // 2
        my = (y1 + y2) // 2
        return [
            ("nw", x1, y1),
            ("n", mx, y1),
            ("ne", x2, y1),
            ("e", x2, my),
            ("se", x2, y2),
            ("s", mx, y2),
            ("sw", x1, y2),
            ("w", x1, my),
        ]
    # pen & text: move-only (no resize handles needed; text uses font_size stepper)
    return []


def hit_test_handle(a: Annotation, px: float, py: float, tol_px: float = 8.0) -> str | None:
    """Return handle_id if ``(px, py)`` is within *tol_px* of a control handle."""
    best_id: str | None = None
    best_d = tol_px
    for hid, hx, hy in get_annotation_handles(a):
        d = math.hypot(px - hx, py - hy)
        if d <= best_d:
            best_d = d
            best_id = hid
    return best_id


def hit_test_annotation(
    items: list[Annotation],
    px: float,
    py: float,
    *,
    tol_px: float = 8.0,
) -> int | None:
    """Return topmost annotation index hit by ``(px, py)``, or ``None``."""
    for idx in range(len(items) - 1, -1, -1):
        a = items[idx]
        pad = max(tol_px, a.thickness * 0.6 + 4.0)
        if a.kind in ("mosaic", "text"):
            x1, y1, x2, y2 = annotation_bbox(a)
            if (x1 - pad) <= px <= (x2 + pad) and (y1 - pad) <= py <= (y2 + pad):
                return idx
        elif a.kind == "rect":
            x1, y1, x2, y2 = annotation_bbox(a)
            if (x1 - pad) <= px <= (x2 + pad) and (y1 - pad) <= py <= (y2 + pad):
                # Hit border or small interior
                near_edge = (
                    abs(px - x1) <= pad
                    or abs(px - x2) <= pad
                    or abs(py - y1) <= pad
                    or abs(py - y2) <= pad
                )
                if near_edge or (x2 - x1) < 28 or (y2 - y1) < 28:
                    return idx
        elif a.kind == "ellipse":
            x1, y1, x2, y2 = annotation_bbox(a)
            rx = max(1.0, (x2 - x1) * 0.5)
            ry = max(1.0, (y2 - y1) * 0.5)
            cx = (x1 + x2) * 0.5
            cy = (y1 + y2) * 0.5
            nx = (px - cx) / rx
            ny = (py - cy) / ry
            rad = math.hypot(nx, ny)
            tol_r = pad / max(1.0, min(rx, ry))
            if abs(rad - 1.0) <= tol_r or (rx < 16 and ry < 16 and rad <= 1.2):
                return idx
        elif a.kind == "arrow":
            x1, y1, x2, y2 = a.rect
            if _point_to_seg_dist(px, py, x1, y1, x2, y2) <= pad + 3.0:
                return idx
        elif a.kind == "pen":
            pts = a.points
            if len(pts) == 1:
                if math.hypot(px - pts[0][0], py - pts[0][1]) <= pad:
                    return idx
            else:
                for p1, p2 in zip(pts, pts[1:]):
                    if _point_to_seg_dist(px, py, p1[0], p1[1], p2[0], p2[1]) <= pad:
                        return idx
    return None


def move_annotation(a: Annotation, dx: int, dy: int, img_w: int, img_h: int) -> None:
    """Translate *a* in-place by ``(dx, dy)`` pixels (clamped softly to image bounds)."""
    if a.kind == "pen":
        a.points = [
            (max(0, min(img_w - 1, p[0] + dx)), max(0, min(img_h - 1, p[1] + dy)))
            for p in a.points
        ]
    else:
        x1, y1, x2, y2 = a.rect
        a.rect = (
            max(0, min(img_w, x1 + dx)),
            max(0, min(img_h, y1 + dy)),
            max(0, min(img_w, x2 + dx)),
            max(0, min(img_h, y2 + dy)),
        )


def resize_annotation(
    a: Annotation,
    handle: str,
    px: int,
    py: int,
    img_w: int,
    img_h: int,
) -> None:
    """Update *a*'s geometry in-place when dragging *handle* to ``(px, py)``."""
    cx = max(0, min(img_w, int(px)))
    cy = max(0, min(img_h, int(py)))
    if a.kind == "arrow":
        x1, y1, x2, y2 = a.rect
        if handle == "start":
            a.rect = (cx, cy, x2, y2)
        elif handle == "end":
            a.rect = (x1, y1, cx, cy)
        return
    if a.kind in ("rect", "ellipse", "mosaic"):
        x1, y1, x2, y2 = annotation_bbox(a)
        if "w" in handle:
            x1 = cx
        if "e" in handle:
            x2 = cx
        if "n" in handle:
            y1 = cy
        if "s" in handle:
            y2 = cy
        a.rect = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def sample_mosaic_grid(
    base_img: Image.Image,
    rect: tuple[int, int, int, int],
    block_size: int,
) -> list[tuple[int, int, int, int, tuple[int, int, int]]]:
    """Return pixelated mosaic cells ``[(x1, y1, x2, y2, (r,g,b)), ...]`` for live vector rendering."""
    w, h = base_img.size
    x1, y1, x2, y2 = _norm_rect(rect, w, h)
    rw = x2 - x1
    rh = y2 - y1
    if rw < 2 or rh < 2:
        return []
    bs = max(4, min(48, int(block_size)))
    sw = max(1, rw // bs)
    sh = max(1, rh // bs)
    crop = base_img.crop((x1, y1, x2, y2)).convert("RGB")
    small = crop.resize((sw, sh), Image.Resampling.BOX)
    cells: list[tuple[int, int, int, int, tuple[int, int, int]]] = []
    cell_w = rw / sw
    cell_h = rh / sh
    px_data = small.load()
    if px_data is None:
        return cells
    for gy in range(sh):
        cy1 = int(round(y1 + gy * cell_h))
        cy2 = int(round(y1 + (gy + 1) * cell_h))
        for gx in range(sw):
            cx1 = int(round(x1 + gx * cell_w))
            cx2 = int(round(x1 + (gx + 1) * cell_w))
            r, g, b = px_data[gx, gy]
            cells.append((cx1, cy1, cx2, cy2, (int(r), int(g), int(b))))
    return cells


# ---------------------------------------------------------------------------
# Final PIL Compositing (called ONLY when exporting: Copy / Save)
# ---------------------------------------------------------------------------
def _draw_arrow_pil(
    draw: ImageDraw.ImageDraw,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    color: RGBA,
    thickness: int,
) -> None:
    dx = x2 - x1
    dy = y2 - y1
    dist = math.hypot(dx, dy)
    if dist < 2.0:
        return
    head_len = max(12.0, min(dist * 0.45, thickness * 4.5 + 8.0))
    head_half_w = head_len * 0.48
    ang = math.atan2(dy, dx)
    ux = math.cos(ang)
    uy = math.sin(ang)
    sx2 = x2 - ux * (head_len * 0.72)
    sy2 = y2 - uy * (head_len * 0.72)
    draw.line([(x1, y1), (sx2, sy2)], fill=color, width=max(1, thickness))

    bx = x2 - ux * head_len
    by = y2 - uy * head_len
    px = -uy * head_half_w
    py = ux * head_half_w
    tri = [
        (float(x2), float(y2)),
        (bx + px, by + py),
        (bx - px, by - py),
    ]
    draw.polygon(tri, fill=color)


def _apply_mosaic_pil(canvas: Image.Image, rect: tuple[int, int, int, int], block_size: int) -> None:
    w, h = canvas.size
    x1, y1, x2, y2 = _norm_rect(rect, w, h)
    rw = x2 - x1
    rh = y2 - y1
    if rw < 2 or rh < 2:
        return
    bs = max(4, min(48, int(block_size)))
    crop = canvas.crop((x1, y1, x2, y2))
    sw = max(1, rw // bs)
    sh = max(1, rh // bs)
    small = crop.resize((sw, sh), Image.Resampling.BOX)
    pixelated = small.resize((rw, rh), Image.Resampling.NEAREST)
    canvas.paste(pixelated, (x1, y1))


def render_annotations_pil(base_img: Image.Image, annotations: list[Annotation]) -> Image.Image:
    """Burn all vector annotations onto a copy of *base_img* at export time."""
    canvas = base_img.convert("RGBA")
    if not annotations:
        return canvas.convert("RGB")

    w, h = canvas.size
    draw = ImageDraw.Draw(canvas, "RGBA")

    for a in annotations:
        col = a.color
        th = max(1, int(a.thickness))
        if a.kind == "mosaic":
            _apply_mosaic_pil(canvas, a.rect, a.mosaic_size)
            draw = ImageDraw.Draw(canvas, "RGBA")
        elif a.kind == "rect":
            x1, y1, x2, y2 = _norm_rect(a.rect, w, h)
            if x2 > x1 and y2 > y1:
                draw.rectangle([x1, y1, x2, y2], outline=col, width=th)
        elif a.kind == "ellipse":
            x1, y1, x2, y2 = _norm_rect(a.rect, w, h)
            if x2 > x1 and y2 > y1:
                draw.ellipse([x1, y1, x2, y2], outline=col, width=th)
        elif a.kind == "arrow":
            x1, y1, x2, y2 = a.rect
            _draw_arrow_pil(draw, x1, y1, x2, y2, col, th)
        elif a.kind == "pen":
            pts = a.points
            if len(pts) == 1:
                r = max(1, th // 2)
                px, py = pts[0]
                draw.ellipse([px - r, py - r, px + r, py + r], fill=col)
            elif len(pts) >= 2:
                draw.line(pts, fill=col, width=th, joint="curve")
                if th >= 3:
                    r = th // 2
                    for px, py in (pts[0], pts[-1]):
                        draw.ellipse([px - r, py - r, px + r, py + r], fill=col)
        elif a.kind == "text":
            txt = a.text.strip()
            if txt:
                fnt = _load_cjk_font(a.font_size)
                tx, ty = a.rect[0], a.rect[1]
                lum = 0.299 * col[0] + 0.587 * col[1] + 0.114 * col[2]
                shadow = (255, 255, 255, 220) if lum < 90 else (0, 0, 0, 210)
                for ox, oy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (0, 2)):
                    draw.multiline_text((tx + ox, ty + oy), txt, font=fnt, fill=shadow, spacing=4)
                draw.multiline_text((tx, ty), txt, font=fnt, fill=col, spacing=4)

    return canvas.convert("RGB")
