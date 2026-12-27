"""Dynamic template variable expansion for clips.toml snippets and hotstrings.

Supported placeholders (case-insensitive, unknown ``{...}`` tokens such as
``{left}``, ``{left 2}``, ``{enter}`` are left untouched):
  - ``{date}``           -> ``2026-12-27``
  - ``{date:%Y/%m/%d}``  -> custom ``strftime`` format
  - ``{time}``           -> ``09:15:30``
  - ``{time:%H:%M}``     -> custom ``strftime`` format
  - ``{datetime}``       -> ``2026-12-27 09:15``
  - ``{weekday}``        -> ``周日``
  - ``{weekday_en}``     -> ``Sun``
  - ``{clipboard}``      -> current clipboard plain text (read lazily only when present)
  - ``{uuid}``           -> random UUID4 string
"""

from __future__ import annotations

import datetime as _dt
import re
import uuid
from typing import Callable

_WEEKDAYS_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_WEEKDAYS_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

_VAR_RE = re.compile(
    r"\{(?P<name>date|time|datetime|weekday|weekday_en|clipboard|uuid)(?::(?P<fmt>[^{}]+))?\}",
    re.IGNORECASE,
)


def _read_clipboard_text_default() -> str:
    try:
        from ..clipboard.win32_clip import read_clipboard_snapshot

        snap = read_clipboard_snapshot()
        if snap and snap.get("text"):
            return str(snap["text"])
    except Exception:
        pass
    return ""


def expand_template_vars(
    text: str,
    *,
    now: _dt.datetime | None = None,
    clipboard_getter: Callable[[], str] | None = None,
) -> str:
    """Expand dynamic ``{...}`` placeholders in *text*, preserving unknown tokens."""
    if not text or "{" not in text:
        return text

    ts = now if now is not None else _dt.datetime.now()
    clip_cache: list[str] = []

    def _get_clip() -> str:
        if not clip_cache:
            getter = clipboard_getter if clipboard_getter is not None else _read_clipboard_text_default
            try:
                clip_cache.append(str(getter() or ""))
            except Exception:
                clip_cache.append("")
        return clip_cache[0]

    def _repl(m: re.Match[str]) -> str:
        name = m.group("name").lower()
        fmt = m.group("fmt")
        if name == "date":
            try:
                return ts.strftime(fmt if fmt else "%Y-%m-%d")
            except Exception:
                return ts.strftime("%Y-%m-%d")
        if name == "time":
            try:
                return ts.strftime(fmt if fmt else "%H:%M:%S")
            except Exception:
                return ts.strftime("%H:%M:%S")
        if name == "datetime":
            try:
                return ts.strftime(fmt if fmt else "%Y-%m-%d %H:%M")
            except Exception:
                return ts.strftime("%Y-%m-%d %H:%M")
        if name == "weekday":
            return _WEEKDAYS_ZH[ts.weekday()]
        if name == "weekday_en":
            return _WEEKDAYS_EN[ts.weekday()]
        if name == "clipboard":
            return _get_clip()
        if name == "uuid":
            return str(uuid.uuid4())
        return m.group(0)

    return _VAR_RE.sub(_repl, text)
