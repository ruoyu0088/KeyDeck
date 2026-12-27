"""Screenshot annotation data model, undo/redo history, and PIL rasterizer."""

from __future__ import annotations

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
    """Single vector/raster annotation in source image pixel coordinates."""

    kind: AnnotationKind
    color: RGBA = (239, 68, 68, 255)
    thickness: int = 3
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    points: list[tuple[int, int]] = field(default_factory=list)
    text: str = ""
    font_size: int = 24
    mosaic_size: int = 12


class AnnotationHistory:
    """Simple undo/redo stack for screenshot annotations."""

    def __init__(self) -> None:
        self.items: list[Annotation] = []
        self._redo: list[Annotation] = []

    def push(self, item: Annotation) -> None:
        self.items.append(item)
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self.items)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self.items:
            return False
        self._redo.append(self.items.pop())
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self.items.append(self._redo.pop())
        return True

    def clear(self) -> None:
        self.items.clear()
        self._redo.clear()


def _norm_rect(r: tuple[int, int, int, int], w: int, h: int) -> tuple[int, int, int, int]:
    x1 = max(0, min(w, min(r[0], r[2])))
    y1 = max(0, min(h, min(r[1], r[3])))
    x2 = max(0, min(w, max(r[0], r[2])))
    y2 = max(0, min(h, max(r[1], r[3])))
    return (x1, y1, x2, y2)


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
    # Shorten shaft so it stops cleanly inside the arrowhead base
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
    """Burn all annotations onto a copy of *base_img* and return an RGB PIL.Image."""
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
                # High-contrast shadow/outline so text is legible on both light and dark UIs
                lum = 0.299 * col[0] + 0.587 * col[1] + 0.114 * col[2]
                shadow = (255, 255, 255, 220) if lum < 90 else (0, 0, 0, 210)
                for ox, oy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (0, 2)):
                    draw.multiline_text((tx + ox, ty + oy), txt, font=fnt, fill=shadow, spacing=4)
                draw.multiline_text((tx, ty), txt, font=fnt, fill=col, spacing=4)

    return canvas.convert("RGB")
