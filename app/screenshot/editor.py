"""Vector screenshot annotation model and PIL rasterizer (backed by ``imgui-kit v1.4.0``)."""

from __future__ import annotations

from imgui_kit import (
    ANNOTATION_COLORS,
    Annotation,
    AnnotationHistory,
    AnnotationKind,
    RGBA,
    annotation_bbox,
    get_annotation_handles,
    hit_test_annotation,
    move_annotation,
    render_annotations_pil,
    resize_annotation,
)
from imgui_kit.widgets.annotation_canvas import hit_test_handle, sample_mosaic_grid

__all__ = [
    "ANNOTATION_COLORS",
    "Annotation",
    "AnnotationHistory",
    "AnnotationKind",
    "RGBA",
    "annotation_bbox",
    "get_annotation_handles",
    "hit_test_annotation",
    "hit_test_handle",
    "move_annotation",
    "render_annotations_pil",
    "resize_annotation",
    "sample_mosaic_grid",
]
