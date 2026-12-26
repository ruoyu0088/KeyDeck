"""
Action execution engine.

Two action types are supported:

1. **keys** — a sequence of keystroke steps.  Each step is either a
   key combination (e.g. ``ctrl+n``) or literal text.  Delays between
   steps are configurable.

2. **python** — arbitrary Python source code executed in-process.

Keystrokes are sent via the Win32 ``SendInput`` API.

All operations are logged in detail for debugging.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import importlib
import logging
import os
import time
from typing import Any

from .command_config import Action, KeyStep

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Win32 SendInput infrastructure
# ---------------------------------------------------------------------------

INPUT_KEYBOARD = 1
INPUT_MOUSE = 0
INPUT_HARDWARE = 2
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_EXTENDEDKEY = 0x0001

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C

_KEY_MAP: dict[str, int] = {}
_MODIFIER_MAP: dict[str, int] = {}


def _build_key_map() -> None:
    """Fill the tables from vkeys (single source shared with command_config)."""
    from . import vkeys

    _KEY_MAP.update(vkeys.KEY_MAP)
    _MODIFIER_MAP.update(vkeys.MODIFIER_MAP)


_build_key_map()

# Key name lookup for logging
_VK_NAMES = {v: k for k, v in _KEY_MAP.items()}
_VK_NAMES.update({
    VK_CONTROL: "Ctrl", VK_SHIFT: "Shift", VK_MENU: "Alt",
    VK_LWIN: "Win", VK_RWIN: "Win",
})


def _vk_name(vk: int) -> str:
    return _VK_NAMES.get(vk, f"VK_{vk:#x}")


# ---------------------------------------------------------------------------
# Win32 structures — must match the native INPUT struct exactly.
# The union has three members (mouse, keyboard, hardware) and the
# largest determines the size.  We define all three to be safe.
# ---------------------------------------------------------------------------


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    )


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    )


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = (
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    )


class _INPUT_UNION(ctypes.Union):
    _fields_ = (
        ("mouse", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hardware", _HARDWAREINPUT),
    )


class _INPUT(ctypes.Structure):
    _anonymous_ = ("_anon",)
    _fields_ = (
        ("type", wintypes.DWORD),
        ("_anon", _INPUT_UNION),
    )


MAPVK_VK_TO_VSC_EX = 4


def _vk_to_scan(vk: int) -> tuple[int, bool]:
    """
    Translate a virtual key into the scan code a real keyboard would send.

    Chromium/Electron applications build ``KeyboardEvent.code`` from the scan
    code, so a key event without one arrives with an empty ``code`` and never
    matches a shortcut registered as e.g. ``KeyP``.  Windows encodes extended
    keys (arrows, Home/End, numpad Divide…) as 0xE0xx here, which also needs
    the KEYEVENTF_EXTENDEDKEY flag.
    """
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC_EX)
    if scan > 0xFF:
        return scan & 0xFF, True
    return scan, False


def _send_key(vk: int, down: bool = True) -> int:
    """
    Send a single key event via SendInput.
    Returns the number of events successfully inserted (0 = failure).
    """
    scan, extended = _vk_to_scan(vk)

    inp = _INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki.wVk = vk
    inp.ki.wScan = scan
    flags = 0 if down else KEYEVENTF_KEYUP
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    inp.ki.dwFlags = flags
    inp.ki.time = 0
    inp.ki.dwExtraInfo = ctypes.pointer(wintypes.ULONG(0))

    result = ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
    if result == 0:
        err = ctypes.windll.kernel32.GetLastError()
        logger.error("SendInput FAILED for %s (down=%s): returned 0, GetLastError=%s",
                     _vk_name(vk), down, err)
    return result


def _send_unicode_char(ch: str) -> int:
    """Send a unicode character via SendInput."""
    scan = ord(ch)
    inputs = (_INPUT * 2)()

    inputs[0].type = INPUT_KEYBOARD
    inputs[0].ki.wVk = 0
    inputs[0].ki.wScan = scan
    inputs[0].ki.dwFlags = KEYEVENTF_UNICODE
    inputs[0].ki.time = 0
    inputs[0].ki.dwExtraInfo = ctypes.pointer(wintypes.ULONG(0))

    inputs[1].type = INPUT_KEYBOARD
    inputs[1].ki.wVk = 0
    inputs[1].ki.wScan = scan
    inputs[1].ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
    inputs[1].ki.time = 0
    inputs[1].ki.dwExtraInfo = ctypes.pointer(wintypes.ULONG(0))

    result = ctypes.windll.user32.SendInput(2, inputs, ctypes.sizeof(inputs[0]))
    if result == 0:
        err = ctypes.windll.kernel32.GetLastError()
        logger.error("SendInput FAILED for unicode char '%s': returned 0, GetLastError=%s", ch, err)
    return result


# ---------------------------------------------------------------------------
# Key combination parsing and sending
# ---------------------------------------------------------------------------

def _parse_key_combo(combo: str) -> tuple[list[int], int]:
    """Parse "ctrl+shift+s" → ([VK_CONTROL, VK_SHIFT], ord('S'))."""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        return [], 0

    modifiers: list[int] = []
    main_key: str = ""

    for part in parts:
        if part in _MODIFIER_MAP:
            modifiers.append(_MODIFIER_MAP[part])
        elif part in _KEY_MAP:
            main_key = part
        elif len(part) == 1:
            main_key = part
        else:
            logger.warning("Unknown key: %s", part)

    main_vk = _KEY_MAP.get(main_key, 0)
    if not main_vk and len(main_key) == 1:
        main_vk = ord(main_key.upper())

    return modifiers, main_vk


def _press_key_combo(combo: str) -> None:
    """
    Press a key combination: hold modifiers, press main key, release all.
    Logs every SendInput call.
    """
    modifiers, main_vk = _parse_key_combo(combo)
    if main_vk == 0 and not modifiers:
        logger.warning("press_key_combo: no valid keys in '%s'", combo)
        return

    mod_names = [_vk_name(m) for m in modifiers]
    logger.info("  Sending combo '%s' → modifiers=[%s] main=%s",
                combo, ", ".join(mod_names), _vk_name(main_vk))

    # Press modifiers down
    for mod_vk in modifiers:
        r = _send_key(mod_vk, down=True)
        logger.debug("    down %s → SendInput returned %d", _vk_name(mod_vk), r)
        time.sleep(0.02)

    # Press and release main key
    if main_vk:
        r = _send_key(main_vk, down=True)
        logger.debug("    down %s → SendInput returned %d", _vk_name(main_vk), r)
        time.sleep(0.02)
        r = _send_key(main_vk, down=False)
        logger.debug("    up   %s → SendInput returned %d", _vk_name(main_vk), r)

    # Release modifiers (reverse order)
    for mod_vk in reversed(modifiers):
        r = _send_key(mod_vk, down=False)
        logger.debug("    up   %s → SendInput returned %d", _vk_name(mod_vk), r)
        time.sleep(0.02)


def _type_text(text: str) -> None:
    """Type a literal string character by character."""
    logger.info("  Typing text: '%s' (%d chars)", text, len(text))
    for ch in text:
        _send_unicode_char(ch)
        time.sleep(0.01)


# ---------------------------------------------------------------------------
# Mouse, held keys, raw virtual keys, clipboard paste
# ---------------------------------------------------------------------------

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
WHEEL_DELTA = 120

_BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def _cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _set_cursor(x: int, y: int) -> bool:
    return bool(ctypes.windll.user32.SetCursorPos(int(x), int(y)))


def _mouse_click(button: str = "left", coords: tuple[int, int] | None = None) -> bool:
    """Click at the current cursor, or at *coords* (cursor is put back)."""
    down, up = _BUTTON_FLAGS.get(button, _BUTTON_FLAGS["left"])
    previous = None
    if coords is not None:
        previous = _cursor_pos()
        if not _set_cursor(*coords):
            logger.warning("  could not move the cursor to %s", coords)
        time.sleep(0.02)
    user32 = ctypes.windll.user32
    user32.mouse_event(down, 0, 0, 0, 0)
    time.sleep(0.01)
    user32.mouse_event(up, 0, 0, 0, 0)
    logger.info("  clicked %s at %s", button, coords or _cursor_pos())
    if previous is not None:
        time.sleep(0.02)
        _set_cursor(*previous)
    return True


def _mouse_wheel(direction: str, count: int = 3) -> bool:
    delta = WHEEL_DELTA * max(1, count) * (1 if direction == "up" else -1)
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
    logger.info("  scrolled %s ×%d", direction, count)
    return True


def _combo_vks(combo: str) -> list[int]:
    """Modifiers first, then the main key (empty for modifier-only combos)."""
    modifiers, main_vk = _parse_key_combo(combo)
    vks = list(modifiers)
    if main_vk:
        vks.append(main_vk)
    return vks


def _hold_keys(combo: str) -> bool:
    for vk in _combo_vks(combo):
        _send_key(vk, down=True)
        time.sleep(0.02)
    logger.info("  holding %s", combo)
    return True


def _release_keys(combo: str) -> bool:
    for vk in reversed(_combo_vks(combo)):
        _send_key(vk, down=False)
        time.sleep(0.02)
    logger.info("  released %s", combo)
    return True


def _press_vk_code(vk: int) -> bool:
    _send_key(vk, down=True)
    time.sleep(0.02)
    _send_key(vk, down=False)
    logger.info("  pressed VK %#x (%s)", vk, _vk_name(vk))
    return True


def _paste_text(text: str, settle: float = 0.2) -> bool:
    """Put *text* on the clipboard, press Ctrl+V, then restore the clipboard."""
    from . import clipboard_util

    snapshot = clipboard_util.snapshot()
    if not clipboard_util.set_text(text):
        logger.error("  clipboard paste failed: could not set the clipboard")
        return False
    time.sleep(0.02)
    _press_key_combo("ctrl+v")
    # Give the target app time to read the clipboard before we put the old
    # content back — a paste is usually instant, but not always.
    time.sleep(settle)
    restored = clipboard_util.restore(snapshot)
    if not restored:
        logger.warning(
            "  clipboard restored only partially (%d format(s) saved)",
            len(snapshot.formats) if snapshot else 0,
        )
    logger.info("  pasted %d chars via the clipboard", len(text))
    return True


# ---------------------------------------------------------------------------
# Window info helpers
# ---------------------------------------------------------------------------

class _RECT(ctypes.Structure):
    _fields_ = (
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    )


def _get_window_desc(hwnd: int) -> str:
    """Return a human-readable description of a window for logging."""
    if not hwnd:
        return "<null>"
    if not ctypes.windll.user32.IsWindow(hwnd):
        return f"<invalid hwnd={hwnd}>"

    user32 = ctypes.windll.user32
    # Title
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1) if length else ctypes.create_unicode_buffer(1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value

    # Class
    cls_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls_buf, 256)
    cls = cls_buf.value

    # Exe
    exe_name = ""
    try:
        import win32process
        import psutil
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        exe_name = psutil.Process(pid).name()
    except Exception:
        pass

    visible = bool(user32.IsWindowVisible(hwnd))
    fg = user32.GetForegroundWindow()
    is_fg = (fg == hwnd)

    return f"hwnd={hwnd} exe={exe_name} class={cls} title='{title}' visible={visible} is_foreground={is_fg}"


# ---------------------------------------------------------------------------
# Double Commander — send internal commands (cm_Xxx) to a running DC
# ---------------------------------------------------------------------------
#
# Double Commander has no command line switch / IPC message for internal
# commands, but its own command line *does* execute them: text typed there is
# split into command + params and handed to
# ``frmMain.Commands.Commands.ExecuteCommand`` before any external program is
# started (ushellexecute.pas).  So we focus DC's command line (Shift+F2 =
# cm_FocusCmdLine), verify the focus really is the command line's Edit control
# (otherwise the text would trigger DC's quick search and wreck the panel),
# and type ``cm_Xxx [params]`` + Enter.

DC_MAIN_CLASS = "TTOTAL_CMD"
DC_CMDLINE_HOTKEY = "shift+f2"  # DC default binding of cm_FocusCmdLine
_GA_ROOT = 2


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", _RECT),
    )


def _window_class(hwnd: int) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _focus_info():
    """GetGUIThreadInfo for the foreground thread (gives hwndFocus)."""
    user32 = ctypes.windll.user32
    fg = user32.GetForegroundWindow()
    if not fg:
        return None
    tid = user32.GetWindowThreadProcessId(fg, None)
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(_GUITHREADINFO)
    if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return None
    return info


def find_dc_main_window(hwnd: int) -> int:
    """Return Double Commander's main window (class ``TTOTAL_CMD``) for *hwnd*."""
    user32 = ctypes.windll.user32
    if not hwnd:
        return 0

    # 1) The tracked window may be a DC child window (panel, dialog): walk up.
    cur, depth = hwnd, 0
    while cur and depth < 16:
        if _window_class(cur) == DC_MAIN_CLASS:
            return cur
        cur = user32.GetParent(cur)
        depth += 1

    # 2) Otherwise look for a TTOTAL_CMD window of the same process.
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(h, _lparam):
        if _window_class(h) == DC_MAIN_CLASS:
            h_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(h_pid))
            if h_pid.value == pid.value:
                found.append(h)
                return False
        return True

    user32.EnumWindows(_cb, 0)
    return found[0] if found else 0


def _dc_command_line_edit(main_hwnd: int) -> int:
    """Return DC's command-line Edit control (the child of an LCLComboBox)."""
    user32 = ctypes.windll.user32
    edits: list[tuple[int, int]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(h, _lparam):
        if _window_class(h) == "Edit" and user32.IsWindowVisible(h):
            parent_cls = _window_class(user32.GetParent(h))
            # Prefer the Edit inside the ComboBox — that is the command line.
            edits.append((0 if parent_cls == "LCLComboBox" else 1, h))
        return True

    user32.EnumChildWindows(main_hwnd, _cb, 0)
    if not edits:
        return 0
    edits.sort()
    return edits[0][1]


def _click_control(hwnd: int) -> None:
    """Click the middle of a control with posted mouse messages."""
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return
    x, y = max(1, rect.right // 2), max(1, rect.bottom // 2)
    lp = (y << 16) | (x & 0xFFFF)
    user32.PostMessageW(hwnd, 0x0200, 0, lp)   # WM_MOUSEMOVE
    user32.PostMessageW(hwnd, 0x0201, 1, lp)   # WM_LBUTTONDOWN (MK_LBUTTON)
    user32.PostMessageW(hwnd, 0x0202, 0, lp)   # WM_LBUTTONUP


def _force_focus(target: int, main_hwnd: int) -> None:
    """SetFocus on a control of another process (AttachThreadInput trick)."""
    user32 = ctypes.windll.user32
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None)
    target_tid = user32.GetWindowThreadProcessId(target, None)
    attached = False
    try:
        if fg_tid != target_tid and user32.AttachThreadInput(fg_tid, target_tid, True):
            attached = True
        user32.SetFocus(target)
    finally:
        if attached:
            user32.AttachThreadInput(fg_tid, target_tid, False)


def _focus_is_dc_command_line(main_hwnd: int) -> int:
    """Return the focused hwnd if it is DC's command line, else 0."""
    info = _focus_info()
    focus = info.hwndFocus if info else 0
    if not focus:
        return 0
    if _window_class(focus) != "Edit":
        return 0
    if ctypes.windll.user32.GetAncestor(focus, _GA_ROOT) != main_hwnd:
        return 0
    return focus


def _focus_dc_command_line(
    main_hwnd: int, hotkey: str = DC_CMDLINE_HOTKEY, timeout: float = 0.8
) -> int:
    """Focus DC's command line; return the Edit control's hwnd or 0.

    Tries, in order: the cm_FocusCmdLine hotkey, a click on the Edit control,
    and SetFocus via AttachThreadInput.  Aborts (returns 0) rather than typing
    into the wrong control — that would trigger DC's quick search.
    """
    user32 = ctypes.windll.user32

    focused = _focus_is_dc_command_line(main_hwnd)
    if focused:
        logger.info("  DC command line already focused (hwnd=%s)", focused)
        return focused

    edit = _dc_command_line_edit(main_hwnd)
    strategies = [
        ("hotkey " + hotkey, lambda: _press_key_combo(hotkey), 0.4),
        ("click on command line", lambda: _click_control(edit), 0.6),
        ("SetFocus", lambda: _force_focus(edit, main_hwnd), 0.4),
    ]

    for name, action, wait in strategies:
        if name.startswith("click") or name == "SetFocus":
            if not edit:
                logger.warning("  no command-line Edit control found — skipping %s", name)
                continue
        logger.info("  focusing DC command line via %s", name)
        try:
            action()
        except Exception:
            logger.exception("  strategy '%s' raised", name)
            continue

        deadline = time.time() + min(timeout, wait)
        while time.time() < deadline:
            focused = _focus_is_dc_command_line(main_hwnd)
            if focused:
                logger.info("  DC command line focused (hwnd=%s, via %s)", focused, name)
                return focused
            time.sleep(0.05)

        info = _focus_info()
        logger.warning(
            "  %s did not focus the command line (fg=%s, focus=%s class=%s)",
            name,
            _get_window_desc(user32.GetForegroundWindow()),
            getattr(info, "hwndFocus", 0),
            _window_class(getattr(info, "hwndFocus", 0) or 0),
        )

    return 0


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _top_level_windows(pid: int) -> set[int]:
    """Visible top-level windows that belong to *pid*."""
    user32 = ctypes.windll.user32
    found: set[int] = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        h_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(h_pid))
        if h_pid.value == pid and user32.IsWindowVisible(hwnd):
            found.add(hwnd)
        return True

    user32.EnumWindows(_cb, 0)
    return found


def _focus_new_window(pid: int, before: set[int], timeout: float = 0.8) -> int:
    """Bring a window that a command just opened to the front.

    Several internal commands (Options, Find, MultiRename, ...) open a
    *modeless* form.  When such a command runs from the command line, LCL
    creates the form but does not activate it, so it appears behind the main
    window.  Wait for it to exist and activate it ourselves.
    """
    deadline = time.time() + timeout
    new = 0
    while time.time() < deadline and not new:
        fresh = _top_level_windows(pid) - before
        if fresh:
            new = sorted(fresh)[0]
            break
        time.sleep(0.04)

    if not new:
        return 0

    logger.info("  the command opened a window: %s — bringing it to the front", _get_window_desc(new))
    for _ in range(3):
        activate_window(new, timeout=0.4)
        if ctypes.windll.user32.GetForegroundWindow() == new:
            # Flow Launcher hides itself right after the action starts and can
            # hand focus back to the main window a moment later — hold the new
            # window in front for a beat instead of returning immediately.
            guard_until = time.time() + 0.3
            while time.time() < guard_until:
                time.sleep(0.1)
                if ctypes.windll.user32.GetForegroundWindow() != new:
                    activate_window(new, timeout=0.3)
            return new
        time.sleep(0.15)
    logger.warning("  could not bring the new window to the front (fg = %s)",
                   _get_window_desc(ctypes.windll.user32.GetForegroundWindow()))
    return new


def execute_dc_command(
    hwnd: int, command: str, params: str = "", hotkey: str = DC_CMDLINE_HOTKEY
) -> bool:
    """Run a Double Commander internal command (``cm_Xxx``) in the running DC.

    ``params`` is appended verbatim after the command name, exactly as if it
    had been typed into DC's command line (use quotes for arguments that
    contain spaces).
    """
    command = (command or "").strip()
    if not command:
        logger.error("execute_dc_command: empty command")
        return False

    text = command if not params else f"{command} {params}"
    main = find_dc_main_window(hwnd)
    if not main:
        logger.error(
            "execute_dc_command: no Double Commander window found for hwnd=%s (%s)",
            hwnd, _get_window_desc(hwnd),
        )
        return False

    logger.info("DC command: '%s' → main window %s", text, _get_window_desc(main))
    if not activate_window(main):
        logger.warning("  could not activate the DC main window — trying anyway")
    time.sleep(0.05)

    if not _focus_dc_command_line(main, hotkey):
        logger.error(
            "  DC command line not focused — aborting; typing would hit the wrong control"
        )
        return False

    _press_key_combo("ctrl+a")
    _type_text(text)
    time.sleep(0.05)

    # Snapshot the process's windows so we can spot a dialog the command opens.
    pid = _window_pid(main)
    before = _top_level_windows(pid)

    _press_key_combo("enter")
    logger.info(
        "DC command sent: '%s' (fg now = %s)",
        text, _get_window_desc(ctypes.windll.user32.GetForegroundWindow()),
    )
    _focus_new_window(pid, before)
    return True


# ---------------------------------------------------------------------------
# Win32 menu commands — PostMessage(WM_COMMAND, id)
# ---------------------------------------------------------------------------

WM_COMMAND = 0x0111


def execute_menu_command(hwnd: int, menu_id: int) -> bool:
    """Send a menu item to *hwnd* as ``WM_COMMAND``.

    This is how commands are delivered to programs that expose a normal Win32
    menu — and also to programs that draw their own menu bar but still handle
    their menu ids in ``WM_COMMAND`` (WinMerge, for example).  Ids come from
    ``tools/dump_menus.py``.

    The window is activated first so that the program's command is applied to
    the window the user was looking at, and a dialog opened by the command is
    brought to the front (see :func:`_focus_new_window`).
    """
    if not menu_id:
        logger.error("execute_menu_command: no menu id given")
        return False
    if not hwnd:
        logger.error("execute_menu_command: no target window")
        return False

    pid = _window_pid(hwnd)
    before = _top_level_windows(pid)

    if not activate_window(hwnd):
        logger.warning("  could not activate the target window — posting anyway")
    time.sleep(0.05)

    user32 = ctypes.windll.user32
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    ok = bool(user32.PostMessageW(hwnd, WM_COMMAND, menu_id, 0))
    logger.info(
        "Menu command %s → %s: posted=%s", menu_id, _get_window_desc(hwnd), ok,
    )
    if not ok:
        logger.error("  PostMessage(WM_COMMAND) failed: %s", ctypes.get_last_error())
        return False

    _focus_new_window(pid, before)
    return True


# ---------------------------------------------------------------------------
# Window activation
# ---------------------------------------------------------------------------

def activate_window(hwnd: int, timeout: float = 1.0) -> bool:
    """
    Bring *hwnd* to the foreground, waiting until it actually *is*
    the foreground window (or *timeout* seconds elapse).
    """
    user32 = ctypes.windll.user32

    if not hwnd or not user32.IsWindow(hwnd):
        logger.error("activate_window: invalid hwnd %s", hwnd)
        return False

    logger.info("activate_window: target = %s", _get_window_desc(hwnd))
    logger.info("activate_window: current foreground = %s", _get_window_desc(user32.GetForegroundWindow()))

    SW_RESTORE = 9
    SW_SHOW = 5

    # Restore if minimized
    if user32.IsIconic(hwnd):
        logger.info("  Window is minimized, restoring...")
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)

    time.sleep(0.05)

    # Check if already foreground
    fg_before = user32.GetForegroundWindow()
    if fg_before == hwnd:
        logger.info("  Already foreground — success")
        return True

    # Attempt 1: direct SetForegroundWindow
    logger.info("  Attempt 1: direct SetForegroundWindow")
    result = user32.SetForegroundWindow(hwnd)
    time.sleep(0.1)
    fg_after = user32.GetForegroundWindow()
    logger.info("    SetForegroundWindow returned %s, fg now = %s", result, _get_window_desc(fg_after))
    if fg_after == hwnd:
        logger.info("  Success on attempt 1")
        return True

    # Attempt 2: AttachThreadInput (most reliable for cross-process)
    logger.info("  Attempt 2: AttachThreadInput")
    try:
        import win32process

        fg_tid = 0
        if fg_after:
            fg_tid, _ = win32process.GetWindowThreadProcessId(fg_after)
        target_tid, _ = win32process.GetWindowThreadProcessId(hwnd)
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()

        logger.info("    fg_tid=%s, target_tid=%s, cur_tid=%s", fg_tid, target_tid, cur_tid)

        if fg_tid and fg_tid != target_tid:
            r = user32.AttachThreadInput(fg_tid, target_tid, True)
            logger.info("    AttachThreadInput(fg→target) = %s", r)
        if cur_tid != target_tid:
            r = user32.AttachThreadInput(cur_tid, target_tid, True)
            logger.info("    AttachThreadInput(cur→target) = %s", r)

        try:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            user32.BringWindowToTop(hwnd)
            r = user32.SetForegroundWindow(hwnd)
            logger.info("    SetForegroundWindow after attach = %s", r)

            deadline = time.time() + timeout
            while time.time() < deadline:
                fg = user32.GetForegroundWindow()
                if fg == hwnd:
                    break
                time.sleep(0.03)
        finally:
            if fg_tid and fg_tid != target_tid:
                user32.AttachThreadInput(fg_tid, target_tid, False)
            if cur_tid != target_tid:
                user32.AttachThreadInput(cur_tid, target_tid, False)

        fg_final = user32.GetForegroundWindow()
        if fg_final == hwnd:
            logger.info("  Success on attempt 2, fg = %s", _get_window_desc(fg_final))
            time.sleep(0.05)
            return True
        else:
            logger.warning("  Attempt 2 failed, fg = %s", _get_window_desc(fg_final))
    except Exception as e:
        logger.error("  Attempt 2 exception: %s", e, exc_info=True)

    # Attempt 3: ALT key trick (releases the foreground lock)
    logger.info("  Attempt 3: ALT key trick")
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.05)
    user32.SetForegroundWindow(hwnd)

    deadline = time.time() + 0.3
    while time.time() < deadline:
        if user32.GetForegroundWindow() == hwnd:
            logger.info("  Success on attempt 3")
            time.sleep(0.05)
            return True
        time.sleep(0.03)

    logger.error("  ALL ATTEMPTS FAILED. Target=%s, current_fg=%s",
                 _get_window_desc(hwnd), _get_window_desc(user32.GetForegroundWindow()))
    return False


def _minimize_flow_launcher_windows() -> None:
    """Find and minimize any visible Flow Launcher windows."""
    user32 = ctypes.windll.user32

    def _enum_callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True

        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        cls = buf.value

        flow_classes = {
            "Flow.Launcher.Wpf.MainWindow",
            "Flow.Launcher.Wpf.SettingsWindow",
        }
        if cls in flow_classes:
            user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            logger.info("Minimized FL window: %s", _get_window_desc(hwnd))
            return True

        try:
            import win32process
            import psutil
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            proc_name = psutil.Process(pid).name().lower()
            if proc_name in ("flow.launcher.exe", "flowlauncher.exe"):
                # Get title for logging
                length = user32.GetWindowTextLengthW(hwnd)
                tbuf = ctypes.create_unicode_buffer(length + 1) if length else ctypes.create_unicode_buffer(1)
                user32.GetWindowTextW(hwnd, tbuf, length + 1)
                if tbuf.value:  # Only minimize if it has a title (the main window)
                    user32.ShowWindow(hwnd, 6)
                    logger.info("Minimized FL process window: %s", _get_window_desc(hwnd))
        except Exception:
            pass

        return True

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows(EnumWindowsProc(_enum_callback), 0)


# ---------------------------------------------------------------------------
# Action execution
# ---------------------------------------------------------------------------

def execute_step(step: KeyStep, hwnd: int = 0) -> bool:
    """Run one step of a key action.  Returns False if it could not run."""
    verb = step.verb
    value = step.value

    if verb == "keys":
        logger.info("  Step: key combo '%s'%s", value, f" ×{step.repeat}" if step.repeat > 1 else "")
        _press_key_combo(value)
        return True

    if verb == "type":
        logger.info("  Step: type text '%s'", value)
        _type_text(value)
        return True

    if verb == "paste":
        if not value:
            # Bare "@paste": paste whatever is already on the clipboard and
            # leave it alone — nothing is written, so nothing needs restoring.
            logger.info("  Step: paste the current clipboard (Ctrl+V)")
            _press_key_combo("ctrl+v")
            return True
        logger.info("  Step: paste text (%d chars) via clipboard", len(value))
        return _paste_text(value)

    if verb == "clip":
        from . import clipboard_util

        logger.info("  Step: clipboard ← '%s'", value[:60])
        return clipboard_util.set_text(value)

    if verb == "wait":
        seconds = float(value or 0)
        logger.info("  Step: wait %.3fs", seconds)
        time.sleep(max(0.0, seconds))
        return True

    if verb == "hold":
        return _hold_keys(value)

    if verb == "release":
        return _release_keys(value)

    if verb == "click":
        button, _, coords = value.partition(":")
        point = None
        if coords:
            x, y = coords.split(",")
            point = (int(x), int(y))
        return _mouse_click(button or "left", point)

    if verb == "move":
        x, y = value.split(",")
        ok = _set_cursor(int(x), int(y))
        logger.info("  Step: cursor → (%s, %s) (%s)", x, y, ok)
        return ok

    if verb == "wheel":
        direction, _, count = value.partition(":")
        return _mouse_wheel(direction or "down", int(count or 3))

    if verb == "vk":
        from . import vkeys

        try:
            return _press_vk_code(vkeys.resolve_vk(value))
        except KeyError:
            logger.error("  Step: unknown virtual key %r", value)
            return False

    if verb == "menu":
        from .command_config import _parse_menu_id

        try:
            menu_id = _parse_menu_id(value)
        except ValueError as exc:
            logger.error("  Step: %s", exc)
            return False
        target = hwnd or ctypes.windll.user32.GetForegroundWindow()
        logger.info("  Step: menu command %s → %s", menu_id, _get_window_desc(target))
        return execute_menu_command(target, menu_id)

    logger.error("  Step: unknown verb %r (value=%r)", verb, value)
    return False


def execute_key_sequence(sequence: list[KeyStep], hwnd: int = 0) -> None:
    """Execute a list of steps with their configured delays.

    *hwnd* is the window the sequence belongs to; ``@menu:<id>`` steps are
    posted to it (other verbs go to whatever window is focused at the time).
    """
    fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
    logger.info("execute_key_sequence: starting (current fg = %s)", _get_window_desc(fg_hwnd))
    logger.info("execute_key_sequence: %d steps", len(sequence))

    for i, step in enumerate(sequence):
        fg = ctypes.windll.user32.GetForegroundWindow()
        logger.info("  Step %d: before send, fg = %s", i, _get_window_desc(fg))

        repeats = step.repeat if step.verb not in ("wait",) else 1
        for n in range(max(1, repeats)):
            try:
                if not execute_step(step, hwnd):
                    logger.warning("  Step %d (%s) reported failure", i, step.verb)
                    break
            except Exception:
                # One broken step must not silently kill the whole action
                # (that is how the KeyStep refactor went unnoticed once).
                logger.exception("  Step %d (%s) raised", i, step.verb)
                break
            if n + 1 < repeats:
                time.sleep(0.02)

        if step.delay_after > 0:
            time.sleep(step.delay_after)

    logger.info("execute_key_sequence: done (final fg = %s)",
                _get_window_desc(ctypes.windll.user32.GetForegroundWindow()))


def execute_python(code: str, hwnd: int = 0, module: str = "") -> Any:
    """Execute Python code in a controlled namespace."""
    import win32gui
    import win32con

    logger.info("execute_python: hwnd=%s, code_len=%d, module='%s'", hwnd, len(code), module)
    logger.info("execute_python: code:\n%s", code)

    namespace = {
        "hwnd": hwnd,
        "win32gui": win32gui,
        "win32con": win32con,
        "ctypes": ctypes,
        "time": time,
        "os": os,
        "sys": __import__("sys"),
        "subprocess": __import__("subprocess"),
        "activate_window": lambda h: activate_window(h),
        "send_keys": lambda combo: _press_key_combo(combo),
        "type_text": lambda text: _type_text(text),
    }

    if module:
        try:
            mod = importlib.import_module(module)
            namespace["mod"] = mod
        except Exception as e:
            logger.error("Failed to import module %s: %s", module, e)

    if code:
        try:
            exec(compile(code, "<flow_commander_script>", "exec"), namespace)
            return namespace.get("result")
        except Exception as e:
            logger.error("Python action error: %s", e, exc_info=True)
            try:
                win32gui.MessageBox(0, f"Script error: {e}", "Flow Commander", 0)
            except Exception:
                pass


def execute_action(
    action: Action,
    hwnd: int,
    *,
    dc_cmdline_hotkey: str = DC_CMDLINE_HOTKEY,
) -> bool:
    """
    Execute a full Action against window *hwnd*.

    Steps:
      1. Log the action details.
      2. Minimize any Flow Launcher windows.
      3. Activate the target window.
      4. Verify the target is foreground before sending keys.
      5. Send keystrokes / run script.
    """
    if not action:
        logger.error("execute_action: no action provided")
        return False

    logger.info("=" * 60)
    logger.info("EXECUTE ACTION: hwnd=%s", hwnd)
    logger.info("  Target window: %s", _get_window_desc(hwnd))
    logger.info("  Action type: %s", action.action_type)

    if action.action_type == "keys":
        logger.info("  Sequence (%d steps):", len(action.sequence))
        for i, step in enumerate(action.sequence):
            logger.info(
                "    [%d] verb=%s value=%r repeat=%d delay_after=%.2f",
                i, step.verb, step.value, step.repeat, step.delay_after,
            )
    elif action.action_type == "python":
        logger.info("  Code length: %d chars", len(action.code))
    elif action.action_type == "dc":
        logger.info("  DC command: '%s' params=%r", action.dc_command, action.dc_params)
    elif action.action_type == "menu":
        logger.info("  Menu command id: %s", action.menu_id)

    # Step 1: minimize Flow Launcher panel
    logger.info("Step 1: Minimizing Flow Launcher windows...")
    _minimize_flow_launcher_windows()
    time.sleep(0.1)

    # Step 2: activate the target window
    logger.info("Step 2: Activating target window...")
    if hwnd:
        activated = activate_window(hwnd)
        logger.info("  activate_window returned: %s", activated)
        if not activated:
            logger.warning("  Could not activate target — will try to send keys anyway")
    else:
        logger.warning("  No hwnd provided — sending keys to whatever is foreground")

    # Step 3: verify foreground
    if action.action_type == "keys":
        fg = ctypes.windll.user32.GetForegroundWindow()
        logger.info("Step 3: Verifying foreground (target=%s, actual=%s, match=%s)",
                    hwnd, fg, hwnd == fg)
        if hwnd and fg != hwnd:
            logger.warning("  Foreground mismatch! Keys may go to wrong window.")
            logger.warning("  Retrying activation with longer timeout...")
            time.sleep(0.2)
            activate_window(hwnd, timeout=1.5)
            fg = ctypes.windll.user32.GetForegroundWindow()
            logger.info("  After retry: target=%s, actual=%s, match=%s", hwnd, fg, hwnd == fg)

    # Step 4: execute
    logger.info("Step 4: Executing action...")
    if action.action_type == "python":
        execute_python(action.code, hwnd=hwnd, module=action.module)
        logger.info("execute_action: python action complete")
        return True

    if action.action_type == "keys":
        execute_key_sequence(action.sequence, hwnd)
        logger.info("execute_action: key sequence complete")
        return True

    if action.action_type == "dc":
        ok = execute_dc_command(
            hwnd,
            action.dc_command,
            action.dc_params,
            hotkey=dc_cmdline_hotkey or DC_CMDLINE_HOTKEY,
        )
        logger.info("execute_action: DC command complete, success=%s", ok)
        return ok

    if action.action_type == "menu":
        ok = execute_menu_command(hwnd, action.menu_id)
        logger.info("execute_action: menu command complete, success=%s", ok)
        return ok

    logger.error("Unknown action type: %s", action.action_type)
    return False
