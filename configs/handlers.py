"""Optional advanced Python handlers (for power users using py:handlers.xxx)."""

from __future__ import annotations

from pathlib import Path

from app.core.keymap import KeyContext

DEEPSEEK_BROWSERS = frozenset({"chrome", "msedge", "edge", "brave", "brave-browser"})


def _is_deepseek(ctx: KeyContext) -> bool:
    process = Path(ctx.foreground.process).stem.casefold()
    title = " ".join(ctx.foreground.title.casefold().split())
    return process in DEEPSEEK_BROWSERS and ("deepseek -" in title or "- deepseek" in title)


def voice_chat(ctx: KeyContext) -> str | list[str]:
    if _is_deepseek(ctx):
        if ctx.name == "media_next":
            return "ctrl+enter"
        if ctx.name == "media_play_pause":
            return "ctrl+alt+p"
        if ctx.name == "voice":
            return ["ctrl+/", "win+h"]
    if ctx.name == "voice":
        return "win+h"
    return "none"
