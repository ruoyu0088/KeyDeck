"""Reusable UI helpers for choosing/displaying per-item config layer (local vs repo)."""

from __future__ import annotations

from imgui_bundle import imgui


def source_col_label(obj: object) -> str:
    """Short Chinese label for a DataTable '来源' column."""
    src = getattr(obj, "source", "")
    if src == "repo":
        return "仓库"
    if src == "local":
        return "本地"
    return "—"


def render_source_selector(uid: str, source: str) -> str:
    """Render a compact two-option radio selector for 'configs.local' vs 'configs'."""
    cur = "repo" if source == "repo" else "local"
    imgui.align_text_to_frame_padding()
    imgui.text("保存位置:")
    imgui.same_line(0.0, 10.0)
    if imgui.radio_button(f"本地 (configs.local)##{uid}_local", cur == "local"):
        cur = "local"
    imgui.same_line(0.0, 14.0)
    if imgui.radio_button(f"仓库 (configs)##{uid}_repo", cur == "repo"):
        cur = "repo"
    return cur
