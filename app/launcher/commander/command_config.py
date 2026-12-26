"""
Command configuration system (TOML format, simplified).

Commands are defined in ``commands.toml`` (next to main.py).
The file is hot-reloaded on every query.

Simplified action format
------------------------

Instead of verbose nested [[sequence]] arrays, actions use a compact
inline ``action`` array where strings are key combos and numbers are
delays (seconds):

    [[rules.commands]]
    name = "New Document"
    subtitle = "Ctrl+N"
    exe = "notepad"              # match field can go here for single-rule brevity
    keys = ["ctrl+n"]

    [[rules.commands]]
    name = "Paste Path"
    subtitle = "Ctrl+L, Ctrl+V, Enter"
    keys = ["ctrl+l", 0.15, "ctrl+v", 0.1, "enter"]

    # Multi-step with text input:
    [[rules.commands]]
    name = "Save As"
    subtitle = "Ctrl+Shift+S then type filename"
    keys = ["ctrl+shift+s", 0.3, "report.txt", 0.1, "enter"]
    #                              ^^^^^^^^^^^ literal text (no + signs = text)

    # To type a word that looks like a key name, use an @command:
    [[rules.commands]]
    name = "Type Enter Word"
    keys = ["@type:enter"]   # types "enter" as text, not the Enter key

    # Python action:
    [[rules.commands]]
    name = "Run Script"
    subtitle = "Python action"
    python = '''
    import win32gui
    win32gui.MessageBox(0, "Hello!", "Flow Commander", 0)
    '''

How keys are parsed
~~~~~~~~~~~~~~~~~~~

Each string element in ``keys`` is interpreted as follows:

  - If it contains ``+`` → **key combo** (e.g. ``ctrl+n``, ``ctrl+shift+s``)
  - If it matches a known key name (enter, esc, tab, f12, etc.) → **named key**
  - Otherwise → **literal text** typed character by character

So ``"enter"`` sends the Enter key, ``"ctrl+enter"`` sends Ctrl+Enter,
and ``"hello"`` types the text "hello".

Number elements are delays (seconds) inserted between the steps.
A delay applies *after* the preceding step.  If omitted, a default
of 0.05s is used.

Match fields
~~~~~~~~~~~~

  exe    — process name substring (case-insensitive)
  class  — window class substring
  title  — window title substring

If none are set, the rule matches every window.

For single-command rules you can put match fields directly on the
command — they'll be lifted to the rule level:

    [[rules]]
    exe = "notepad"

      [[rules.commands]]
      name = "Save"
      keys = ["ctrl+s"]

Or the shorthand form (auto-wrapped into a rule):

    [[commands]]
    name = "Save"
    exe = "notepad"
    keys = ["ctrl+s"]
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .vkeys import KEY_MAP as _VK_KEY_MAP
from .vkeys import MODIFIER_MAP, resolve_vk

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path(__file__).parent / "commands.toml"

# Generated Double Commander command catalogue (see tools/build_dc_commands.py)
DC_COMMANDS_PATH = Path(__file__).parent / "dc_commands.json"
# Rule-level value of ``builtin`` that expands into that catalogue.
DC_BUILTIN = "dc_commands"


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class Step:
    """One step of a key action.

    ``verb`` says what to do, ``value`` is its argument:

    ==========  ==========================================================
    verb        meaning
    ==========  ==========================================================
    ``keys``    press a key combo (``"ctrl+n"``), ``repeat`` times
    ``type``    type the text literally
    ``paste``   put the text on the clipboard, press Ctrl+V, restore it
    ``wait``    sleep ``value`` seconds
    ``hold``    press a key/combo and leave it down
    ``release`` release a key/combo
    ``click``   mouse click at the cursor, or at ``"x,y"``
    ``move``    move the cursor to ``"x,y"``
    ``wheel``   scroll ``"up"`` / ``"down"`` (optional count)
    ``vk``      press a raw virtual-key code or name
    ``clip``    put the text on the clipboard (and leave it there)
    ==========  ==========================================================
    """

    verb: str = "keys"
    value: str = ""
    delay_after: float = 0.05
    repeat: int = 1


# Backwards-compatible alias: older payloads/tools refer to KeyStep.
KeyStep = Step


@dataclass
class Action:
    action_type: str = "keys"   # "keys", "python", "dc" or "menu"
    sequence: list[Step] = field(default_factory=list)
    code: str = ""
    module: str = ""
    dc_command: str = ""        # Double Commander internal command, e.g. "cm_Copy"
    dc_params: str = ""         # arguments appended after the command name
    menu_id: int = 0            # WM_COMMAND id of a Win32 menu item


@dataclass
class Command:
    name: str
    subtitle: str = ""
    icon: str = ""
    action: Optional[Action] = None
    keyword: str = ""


@dataclass
class WindowRule:
    exe: str = ""
    class_name: str = ""
    title: str = ""
    commands: list[Command] = field(default_factory=list)
    builtin: str = ""           # e.g. "dc_commands" — expands into a generated set
    exclude: list[str] = field(default_factory=list)

    def matches(self, exe_name: str, class_name: str, title: str) -> bool:
        if self.exe and self.exe.lower() not in exe_name.lower():
            return False
        if self.class_name and self.class_name.lower() not in class_name.lower():
            return False
        if self.title and self.title.lower() not in title.lower():
            return False
        return True


# ---------------------------------------------------------------------------
# Key name registry — determines whether a string is a key name or text
# ---------------------------------------------------------------------------

# Every name the engine knows how to press (letters, digits, punctuation,
# navigation keys, F1-F24, media keys, numpad, …). One table, shared with
# the action engine through vkeys.py.
_NAMED_KEYS = set(_VK_KEY_MAP)

# Single chars that are valid key names (not modifiers)
_SINGLE_CHAR_KEYS = set("`-=[]\\;' ,./") | set("0123456789")


def _is_key_combo(s: str) -> bool:
    """
    Determine if *s* represents a key combo (vs literal text).

    Rules:
      - Starts with "@" → a command, not a key combo (handled elsewhere)
      - Contains '+' → combo (e.g. "ctrl+n", "ctrl+shift+s")
      - Is a named key (enter, f12, volume_up, …) → combo (single key press)
      - Is a single character a-z → combo (single key press)
      - Is a single char in _SINGLE_CHAR_KEYS → combo
      - Otherwise → literal text
    """
    s = s.strip()
    if not s:
        return False
    if s.startswith("@"):
        return False
    if "+" in s:
        return True
    if s.lower() in _NAMED_KEYS:
        return True
    if len(s) == 1 and (s.isalpha() or s in _SINGLE_CHAR_KEYS):
        return True
    return False


# ---------------------------------------------------------------------------
# "@" commands — the generic escape hatch inside a keys array
# ---------------------------------------------------------------------------

#: verb → human description, used for error messages and the docs.
AT_COMMANDS: dict[str, str] = {
    "type": "type the text literally: @type:hello",
    "paste": "put the text through the clipboard, then restore it: @paste:C:\\dir (bare @paste = plain Ctrl+V)",
    "clip": "put the text on the clipboard, no paste: @clip:some text",
    "wait": "pause: @wait:0.5 (alias @sleep / @delay)",
    "keys": "press a key combo explicitly: @keys:ctrl+n",
    "hold": "press and keep down: @hold:ctrl",
    "release": "release a held key: @release:ctrl",
    "click": "mouse click: @click | @click:right | @click:400,300 | @click:right:400,300",
    "move": "move the cursor: @move:400,300",
    "wheel": "scroll: @wheel:up | @wheel:down:5",
    "vk": "press a raw virtual key: @vk:0xB3 | @vk:media_play_pause",
    "menu": "send a menu command id to the target window: @menu:57664",
}

#: aliases → canonical verb
_AT_ALIASES = {
    "sleep": "wait",
    "delay": "wait",
    "text": "type",
    "clipboard": "clip",
    "send": "keys",
    "key": "keys",
    "press": "keys",
    "down": "hold",
    "up": "release",
    "scroll": "wheel",
    "wmcommand": "menu",
    "menuid": "menu",
}

_REPEAT_RE = re.compile(r"^(?P<base>.+?)\*(?P<count>\d+)$")

_MOUSE_BUTTONS = {"left", "right", "middle"}


def _parse_coords(arg: str) -> tuple[int, int]:
    parts = [p.strip() for p in arg.split(",")]
    if len(parts) != 2:
        raise ValueError(f"expected \"x,y\", got {arg!r}")
    try:
        return int(float(parts[0])), int(float(parts[1]))
    except ValueError as exc:
        raise ValueError(f"expected numbers in {arg!r}") from exc


def _parse_at_command(s: str) -> Step:
    """Turn ``@verb:argument`` into a Step, validating the argument.

    Typos are rejected here (at reload time) rather than silently doing
    nothing when the command runs.
    """
    body = s[1:]
    name, _, raw = body.partition(":")
    name = _AT_ALIASES.get(name.strip().lower(), name.strip().lower())
    if name not in AT_COMMANDS:
        known = ", ".join("@" + k for k in sorted(AT_COMMANDS))
        raise ValueError(f"unknown command '@{name}' — known commands: {known}")

    # Text-carrying commands keep their argument verbatim (leading spaces
    # and colons included); the others are trimmed and validated.
    if name in ("type", "paste", "clip"):
        return Step(verb=name, value=raw)

    arg = raw.strip()

    if name == "wait":
        try:
            seconds = float(arg)
        except ValueError as exc:
            raise ValueError(f"@wait: expected seconds, got {arg!r}") from exc
        if seconds < 0:
            raise ValueError("@wait: seconds must not be negative")
        return Step(verb="wait", value=str(seconds), delay_after=0.0)

    if name == "keys":
        if not _is_key_combo(arg):
            raise ValueError(f"@keys: {arg!r} is not a key combo")
        return Step(verb="keys", value=arg)

    if name in ("hold", "release"):
        if not _valid_keyspec(arg):
            raise ValueError(f"@{name}: {arg!r} is not a key combo")
        return Step(verb=name, value=arg)

    if name == "click":
        button, coords = "left", None
        if arg:
            parts = [p.strip() for p in arg.split(":")]
            if parts and parts[0].lower() in _MOUSE_BUTTONS:
                button = parts[0].lower()
                parts = parts[1:]
            if parts:
                coords = _parse_coords(parts[0])
                if len(parts) > 1:
                    raise ValueError(f"@click: unexpected {parts[1:]!r}")
        value = button if coords is None else f"{button}:{coords[0]},{coords[1]}"
        return Step(verb="click", value=value)

    if name == "move":
        x, y = _parse_coords(arg)
        return Step(verb="move", value=f"{x},{y}")

    if name == "wheel":
        direction, count = "down", 3
        parts = [p.strip() for p in arg.split(":")]
        if parts and parts[0]:
            direction = parts[0].lower()
            if direction not in ("up", "down"):
                raise ValueError(f"@wheel: expected up/down, got {arg!r}")
        if len(parts) > 1 and parts[1]:
            try:
                count = int(parts[1])
            except ValueError as exc:
                raise ValueError(f"@wheel: bad count in {arg!r}") from exc
            if count < 1:
                raise ValueError("@wheel: count must be at least 1")
        return Step(verb="wheel", value=f"{direction}:{count}")

    if name == "vk":
        try:
            resolve_vk(arg)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"@vk: unknown key {arg!r}") from exc
        return Step(verb="vk", value=arg)

    if name == "menu":
        if not arg:
            raise ValueError("@menu: expected a command id, e.g. @menu:57664")
        try:
            menu_id = _parse_menu_id(arg)
        except ValueError as exc:
            detail = str(exc)
            if detail.startswith("menu: "):
                detail = detail[len("menu: "):]
            raise ValueError(f"@menu: {detail}") from None
        if menu_id <= 0:
            raise ValueError(f"@menu: expected a positive command id, got {arg!r}")
        return Step(verb="menu", value=str(menu_id))

    raise ValueError(f"unhandled command '@{name}'")  # pragma: no cover


def _valid_keyspec(s: str) -> bool:
    """True if every '+' separated part is a modifier or a known key."""
    if not s:
        return False
    for part in (p.strip().lower() for p in s.split("+")):
        if not part:
            return False
        if part in MODIFIER_MAP or part in _NAMED_KEYS:
            continue
        if len(part) == 1:
            continue
        return False
    return True


def _parse_step_string(s: str) -> Step:
    """Parse one string entry of a keys array."""
    s = s.strip()
    if s.startswith("@"):
        return _parse_at_command(s)
    if s.lower().startswith("text:"):
        raise ValueError(
            "'text:' was removed — write '@type:" + s[5:] + "' instead"
        )

    m = _REPEAT_RE.match(s)
    if m and _is_key_combo(m.group("base").strip()):
        base, count = m.group("base").strip(), int(m.group("count"))
        if count < 1:
            raise ValueError(f"repeat count must be at least 1 in {s!r}")
        return Step(verb="keys", value=base, repeat=count)

    if _is_key_combo(s):
        return Step(verb="keys", value=s)
    return Step(verb="type", value=s)


def _parse_action_array(arr: list) -> list[Step]:
    """
    Parse a simplified action array into Step objects.

    String elements → key combo, literal text, or an ``@command``.
    Number elements → delay (seconds) after the preceding step; a number
    at the very start becomes a wait before the first step.
    """
    steps: list[Step] = []

    for item in arr:
        if isinstance(item, bool):
            continue
        if isinstance(item, (int, float)):
            delay = float(item)
            if delay < 0:
                raise ValueError(f"delay must not be negative: {delay}")
            if steps:
                steps[-1].delay_after = delay
            else:
                steps.append(Step(verb="wait", value=str(delay), delay_after=0.0))
            continue
        if not isinstance(item, str):
            raise ValueError(f"unsupported entry in keys array: {item!r}")

        s = item.strip()
        if not s:
            continue
        steps.append(_parse_step_string(s))

    return steps


def _step_from_dict(s: dict[str, Any]) -> Step:
    """Rebuild a Step from a serialized payload (current or legacy shape)."""
    if "verb" in s:
        return Step(
            verb=str(s.get("verb") or "keys"),
            value=str(s.get("value") or ""),
            delay_after=float(s.get("delay_after", 0.05)),
            repeat=int(s.get("repeat", 1) or 1),
        )
    # Legacy payload: {"keys"|"text", "is_text", "delay_after"}
    legacy_text = bool(s.get("is_text")) or s.get("type") == "text"
    return Step(
        verb="type" if legacy_text else "keys",
        value=str(s.get("text") if legacy_text else s.get("keys", "")),
        delay_after=float(s.get("delay_after", 0.05)),
    )


# ---------------------------------------------------------------------------
# Config parsing
# ---------------------------------------------------------------------------

def _parse_menu_id(value: Any) -> int:
    """Parse a menu command id: 57664, "57664" or "0xE100"."""
    if isinstance(value, bool):
        raise ValueError(f"menu: expected a command id, got {value!r}")
    if isinstance(value, int):
        return value
    text = str(value).strip()
    try:
        return int(text, 0)
    except ValueError:
        raise ValueError(f"menu: expected a command id, got {value!r}") from None


def _parse_command(d: dict[str, Any]) -> Command:
    """Parse a command dict from TOML, handling both old and new formats."""
    name = d.get("name", "Unnamed")
    subtitle = d.get("subtitle", "")
    icon = d.get("icon", "")
    keyword = d.get("keyword", "")

    # New simplified format: keys = [...] or python = "..." or dc = "cm_Xxx"
    # or menu = 57664 (WM_COMMAND id of a menu item)
    if "menu" in d:
        action = Action(action_type="menu", menu_id=_parse_menu_id(d["menu"]))
    elif "keys" in d:
        arr = d["keys"]
        if isinstance(arr, str):
            arr = [arr]
        steps = _parse_action_array(arr)
        action = Action(action_type="keys", sequence=steps)
    elif "python" in d:
        action = Action(action_type="python", code=d["python"], module=d.get("module", ""))
    elif "dc" in d:
        action = Action(
            action_type="dc",
            dc_command=str(d["dc"]).strip(),
            dc_params=str(d.get("params", "")),
        )
    elif "action" in d:
        # Legacy nested format (backwards compat)
        a = d["action"]
        if isinstance(a, list):
            steps = _parse_action_array(a)
            action = Action(action_type="keys", sequence=steps)
        elif isinstance(a, dict):
            atype = a.get("type", "keys")
            if atype == "python":
                action = Action(action_type="python", code=a.get("code", ""), module=a.get("module", ""))
            elif atype == "menu" or "menu" in a:
                action = Action(
                    action_type="menu",
                    menu_id=_parse_menu_id(a.get("menu", a.get("id", 0))),
                )
            elif atype == "dc" or "dc" in a:
                action = Action(
                    action_type="dc",
                    dc_command=str(a.get("dc", a.get("command", ""))).strip(),
                    dc_params=str(a.get("params", "")),
                )
            else:
                seq_raw = a.get("sequence", [])
                steps = [_step_from_dict(s) for s in seq_raw if isinstance(s, dict)]
                action = Action(action_type="keys", sequence=steps)
        else:
            action = None
    else:
        action = None

    return Command(name=name, subtitle=subtitle, icon=icon, action=action, keyword=keyword)


def _dc_entry_to_command(entry: dict[str, Any], show_chinese: bool = True) -> Command:
    """Turn one ``dc_commands.json`` entry into a Command.

    The English hint is always shown — it is what people type when
    searching. The Chinese hint follows it unless ``show_chinese`` is off.
    """
    name = entry.get("name", "")
    hint_en = (entry.get("hint_en") or "").strip()
    hint_zh = (entry.get("hint_zh") or "").strip()
    hotkey = (entry.get("hotkey") or "").strip()

    hints = [hint_en] if hint_en else [hint_zh]
    if show_chinese and hint_zh and hint_zh != hint_en:
        hints.append(hint_zh)
    hint_text = " / ".join(h for h in hints if h)

    if hotkey and hint_text:
        subtitle = f"{hotkey} — {hint_text}"
    else:
        subtitle = hotkey or hint_text

    # "2.13. Command Line" / "2.13. 命令行" → both stay searchable, without
    # the section numbers leaking into the keywords.
    categories = [
        re.sub(r"^\d+(?:\.\d+)*\.\s*", "", str(entry.get(k) or "").strip())
        for k in ("category", "category_zh")
    ]
    keyword = " ".join(dict.fromkeys(c for c in categories if c))
    if not subtitle:
        subtitle = keyword or "Double Commander internal command"
    return Command(
        name=name,
        subtitle=subtitle,
        action=Action(action_type="dc", dc_command=name),
        keyword=keyword,
    )


def _expand_dc_commands(
    catalog: list[dict[str, Any]],
    exclude: list[str] | None = None,
    show_chinese: bool = True,
) -> list[Command]:
    """Expand the Double Commander command catalogue into Commands.

    ``exclude`` entries are matched case-insensitively as glob patterns
    (``cm_Edit*``) or simple substrings.
    """
    patterns = [str(p).strip().lower() for p in (exclude or []) if str(p).strip()]
    commands: list[Command] = []
    for entry in catalog:
        name = str(entry.get("name", ""))
        lname = name.lower()
        if any(fnmatch.fnmatch(lname, p) or p in lname for p in patterns):
            continue
        commands.append(_dc_entry_to_command(entry, show_chinese))
    return commands


def _parse_rules(
    data: dict[str, Any], dc_catalog: list[dict[str, Any]] | None = None
) -> list[WindowRule]:
    """Parse the full TOML document into WindowRule list."""
    rules: list[WindowRule] = []

    settings = data.get("settings") or {}
    show_chinese = settings.get("show_chinese", True)
    if not isinstance(show_chinese, bool):
        logger.warning("[settings] show_chinese must be true/false, got %r — using true",
                       show_chinese)
        show_chinese = True

    # Standard format: [[rules]] with match fields on the rule
    for r in data.get("rules", []):
        exe = r.get("exe", "")
        cls = r.get("class", "")
        title = r.get("title", "")
        builtin = str(r.get("builtin", "")).strip()
        exclude = r.get("exclude", []) or []
        cmds: list[Command] = []
        if builtin == DC_BUILTIN:
            if dc_catalog:
                cmds.extend(_expand_dc_commands(dc_catalog, exclude, show_chinese))
            else:
                logger.warning(
                    "Rule for exe=%r uses builtin=%r but %s is missing/empty — "
                    "run tools/build_dc_commands.py to regenerate it.",
                    exe, builtin, DC_COMMANDS_PATH.name,
                )
        elif builtin:
            logger.warning("Rule for exe=%r has unknown builtin=%r (ignored)", exe, builtin)
        cmds.extend(_parse_command(c) for c in r.get("commands", []))
        rules.append(WindowRule(
            exe=exe, class_name=cls, title=title, commands=cmds,
            builtin=builtin, exclude=list(exclude),
        ))

    # Shorthand: top-level [[commands]] with match fields on each command
    for c in data.get("commands", []):
        cmd = _parse_command(c)
        exe = c.get("exe", "")
        cls = c.get("class", "")
        title = c.get("title", "")
        rules.append(WindowRule(exe=exe, class_name=cls, title=title, commands=[cmd]))

    return rules


# ---------------------------------------------------------------------------
# Default config
# ---------------------------------------------------------------------------

_DEFAULT_TOML = r'''# Flow Commander — command definitions
# Edit this file; changes take effect on the next query (hot-reload).
#
# Match fields (optional, case-insensitive substring):
#   exe    — process name, e.g. "notepad", "brave", "code"
#   class  — window class name
#   title  — window title
# If none are set, the rule matches every window.
#
# Key notation: modifier+key, e.g. "ctrl+n", "ctrl+shift+s", "win+d"
# Modifiers: ctrl, alt, shift, win
# Named keys: enter, esc, tab, space, backspace, delete, home, end,
#             up, down, left, right, f1-f24, etc.
#
# In the keys array:
#   - strings with "+" or known key names → key press
#   - "tab*3" → the same key three times
#   - other strings → literal text typed
#   - numbers → delay (seconds) after the preceding step
#   - "@..." → a command: @type, @paste, @clip, @wait, @keys, @hold,
#              @release, @click, @move, @wheel, @vk, @menu (see README)
#
# Default delay between steps is 0.05s if not specified.

# ── Notepad ────────────────────────────────────────────────────
[[rules]]
exe = "notepad"

  [[rules.commands]]
  name = "New Document"
  subtitle = "Ctrl+N — Create a new file"
  keys = ["ctrl+n", 0.1]

  [[rules.commands]]
  name = "Save"
  subtitle = "Ctrl+S — Save current file"
  keys = ["ctrl+s"]

  [[rules.commands]]
  name = "Find"
  subtitle = "Ctrl+F — Find text"
  keys = ["ctrl+f"]

  [[rules.commands]]
  name = "Word Wrap Toggle"
  subtitle = "Alt+V then W — Toggle word wrap"
  keys = ["alt+v", 0.15, "w"]

  [[rules.commands]]
  name = "Save As Report"
  subtitle = "Ctrl+Shift+S, type filename, Enter"
  keys = ["ctrl+shift+s", 0.3, "report.txt", 0.1, "enter"]

# ── File Explorer ──────────────────────────────────────────────
[[rules]]
exe = "explorer"

  [[rules.commands]]
  name = "New Folder"
  subtitle = "Ctrl+Shift+N"
  keys = ["ctrl+shift+n"]

  [[rules.commands]]
  name = "Address Bar"
  subtitle = "Ctrl+L"
  keys = ["ctrl+l"]

  [[rules.commands]]
  name = "Paste Path"
  subtitle = "Ctrl+L, Ctrl+V, Enter"
  keys = ["ctrl+l", 0.15, "ctrl+v", 0.1, "enter"]

# ── Chrome ─────────────────────────────────────────────────────
[[rules]]
exe = "chrome"

  [[rules.commands]]
  name = "New Tab"
  subtitle = "Ctrl+T"
  keys = ["ctrl+t"]

  [[rules.commands]]
  name = "Close Tab"
  subtitle = "Ctrl+W"
  keys = ["ctrl+w"]

  [[rules.commands]]
  name = "Reopen Closed Tab"
  subtitle = "Ctrl+Shift+T"
  keys = ["ctrl+shift+t"]

  [[rules.commands]]
  name = "DevTools"
  subtitle = "F12"
  keys = ["f12", 0.2]

  [[rules.commands]]
  name = "Address Bar"
  subtitle = "Ctrl+L"
  keys = ["ctrl+l"]

  [[rules.commands]]
  name = "Reload"
  subtitle = "Ctrl+R"
  keys = ["ctrl+r"]

# ── Brave ──────────────────────────────────────────────────────
[[rules]]
exe = "brave"

  [[rules.commands]]
  name = "New Tab"
  subtitle = "Ctrl+T"
  keys = ["ctrl+t"]

  [[rules.commands]]
  name = "Close Tab"
  subtitle = "Ctrl+W"
  keys = ["ctrl+w"]

  [[rules.commands]]
  name = "DevTools"
  subtitle = "F12"
  keys = ["f12", 0.2]

  [[rules.commands]]
  name = "Address Bar"
  subtitle = "Ctrl+L"
  keys = ["ctrl+l"]

# ── VS Code ────────────────────────────────────────────────────
[[rules]]
exe = "code"

  [[rules.commands]]
  name = "Command Palette"
  subtitle = "Ctrl+Shift+P"
  keys = ["ctrl+shift+p"]

  [[rules.commands]]
  name = "Quick Open"
  subtitle = "Ctrl+P"
  keys = ["ctrl+p"]

  [[rules.commands]]
  name = "Toggle Terminal"
  subtitle = "Ctrl+`"
  keys = ["ctrl+`"]

# ── Global commands (match every window) ───────────────────────
[[rules]]

  [[rules.commands]]
  name = "Show Active Window Info"
  subtitle = "Display exe, class, title of active window"
  python = """
import ctypes, win32process, psutil
hwnd = ctypes.windll.user32.GetForegroundWindow()
_, pid = win32process.GetWindowThreadProcessId(hwnd)
p = psutil.Process(pid)
buf = ctypes.create_unicode_buffer(256)
ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
tbuf = ctypes.create_unicode_buffer(length+1)
ctypes.windll.user32.GetWindowTextW(hwnd, tbuf, length+1)
msg = f'EXE: {p.name()}\\nClass: {buf.value}\\nTitle: {tbuf.value}\\nPID: {pid}'
win32gui.MessageBox(0, msg, 'Window Info', 0)
"""

# ── Shorthand example (single command, inline match) ───────────
# [[commands]]
# name = "Toggle Desktop"
# subtitle = "Win+D"
# exe = ""          # empty = matches everything
# keys = ["win+d"]
'''


# ---------------------------------------------------------------------------
# Config loader
# ---------------------------------------------------------------------------

class CommandConfig:
    """Loads and caches ``commands.toml`` with hot-reload."""

    def __init__(
        self,
        path: Path | str = DEFAULT_CONFIG_PATH,
        *,
        config_store: Any = None,
    ) -> None:
        self._config_store = config_store
        self._path = (
            config_store.read_path("commander/commands.toml")
            if config_store is not None
            else Path(path)
        )
        self._rules: list[WindowRule] = []
        self._mtime: float = 0.0
        self._lock = threading.Lock()
        self._last_error: str | None = None
        self._loaded_at: float = 0.0
        self._dc_cmdline_hotkey: str = "shift+f2"
        self._files_sig: tuple[tuple[str, float, int], ...] = ()
        self._file_count: int = 0
        self._extra_errors: list[str] = []
        self._load(force=True)

    # -- introspection (used by the "Reload Config" command) ------------
    @property
    def path(self) -> Path:
        return self._path

    @property
    def file_count(self) -> int:
        """How many ``*.toml`` files the last load merged."""
        return self._file_count

    @property
    def extra_errors(self) -> list[str]:
        """Problems in the merged files other than ``commands.toml``."""
        return list(self._extra_errors)

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def loaded_at(self) -> float:
        return self._loaded_at

    @property
    def rule_count(self) -> int:
        with self._lock:
            return len(self._rules)

    @property
    def command_count(self) -> int:
        with self._lock:
            return sum(len(r.commands) for r in self._rules)

    @property
    def dc_cmdline_hotkey(self) -> str:
        """Hotkey used to focus Double Commander's command line (from ``[settings]``)."""
        return self._dc_cmdline_hotkey

    @property
    def dc_expanded_count(self) -> int:
        """Number of ``dc`` actions actually present in the loaded rules."""
        with self._lock:
            return sum(
                1
                for r in self._rules for c in r.commands
                if c.action and c.action.action_type == "dc"
            )

    def _load_dc_commands(self, force: bool = False) -> None:
        """(Re)load ``dc_commands.json``, keeping the previous list on error."""
        try:
            mtime = DC_COMMANDS_PATH.stat().st_mtime
        except OSError:
            if not self._dc_commands:
                logger.info(
                    "No Double Commander catalogue at %s — generate it with "
                    "tools/build_dc_commands.py", DC_COMMANDS_PATH,
                )
            return
        if not force and mtime == self._dc_mtime and self._dc_commands:
            return
        try:
            with open(DC_COMMANDS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise ValueError("expected a JSON list")
            self._dc_commands = [
                e for e in data if isinstance(e, dict) and e.get("name")
            ]
            self._dc_mtime = mtime
            logger.info(
                "Loaded %d Double Commander commands from %s",
                len(self._dc_commands), DC_COMMANDS_PATH,
            )
        except Exception as e:
            logger.error("Failed to load DC command catalogue %s: %s", DC_COMMANDS_PATH, e)

    def _config_files(self) -> list[Path]:
        """Every ``*.toml`` in the plugin directory, ``commands.toml`` first.

        Dropping extra files next to the main config (for example the
        ``<exe>_menu.toml`` written by "Dump Menu") extends the command set
        without editing ``commands.toml``.
        """
        if self._config_store is not None:
            repo_cmd, local_cmd = self._config_store.read_pair("commander/commands.toml")
            if repo_cmd is not None and local_cmd is not None:
                # Primary is repo commands.toml; local commands.toml is layered right after it
                # so local rules/commands extend & take priority over repo defaults.
                self._path = repo_cmd
                primary_list = [repo_cmd, local_cmd]
            else:
                self._path = local_cmd or repo_cmd or self._config_store.write_path("commander/commands.toml")
                primary_list = [self._path]

            others = [
                p
                for rel, p in self._config_store.list_toml_files(subdir="commander", recursive=False)
                if rel.lower() != "commander/commands.toml"
            ]
            return primary_list + others

        primary = self._path
        try:
            others = sorted(
                p for p in primary.parent.glob("*.toml")
                if p.resolve() != primary.resolve()
            )
        except OSError:
            others = []
        return [primary] + others

    @staticmethod
    def _signature(files: list[Path]) -> tuple[tuple[str, float, int], ...]:
        sig: list[tuple[str, float, int]] = []
        for p in files:
            try:
                st = p.stat()
                sig.append((str(p), st.st_mtime, st.st_size))
            except OSError:
                continue
        return tuple(sig)

    def _load(self, force: bool = False) -> bool:
        """(Re)load every TOML file; return True when the config is usable.

        ``commands.toml`` is loaded first and its ``[settings]`` apply to the
        whole set; every other ``*.toml`` in the directory contributes extra
        ``[[rules]]`` / ``[[commands]]`` blocks.  A parse error in
        ``commands.toml`` records ``last_error`` and keeps the previously
        loaded rules; a broken extra file is skipped (and reported) while the
        other files still load, so a typo never wipes out every command.
        """
        files = self._config_files()
        sig = self._signature(files)

        if not force and sig == self._files_sig and self._rules:
            return True

        if not self._path.exists():
            if not self._rules:
                logger.warning("Config not found: %s — creating default.", self._path)
                self._create_default_config()
            return self._last_error is None and bool(self._rules)

        if not force:
            try:
                if self._path.stat().st_mtime == self._mtime and self._rules:
                    return True
            except OSError:
                pass

        try:
            with open(self._path, "rb") as f:
                data = tomllib.load(f)
            settings = data.get("settings") or {}
            if isinstance(settings, dict):
                hk = str(settings.get("dc_cmdline_hotkey", "")).strip()
                if hk:
                    self._dc_cmdline_hotkey = hk
            rules = _parse_rules(data, None)
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            logger.error("Failed to load config %s: %s", self._path, msg)
            with self._lock:
                self._last_error = msg
            return False

        extra_errors: list[str] = []
        loaded_files = 1
        for path in files[1:]:
            try:
                with open(path, "rb") as f:
                    extra = tomllib.load(f)
                if not (extra.get("rules") or extra.get("commands")):
                    continue
                if "settings" in extra:
                    ex_set = extra.get("settings") or {}
                    if isinstance(ex_set, dict) and str(ex_set.get("dc_cmdline_hotkey", "")).strip():
                        self._dc_cmdline_hotkey = str(ex_set["dc_cmdline_hotkey"]).strip()
                rules.extend(_parse_rules(extra, None))
                loaded_files += 1
            except Exception as e:
                msg = f"{path.name}: {type(e).__name__}: {e}"
                extra_errors.append(msg)
                logger.warning("Skipped extra config %s: %s", path, e)

        for msg in extra_errors:
            logger.error("Config file problem: %s", msg)

        with self._lock:
            self._rules = rules
            self._last_error = extra_errors[0] if extra_errors else None
            self._extra_errors = extra_errors
            self._file_count = loaded_files
            self._files_sig = sig
            self._loaded_at = time.time()
            try:
                self._mtime = self._path.stat().st_mtime
            except OSError:
                self._mtime = 0.0
            n_rules = len(rules)
            n_cmds = sum(len(r.commands) for r in rules)
        logger.info(
            "Loaded %d rules / %d commands from %d toml file(s): %s",
            n_rules, n_cmds, loaded_files,
            ", ".join(p.name for p in files[:loaded_files]) or self._path.name,
        )
        return True

    def force_reload(self) -> tuple[bool, str]:
        """Reload from disk unconditionally and describe the outcome.

        Returns ``(ok, message)`` where ``message`` is a short, single-line
        string suitable for a Flow Launcher toast.
        """
        ok = self._load(force=True)
        if ok:
            n_files = self._file_count
            where = (
                f"{self._path.name}"
                if n_files <= 1
                else f"{n_files} toml file(s) in {self._path.parent.name}"
            )
            msg = (
                f"{self.rule_count} rule(s) / {self.command_count} command(s) "
                f"from {where}"
            )
            if self.dc_expanded_count:
                msg += f" (incl. {self.dc_expanded_count} Double Commander commands)"
            if self._loaded_at:
                msg += time.strftime(" at %H:%M:%S", time.localtime(self._loaded_at))
            if self._extra_errors:
                first = self._extra_errors[0].splitlines()[0][:120]
                msg += f" — ignored {first}"
            return True, msg

        first_line = (self._last_error or "unknown error").splitlines()[0][:300]
        kept = self.rule_count
        if kept:
            return False, f"{self._path.name}: {first_line} (kept {kept} old rule(s))"
        return False, f"{self._path.name}: {first_line}"

    def _create_default_config(self) -> None:
        try:
            target = (
                self._config_store.write_path("commander/commands.toml")
                if self._config_store is not None
                else self._path
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write(_DEFAULT_TOML)
            self._path = target
            data = tomllib.loads(_DEFAULT_TOML)
            with self._lock:
                self._rules = _parse_rules(data)
            logger.info("Created default config at %s", target)
        except Exception as e:
            logger.error("Failed to create default config: %s", e)

    def reload_if_changed(self) -> None:
        self._load()

    def list_rules(self) -> list[WindowRule]:
        """Return a thread-safe snapshot of all loaded WindowRule entries."""
        self.reload_if_changed()
        with self._lock:
            return list(self._rules)

    def get_commands_for_window(
        self, exe_name: str, class_name: str, title: str
    ) -> list[Command]:
        self.reload_if_changed()
        result: list[Command] = []
        seen: set[tuple[str, str, int]] = set()
        with self._lock:
            rules = list(self._rules)
        for rule in rules:
            if not rule.matches(exe_name, class_name, title):
                continue
            for cmd in rule.commands:
                # The same command can be defined twice — e.g. a hand-written
                # rule in commands.toml and a file generated by "Dump Menu".
                # Keep the first one (commands.toml wins over extra files).
                action = cmd.action
                key = (
                    cmd.name.strip().lower(),
                    action.action_type if action else "",
                    action.menu_id if action else 0,
                )
                if key in seen:
                    continue
                seen.add(key)
                result.append(cmd)
        return result
