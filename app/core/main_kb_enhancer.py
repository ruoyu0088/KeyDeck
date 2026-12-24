"""Main-keyboard enhancement engine (complete port of keys2.ahk + hotstrings.ahk).

Runs strictly on the main keyboard (local mode). All features are individually
toggleable via EnhancementsConfig (saved in configs/enhancements.toml).
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

from .enhancements_config import EnhancementsConfig
from .keymap import (
    HookKey,
    KeyAction,
    MEDIA_VKS,
    VK_LCONTROL,
    VK_LMENU,
    VK_LSHIFT,
    VK_LWIN,
    WindowInfo,
)

LLKHF_EXTENDED = 0x01

VK_F13 = 0x7C
VK_RETURN = 0x0D
VK_ESC = 0x1B
VK_SPACE = 0x20
VK_BACK = 0x08
VK_TAB = 0x09
VK_J = ord("J")

# Navigation map shared by F13 and NumpadEnter layers
_NAV_LAYER: dict[int, KeyAction] = {
    ord("I"): KeyAction(0x26, (), "up"),
    ord("K"): KeyAction(0x28, (), "down"),
    ord("J"): KeyAction(0x25, (), "left"),
    ord("L"): KeyAction(0x27, (), "right"),
    ord("U"): KeyAction(0x21, (), "pageup"),
    ord("O"): KeyAction(0x22, (), "pagedown"),
    ord("D"): KeyAction(0x24, (), "home"),
    ord("F"): KeyAction(0x23, (), "end"),
    ord("A"): KeyAction(0x7B, (VK_LCONTROL, VK_LSHIFT), "ctrl+shift+f12"),
}

_F13_FKEYS: dict[int, KeyAction] = {
    ord("1"): KeyAction(0x70, (), "f1"),
    ord("2"): KeyAction(0x71, (), "f2"),
    ord("3"): KeyAction(0x72, (), "f3"),
    ord("4"): KeyAction(0x73, (), "f4"),
    ord("5"): KeyAction(0x74, (), "f5"),
    ord("6"): KeyAction(0x75, (), "f6"),
    ord("7"): KeyAction(0x76, (), "f7"),
    ord("8"): KeyAction(0x77, (), "f8"),
    ord("9"): KeyAction(0x78, (), "f9"),
    ord("0"): KeyAction(0x79, (), "f10"),
    0xBD: KeyAction(0x7A, (), "f11"),  # -
    0xBB: KeyAction(0x7B, (), "f12"),  # =
}

# Roll-over letters preserved when typing fast after 'j'
_J_PASSTHROUGH_LETTERS: dict[int, str] = {
    ord(c.upper()): "j" + c for c in "acehilmnopsuxyz"
}

# Printable VK -> (normal, shift) for hotstring buffer tracking
_VK_CHAR_MAP: dict[int, tuple[str, str]] = {
    **{ord(c): (c.lower(), c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **{ord(d): (d, s) for d, s in zip("0123456789", ")!@#$%^&*(")},
    0xBA: (";", ":"),
    0xBB: ("=", "+"),
    0xBC: (",", "<"),
    0xBD: ("-", "_"),
    0xBE: (".", ">"),
    0xBF: ("/", "?"),
    0xC0: ("`", "~"),
    0xDB: ("[", "{"),
    0xDC: ("\\", "|"),
    0xDD: ("]", "}"),
    0xDE: ("'", '"'),
}

_CHATGPT_RE = re.compile(r"(^|- )ChatGPT\b", re.IGNORECASE)
_DEEPSEEK_RE = re.compile(r"DeepSeek\s*-|-\s*DeepSeek", re.IGNORECASE)


def _is_chatgpt(fg: WindowInfo) -> bool:
    return bool(fg.title and _CHATGPT_RE.search(fg.title))


def _is_deepseek(fg: WindowInfo) -> bool:
    return bool(fg.title and _DEEPSEEK_RE.search(fg.title))


def _is_double_commander(fg: WindowInfo) -> bool:
    return "double commander" in fg.title.casefold() or "doublecmd" in fg.process.casefold()


def _is_vscode(fg: WindowInfo) -> bool:
    return fg.process.casefold() == "code.exe"


def _is_jupyterlab(fg: WindowInfo) -> bool:
    return "jupyterlab - google chrome" in fg.title.casefold()


def _is_speedcrunch(fg: WindowInfo) -> bool:
    return "speedcrunch" in fg.title.casefold() or "speedcrunch" in fg.process.casefold()


def _is_win_settings(fg: WindowInfo) -> bool:
    return "設定" in fg.title and fg.class_name == "ApplicationFrameWindow"


class MainKeyboardEnhancer:
    """Implements F13/NumpadEnter/j layers, app hotkeys, JIS layout, and hotstrings."""

    def __init__(
        self,
        config: EnhancementsConfig,
        sender: Any,
        *,
        foreground_provider: Callable[[], WindowInfo],
        vk_down_provider: Callable[[int], bool],
        layout_getter: Callable[[], int] | None = None,
        layout_switcher: Callable[[str], bool] | None = None,
        on_toggle_ime_indicator: Callable[[], None] | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.config = config
        self.sender = sender
        self.foreground_provider = foreground_provider
        self.vk_down = vk_down_provider
        self.layout_getter = layout_getter
        self.layout_switcher = layout_switcher
        self.on_toggle_ime_indicator = on_toggle_ime_indicator
        self.on_log = on_log

        # Layer hold states
        self._f13_down = False
        self._f13_used = False
        self._f13_tick = 0.0

        self._np_enter_down = False
        self._np_enter_used = False

        self._j_down = False
        self._j_used = False
        self._j_tick = 0.0

        # Hotstring rolling text buffer
        self._hs_buf = ""

        # Track suppressed VKs so matching key-up can be swallowed cleanly
        self._swallowed_vks: set[int] = set()

    def update_config(self, config: EnhancementsConfig) -> None:
        with self._lock:
            self.config = config
            self._hs_buf = ""

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    def _shift_down(self) -> bool:
        return self.vk_down(0xA0) or self.vk_down(0xA1) or self.vk_down(0x10)

    def _ctrl_down(self) -> bool:
        return self.vk_down(0xA2) or self.vk_down(0xA3) or self.vk_down(0x11)

    def _rctrl_down(self) -> bool:
        return self.vk_down(0xA3)

    def _alt_down(self) -> bool:
        return self.vk_down(0xA4) or self.vk_down(0xA5) or self.vk_down(0x12)

    def _win_down(self) -> bool:
        return self.vk_down(0x5B) or self.vk_down(0x5C)

    # ---------------- Mouse middle-button hook (VS Code) ----------------
    def on_mouse_mbutton(self, down: bool) -> bool:
        with self._lock:
            cfg = self.config
        if not (cfg.app_hotkeys_enabled and cfg.vscode_mbutton_enabled and cfg.app_rules.get("vscode", True)):
            return False
        fg = self.foreground_provider()
        if not _is_vscode(fg):
            return False
        if down:
            self.sender.submit_mouse_dblclick()
            self.sender.submit(KeyAction(ord("F"), (VK_LCONTROL, VK_LSHIFT), "ctrl+shift+f"))
            self.sender.submit(KeyAction(VK_RETURN, (), "enter"))
            self._log("ok", "VSCODE", "中键 -> 双击选词并全局搜索")
        return True

    # ---------------- Keyboard hook entry ----------------
    def on_hook_key(self, event: HookKey, *, is_remote: bool, now: float | None = None) -> bool:
        """Process a main-keyboard hook event. Returns True to swallow."""
        if is_remote:
            return False
        if event.injected and event.vk not in MEDIA_VKS:
            return False

        now_s = time.perf_counter() if now is None else now
        with self._lock:
            cfg = self.config

        vk = event.vk
        is_ext = bool(event.flags & LLKHF_EXTENDED)

        # ---- 1. F13 layer ----
        if cfg.f13_layer_enabled:
            if vk == VK_F13:
                if event.down:
                    if not self._f13_down:
                        self._f13_down = True
                        self._f13_used = False
                        self._f13_tick = now_s
                    return True
                else:
                    was_used = self._f13_used
                    elapsed_ms = (now_s - self._f13_tick) * 1000.0
                    self._f13_down = False
                    self._f13_used = False
                    if not was_used and elapsed_ms <= cfg.f13_tap_ms:
                        if self.on_toggle_ime_indicator is not None:
                            self.on_toggle_ime_indicator()
                            self._log("info", "IME", "F13 短按 -> 切换输入法指示器显示/隐藏")
                    return True
            elif self._f13_down:
                return self._handle_f13_or_npenter_combo(event, is_f13=True, cfg=cfg)

        # ---- 2. NumpadEnter layer ----
        if cfg.numpad_enter_layer_enabled:
            if vk == VK_RETURN and is_ext:
                if event.down:
                    if not self._np_enter_down:
                        self._np_enter_down = True
                        self._np_enter_used = False
                    return True
                else:
                    was_used = self._np_enter_used
                    self._np_enter_down = False
                    self._np_enter_used = False
                    if not was_used:
                        self.sender.submit(KeyAction(VK_RETURN, (), "enter"))
                    return True
            elif self._np_enter_down:
                return self._handle_f13_or_npenter_combo(event, is_f13=False, cfg=cfg)

        # ---- 3. j-key dual-role macro layer ----
        if cfg.j_macro_enabled:
            if vk == VK_J and not self._ctrl_down() and not self._alt_down() and not self._win_down():
                if event.down:
                    if not self._j_down:
                        self._j_down = True
                        self._j_used = False
                        self._j_tick = now_s
                    return True
                else:
                    was_used = self._j_used
                    elapsed_ms = (now_s - self._j_tick) * 1000.0
                    self._j_down = False
                    self._j_used = False
                    if not was_used and elapsed_ms < cfg.j_tap_ms:
                        shift = self._shift_down()
                        ch = "J" if shift else "j"
                        # Use VK keystroke (with hardware scan code) so Chinese/Japanese IME receives it
                        self.sender.submit(KeyAction(VK_J, (VK_LSHIFT,) if shift else (), ch))
                        self._append_hotstring_char(ch)
                    return True
            elif self._j_down:
                return self._handle_j_combo(event)

        # Swallow matching UP for previously swallowed keys
        if not event.down:
            if vk in self._swallowed_vks:
                self._swallowed_vks.discard(vk)
                return True
            return False

        # ---- 4. App-specific hotkeys ----
        if cfg.app_hotkeys_enabled:
            if self._handle_app_hotkeys(event, cfg):
                self._swallowed_vks.add(vk)
                self._hs_buf = ""
                return True

        # ---- 5. Global Shift+Esc / Shift+Space / Ctrl+Space ----
        if cfg.space_esc_enabled:
            if vk == VK_ESC and self._shift_down() and not self._ctrl_down() and not self._alt_down():
                self.sender.submit_text("~")
                self._swallowed_vks.add(vk)
                self._hs_buf = ""
                return True
            if vk == VK_SPACE and self._shift_down() and not self._ctrl_down() and not self._alt_down():
                self.sender.submit(KeyAction(0x23, (), "end"))
                self._swallowed_vks.add(vk)
                self._hs_buf = ""
                return True
            if vk == VK_SPACE and self._ctrl_down() and not self._shift_down() and not self._alt_down():
                fg = self.foreground_provider()
                if not _is_double_commander(fg):
                    self.sender.submit(KeyAction(0x23, (), "end"))
                    self.sender.submit(KeyAction(VK_RETURN, (), "enter"))
                    self._swallowed_vks.add(vk)
                    self._hs_buf = ""
                    return True

        # ---- 6. Japanese JIS layout symbol remapping (default OFF) ----
        if cfg.japanese_layout_enabled:
            if self._handle_japanese_layout(event):
                self._swallowed_vks.add(vk)
                return True

        # ---- 7. Hotstrings text expansion ----
        if cfg.hotstrings_enabled:
            if self._handle_hotstrings(event, cfg):
                self._swallowed_vks.add(vk)
                return True

        return False

    # ---------------- Layer helpers ----------------
    def _handle_f13_or_npenter_combo(self, event: HookKey, *, is_f13: bool, cfg: EnhancementsConfig) -> bool:
        vk = event.vk
        if not event.down:
            if vk in self._swallowed_vks:
                self._swallowed_vks.discard(vk)
                return True
            return False

        act = _NAV_LAYER.get(vk)
        if act is None and is_f13:
            act = _F13_FKEYS.get(vk)

        if act is None and cfg.app_hotkeys_enabled:
            fg = self.foreground_provider()
            if vk == VK_SPACE:
                if cfg.app_rules.get("double_commander", True) and _is_double_commander(fg):
                    act = KeyAction(0x71, (VK_LSHIFT,), "shift+f2")
                elif cfg.app_rules.get("vscode", True) and _is_vscode(fg):
                    act = KeyAction(0x70, (), "f1")
            elif vk == ord("S") and cfg.app_rules.get("double_commander", True) and _is_double_commander(fg):
                act = KeyAction(0x76, (VK_LMENU,), "alt+f7")

        if act is not None:
            if is_f13:
                self._f13_used = True
            else:
                self._np_enter_used = True
            self.sender.submit(act)
            self._swallowed_vks.add(vk)
            self._hs_buf = ""
            return True
        return False

    def _handle_j_combo(self, event: HookKey) -> bool:
        vk = event.vk
        if not event.down:
            if vk in self._swallowed_vks:
                self._swallowed_vks.discard(vk)
                return True
            return False

        self._j_used = True
        self._hs_buf = ""

        if vk == ord("F"):
            self.sender.submit(KeyAction(0x27, (), "right"))
        elif vk == ord("D"):
            self.sender.submit(KeyAction(0x28, (), "down"))
        elif vk == ord("K"):
            if self._shift_down():
                self.sender.submit(KeyAction(VK_BACK, (VK_LCONTROL,), "ctrl+backspace"))
            else:
                self.sender.submit(KeyAction(VK_BACK, (), "backspace"))
        elif vk == ord("V"):
            self.sender.submit_text("=")
        elif vk == ord("B"):
            self.sender.submit_text("+")
        elif vk == ord("G"):
            self.sender.submit_text("-")
        elif vk == ord("W"):
            self.sender.submit_text("*")
        elif vk == VK_SPACE:
            self.sender.submit_text("_")
        elif vk == ord("R"):
            self.sender.submit_rich("(){left}")
        elif vk == ord("T"):
            self.sender.submit_rich("[]{left}")
        elif vk == ord("Q"):
            self.sender.submit_rich("{}{left}")
        elif vk == 0xC0 or event.scan == 0x29:  # SC029 / backtick
            self.sender.submit(KeyAction(0xDB, (VK_LCONTROL, VK_LMENU, VK_LSHIFT), "ctrl+alt+shift+["))
        elif vk == ord("1"):
            if self.layout_switcher:
                self.sender.submit_fn(lambda: self.layout_switcher("0804"))  # type: ignore[misc]
        elif vk == ord("2"):
            if self.layout_switcher:
                self.sender.submit_fn(lambda: self.layout_switcher("0409"))  # type: ignore[misc]
        elif vk == ord("3"):
            if self.layout_switcher:
                self.sender.submit_fn(lambda: self.layout_switcher("0411"))  # type: ignore[misc]
        elif vk == 0xBA:  # ;
            layout = self.layout_getter() if self.layout_getter else 0
            if (layout & 0xFFFF) == 0x0411 or layout == 68224017:
                self.sender.submit_scancode(0x29, (VK_LMENU,))
            else:
                self.sender.submit(KeyAction(0xA1, (), "rshift"))
        elif vk == VK_ESC:
            self.sender.submit_text("`")
        elif vk == 0x70:  # F1
            self.sender.submit(KeyAction(0x70, (VK_LCONTROL, VK_LMENU), "ctrl+alt+f1"))
        elif vk == 0x71:  # F2
            self.sender.submit(KeyAction(0x71, (VK_LCONTROL, VK_LMENU), "ctrl+alt+f2"))
        elif vk in _J_PASSTHROUGH_LETTERS:
            # Send as real VK keystrokes so Chinese IME composition (e.g. jia/jiu/ju) works
            self.sender.submit(KeyAction(VK_J, (), "j"))
            self.sender.submit(KeyAction(vk, (), chr(vk).lower()))
        else:
            return False

        self._swallowed_vks.add(vk)
        return True

    def _handle_app_hotkeys(self, event: HookKey, cfg: EnhancementsConfig) -> bool:
        vk = event.vk
        rules = cfg.app_rules

        # Fast-path: only query foreground window for VKs that actually have app rules
        if vk not in (
            0x70, ord("W"), VK_ESC, 0x26, 0x28, 0x27, 0x22, VK_SPACE,
            0xB3, 0xB0, 0xB1,
        ):
            return False

        fg = self.foreground_provider()

        # JupyterLab - Google Chrome
        if rules.get("jupyterlab", True) and _is_jupyterlab(fg):
            if vk == 0x70 and not self._ctrl_down() and not self._alt_down():
                self.sender.submit(KeyAction(ord("C"), (VK_LCONTROL, VK_LSHIFT), "ctrl+shift+c"))
                return True
            if vk == ord("W") and self._ctrl_down() and not self._shift_down() and not self._alt_down():
                self.sender.submit(KeyAction(ord("W"), (VK_LMENU,), "alt+w"))
                return True

        # SpeedCrunch & Windows Settings
        if vk == VK_ESC and not self._shift_down() and not self._ctrl_down() and not self._alt_down():
            if (rules.get("speedcrunch", True) and _is_speedcrunch(fg)) or (
                rules.get("win_settings", True) and _is_win_settings(fg)
            ):
                self.sender.submit(KeyAction(0x73, (VK_LMENU,), "alt+f4"))
                return True

        # Double Commander
        if rules.get("double_commander", True) and _is_double_commander(fg):
            if self._rctrl_down() and not self._alt_down():
                shift = self._shift_down()
                if vk == 0x26:  # Up
                    self.sender.submit(KeyAction(0x6B, (VK_LSHIFT,) if shift else (), "numpad_add"))
                    return True
                if vk == 0x28:  # Down
                    self.sender.submit(KeyAction(0x6D, (VK_LSHIFT,) if shift else (), "numpad_sub"))
                    return True
                if vk == 0x27 and not shift:  # Right
                    self.sender.submit(KeyAction(0x6A, (), "numpad_mult"))
                    return True
                if vk == 0x22 and not shift:  # PgDn
                    self.sender.submit(KeyAction(0x6D, (VK_LCONTROL,), "ctrl+numpad_sub"))
                    return True
            if vk == VK_SPACE and self._ctrl_down() and not self._shift_down() and not self._alt_down():
                self.sender.submit(KeyAction(0x71, (VK_LSHIFT,), "shift+f2"))
                return True

        # ChatGPT browser tab media keys
        if rules.get("chatgpt", True) and _is_chatgpt(fg):
            if vk == 0xB3:  # Media_Play_Pause
                self.sender.submit(KeyAction(ord("M"), (VK_LCONTROL, VK_LSHIFT), "ctrl+shift+m"))
                return True
            if vk == 0xB0:  # Media_Next
                self.sender.submit(KeyAction(VK_RETURN, (VK_LCONTROL,), "ctrl+enter"))
                return True

        # DeepSeek browser tab media keys
        if rules.get("deepseek", True) and _is_deepseek(fg):
            if vk == 0xB3:  # Media_Play_Pause
                self.sender.submit(KeyAction(0xBF, (VK_LCONTROL,), "ctrl+/"))
                self.sender.submit_sleep_ms(100)
                self.sender.submit(KeyAction(ord("H"), (VK_LWIN,), "win+h"))
                return True
            if vk == 0xB0:  # Media_Next
                self.sender.submit(KeyAction(VK_RETURN, (VK_LCONTROL,), "ctrl+enter"))
                return True
            if vk == 0xB1:  # Media_Prev
                self.sender.submit(KeyAction(VK_TAB, (VK_LSHIFT,), "shift+tab"))
                self.sender.submit(KeyAction(VK_TAB, (VK_LSHIFT,), "shift+tab"))
                return True

        return False

    def _handle_japanese_layout(self, event: HookKey) -> bool:
        vk = event.vk
        shift = self._shift_down()
        ctrl = self._ctrl_down()
        alt = self._alt_down()
        if alt:
            return False

        if ctrl and not shift:
            if vk == 0xDD:  # Ctrl+] -> Ctrl+\
                self.sender.submit(KeyAction(0xDC, (VK_LCONTROL,), "ctrl+\\"))
                return True
            if event.scan == 0x29:  # Ctrl+SC029 -> Ctrl+`
                self.sender.submit(KeyAction(0xC0, (VK_LCONTROL,), "ctrl+`"))
                return True
            return False

        if ctrl:
            return False

        if event.scan == 0x29:
            self.sender.submit_text("~" if shift else "`")
            return True

        if shift:
            shift_map = {
                ord("2"): "@",
                ord("6"): "^",
                ord("7"): "&",
                ord("8"): "*",
                ord("9"): "(",
                ord("0"): ")",
                0xBD: "_",
                0xDE: "+",
                0xC0: "{",  # JIS @ key
                0xDB: "}",
                0xDD: "|",
                0xBB: ":",
                0xBA: '"',
            }
            if vk in shift_map:
                self.sender.submit_text(shift_map[vk])
                return True
        else:
            plain_map = {
                0xDE: "=",
                0xC0: "[",  # JIS @ key
                0xDB: "]",
                0xDD: "\\",
                0xBA: "'",
            }
            if vk in plain_map:
                self.sender.submit_text(plain_map[vk])
                return True
        return False

    def _append_hotstring_char(self, ch: str) -> None:
        self._hs_buf = (self._hs_buf + ch)[-48:]

    def _handle_hotstrings(self, event: HookKey, cfg: EnhancementsConfig) -> bool:
        vk = event.vk
        if self._ctrl_down() or self._alt_down() or self._win_down():
            self._hs_buf = ""
            return False

        if vk == VK_BACK:
            self._hs_buf = self._hs_buf[:-1]
            return False
        if vk in (VK_RETURN, VK_ESC, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28):
            self._hs_buf = ""
            return False

        # Determine typed character
        ch = ""
        if vk == VK_TAB:
            ch = "\t"
        elif vk == VK_SPACE:
            ch = " "
        elif vk in _VK_CHAR_MAP:
            lo, hi = _VK_CHAR_MAP[vk]
            ch = hi if self._shift_down() else lo
        else:
            return False

        if ch and ch in cfg.hotstring_end_chars:
            buf_low = self._hs_buf.lower()
            for entry in cfg.hotstrings:
                if not entry.enabled or not entry.trigger:
                    continue
                trig = entry.trigger.lower()
                if buf_low.endswith(trig):
                    # Ensure boundary: start of buffer or preceded by whitespace
                    pre_idx = len(buf_low) - len(trig) - 1
                    if pre_idx >= 0 and not buf_low[pre_idx].isspace() and not trig.startswith(";"):
                        continue
                    self._hs_buf = ""
                    self.sender.submit_backspaces(len(entry.trigger))
                    self.sender.submit_rich(entry.replacement)
                    self._log("ok", "HOTSTR", f"{entry.trigger} -> 展开 ({len(entry.replacement)} 字符)")
                    return True
            # If this char can start a trigger (e.g. ';'), seed the buffer with it
            self._hs_buf = ch if any(e.enabled and e.trigger.startswith(ch) for e in cfg.hotstrings) else ""
            return False

        if ch:
            self._append_hotstring_char(ch)
        return False
