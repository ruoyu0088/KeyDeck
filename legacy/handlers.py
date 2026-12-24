"""Example Python key handlers for keyboard_remapper.py.

A config action such as ``py:handlers.smart`` is resolved relative to the
config file.  The function receives a ``KeyContext`` and may return:

    "self"                 pass the physical key through unchanged
    "none"                 swallow it and send nothing
    "ctrl+1" / "F14"       send one replacement chord
    ["ctrl+c", "alt+tab"]  send several chords in order
    None                   swallow it and send nothing

The handler runs inside the low-level keyboard hook, immediately before the
hook returns.  Keep it fast (well under 50 ms): inspect the foreground window,
pick an action, and return.  Never sleep or wait for another thread here.

Returning "self" is useful for a catch-all handler: define a Python function
for a key, then let it act normally in windows where it has no special meaning.
"""

from __future__ import annotations

from pathlib import Path

from keyboard_remapper import KeyContext

# Chromium-based browsers where DeepSeek may be open.  The process name is the
# executable basename without .exe after Path(...).stem below.
DEEPSEEK_BROWSERS = frozenset(
    {"chrome", "msedge", "edge", "brave", "brave-browser"}
)


def _is_deepseek(ctx: KeyContext) -> bool:
    """True for a DeepSeek tab in Chrome, Edge, or Brave.

    The title check accepts both common forms: "DeepSeek - Google Chrome" and
    "Chat - DeepSeek".  Whitespace is collapsed so multiple spaces still match.
    """
    process = Path(ctx.foreground.process).stem.casefold()
    title = " ".join(ctx.foreground.title.casefold().split())
    return process in DEEPSEEK_BROWSERS and (
        "deepseek -" in title or "- deepseek" in title
    )


def smart(ctx: KeyContext) -> str | list[str]:
    """A small window-aware example.

    Edit the process/title checks below, or add your own functions and point
    individual config entries at ``py:handlers.your_function``.
    """
    fg = ctx.foreground
    title = fg.title.casefold()
    process = fg.process.casefold()

    # Notepad: the remote's number row becomes Ctrl+1 ... Ctrl+5.
    if "notepad" in process or "记事本" in title:
        notepad_map = {
            "1": "ctrl+1",
            "2": "ctrl+2",
            "3": "ctrl+3",
            "4": "ctrl+4",
            "5": "ctrl+5",
        }
        return notepad_map.get(ctx.name, "self")

    # Browsers: use the normal browser shortcuts for the dedicated buttons.
    if any(name in process for name in ("chrome", "msedge", "firefox")):
        browser_map = {
            "browser_back": "alt+left",
            "browser_home": "alt+home",
            "pageup": "ctrl+pageup",
            "pagedown": "ctrl+pagedown",
        }
        return browser_map.get(ctx.name, "self")

    # AppKey / context-menu key: make it explicit rather than relying on the
    # foreground application's handling.
    if ctx.name == "appkey":
        return "shift+f10"

    # Default: behave exactly like the original key.
    return "self"


def voice_chat(ctx: KeyContext) -> str | list[str]:
    """Window-aware media handler.

    In Chrome, Edge, or Brave, when the active tab title contains
    "DeepSeek -" or "- DeepSeek":
        media_next -> Ctrl+Enter
        volume_up  -> Ctrl+Alt+P
    Everywhere else, and for every other media key, swallow the key.
    """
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
