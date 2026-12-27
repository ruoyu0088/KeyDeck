"""100% TOML-driven main-keyboard enhancement engine (layers, app hotkeys, JIS, hotstrings)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .enhancements_config import AppHotkeyGroup, EnhancementsConfig
from .template_vars import expand_template_vars
from .keymap import (
    ConfigError,
    HookKey,
    KeyAction,
    MEDIA_VKS,
    VK_LCONTROL,
    VK_LMENU,
    VK_LSHIFT,
    WindowInfo,
    parse_action,
    parse_key,
)

LLKHF_EXTENDED = 0x01
VK_F13 = 0x7C
VK_RETURN = 0x0D
VK_ESC = 0x1B
VK_SPACE = 0x20
VK_BACK = 0x08
VK_TAB = 0x09
VK_J = ord("J")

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

_MOD_ALIASES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "lctrl": "lctrl",
    "rctrl": "rctrl",
    "shift": "shift",
    "lshift": "lshift",
    "rshift": "rshift",
    "alt": "alt",
    "lalt": "lalt",
    "ralt": "ralt",
    "win": "win",
    "cmd": "win",
}


@dataclass(frozen=True)
class CompiledTrigger:
    vk: int          # 0 if mouse button ("mbutton")
    is_mbutton: bool
    mods: tuple[str, ...]  # normalized modifier tags: ctrl, rctrl, shift, alt, win, ...


@dataclass(frozen=True)
class CompiledBinding:
    trigger: CompiledTrigger
    action_type: str
    action_value: str
    app_filter: str


@dataclass(frozen=True)
class CompiledAppGroup:
    name: str
    processes: tuple[str, ...]
    title_contains: tuple[str, ...]
    class_name: str
    kb_bindings: tuple[CompiledBinding, ...]
    mbutton_bindings: tuple[CompiledBinding, ...]

    def matches(self, fg: WindowInfo) -> bool:
        if self.class_name and fg.class_name != self.class_name:
            return False
        if self.processes and self.title_contains:
            proc_hit = any(p == fg.process.casefold() for p in self.processes)
            title_hit = any(t in fg.title.casefold() for t in self.title_contains)
            return proc_hit or title_hit
        if self.processes:
            return any(p == fg.process.casefold() for p in self.processes)
        if self.title_contains:
            return any(t in fg.title.casefold() for t in self.title_contains)
        return bool(self.class_name)


def parse_trigger(spec: str) -> CompiledTrigger | None:
    raw = spec.strip().lower()
    if not raw:
        return None
    if raw == "mbutton":
        return CompiledTrigger(vk=0, is_mbutton=True, mods=())
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        return None
    mods: list[str] = []
    for p in parts[:-1]:
        m = _MOD_ALIASES.get(p)
        if m is None:
            return None
        if m not in mods:
            mods.append(m)
    key_tok = parts[-1]
    if key_tok == "-":
        vk = 0xBD
    elif key_tok == "=":
        vk = 0xBB
    else:
        try:
            vk = parse_key(key_tok)
        except ConfigError:
            return None
    return CompiledTrigger(vk=vk, is_mbutton=False, mods=tuple(mods))


def _app_filter_matches(app_filter: str, fg: WindowInfo) -> bool:
    f = app_filter.strip()
    if not f:
        return True
    neg = f.startswith("!")
    needle = f[1:].strip().casefold() if neg else f.casefold()
    if not needle:
        return True
    hay = f"{fg.process} {fg.title}".casefold()
    hit = needle in hay
    return (not hit) if neg else hit


class MainKeyboardEnhancer:
    """Data-driven main-keyboard enhancer executing rules from EnhancementsConfig."""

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
        on_show_window: Callable[[], None] | None = None,
        on_toggle_launcher: Callable[[], None] | None = None,
        on_toggle_clipboard: Callable[[], None] | None = None,
        on_screenshot: Callable[[], None] | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.sender = sender
        self.foreground_provider = foreground_provider
        self.vk_down = vk_down_provider
        self.layout_getter = layout_getter
        self.layout_switcher = layout_switcher
        self.on_toggle_ime_indicator = on_toggle_ime_indicator
        self.on_show_window = on_show_window
        self.on_toggle_launcher = on_toggle_launcher
        self.on_toggle_clipboard = on_toggle_clipboard
        self.on_screenshot = on_screenshot
        self.on_log = on_log

        self._f13_down = False
        self._f13_used = False
        self._f13_tick = 0.0

        self._np_enter_down = False
        self._np_enter_used = False

        self._j_down = False
        self._j_used = False
        self._j_tick = 0.0

        self._hs_buf = ""
        self._swallowed_vks: set[int] = set()

        self.config = config
        self._layers: dict[str, dict[int, list[CompiledBinding]]] = {}
        self._app_groups: list[CompiledAppGroup] = []
        self._app_trigger_vks: set[int] = set()
        self._j_passthrough_vks: set[int] = set()
        self._compile(config)

    def _compile(self, cfg: EnhancementsConfig) -> None:
        layers: dict[str, dict[int, list[CompiledBinding]]] = {
            "f13": {},
            "numpad_enter": {},
            "j": {},
            "global": {},
        }
        for b in cfg.layer_bindings:
            if not b.enabled or b.layer not in layers:
                continue
            trig = parse_trigger(b.trigger)
            if trig is None or trig.is_mbutton:
                continue
            cb = CompiledBinding(trig, b.action_type, b.action_value, b.app_filter)
            layers[b.layer].setdefault(trig.vk, []).append(cb)

        # Sort so more-specific bindings (more modifiers + app_filter) match first
        for lmap in layers.values():
            for blist in lmap.values():
                blist.sort(key=lambda x: (len(x.trigger.mods), bool(x.app_filter)), reverse=True)

        groups: list[CompiledAppGroup] = []
        app_vks: set[int] = set()
        for g in cfg.app_groups:
            if not g.enabled:
                continue
            kb_b: list[CompiledBinding] = []
            mb_b: list[CompiledBinding] = []
            for ab in g.bindings:
                if not ab.enabled:
                    continue
                trig = parse_trigger(ab.trigger)
                if trig is None:
                    continue
                cb = CompiledBinding(trig, ab.action_type, ab.action_value, "")
                if trig.is_mbutton:
                    mb_b.append(cb)
                else:
                    kb_b.append(cb)
                    app_vks.add(trig.vk)
            kb_b.sort(key=lambda x: len(x.trigger.mods), reverse=True)
            groups.append(
                CompiledAppGroup(
                    name=g.name,
                    processes=tuple(p.casefold() for p in g.processes),
                    title_contains=tuple(t.casefold() for t in g.title_contains),
                    class_name=g.class_name,
                    kb_bindings=tuple(kb_b),
                    mbutton_bindings=tuple(mb_b),
                )
            )

        self._layers = layers
        self._app_groups = groups
        self._app_trigger_vks = app_vks
        self._j_passthrough_vks = {ord(c.upper()) for c in cfg.j_passthrough_letters if c.isalpha()}

    def update_config(self, config: EnhancementsConfig) -> None:
        with self._lock:
            self.config = config
            self._hs_buf = ""
            self._compile(config)

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    def _shift_down(self) -> bool:
        return self.vk_down(0xA0) or self.vk_down(0xA1) or self.vk_down(0x10)

    def _ctrl_down(self) -> bool:
        return self.vk_down(0xA2) or self.vk_down(0xA3) or self.vk_down(0x11)

    def _alt_down(self) -> bool:
        return self.vk_down(0xA4) or self.vk_down(0xA5) or self.vk_down(0x12)

    def _win_down(self) -> bool:
        return self.vk_down(0x5B) or self.vk_down(0x5C)

    def _mods_match(self, req_mods: tuple[str, ...], *, strict: bool = False) -> bool:
        req = set(req_mods)
        for m in req:
            if m == "ctrl" and not self._ctrl_down():
                return False
            elif m == "lctrl" and not self.vk_down(0xA2):
                return False
            elif m == "rctrl" and not self.vk_down(0xA3):
                return False
            elif m == "shift" and not self._shift_down():
                return False
            elif m == "lshift" and not self.vk_down(0xA0):
                return False
            elif m == "rshift" and not self.vk_down(0xA1):
                return False
            elif m == "alt" and not self._alt_down():
                return False
            elif m == "lalt" and not self.vk_down(0xA4):
                return False
            elif m == "ralt" and not self.vk_down(0xA5):
                return False
            elif m == "win" and not self._win_down():
                return False

        if strict:
            want_ctrl = bool(req & {"ctrl", "lctrl", "rctrl"})
            want_shift = bool(req & {"shift", "lshift", "rshift"})
            want_alt = bool(req & {"alt", "lalt", "ralt"})
            want_win = "win" in req
            if self._ctrl_down() != want_ctrl:
                return False
            if self._shift_down() != want_shift:
                return False
            if self._alt_down() != want_alt:
                return False
            if self._win_down() != want_win:
                return False
        return True

    def _execute_binding(self, binding: CompiledBinding) -> bool:
        at = binding.action_type
        val = binding.action_value
        if at == "chord":
            try:
                act = parse_action(val, allow_python=False)
                if isinstance(act, KeyAction):
                    self.sender.submit(act)
                    return True
            except ConfigError as exc:
                self._log("err", "ENH!", f"无效快捷键 {val!r}: {exc}")
            return False
        if at == "macro":
            for raw_step in val.split(";"):
                step = raw_step.strip()
                if not step:
                    continue
                if step.lower().startswith("sleep:"):
                    try:
                        self.sender.submit_sleep_ms(int(step.split(":", 1)[1]))
                    except ValueError:
                        pass
                else:
                    try:
                        act = parse_action(step, allow_python=False)
                        if isinstance(act, KeyAction):
                            self.sender.submit(act)
                    except ConfigError:
                        pass
            return True
        if at == "text":
            self.sender.submit_text(val)
            return True
        if at == "rich":
            self.sender.submit_rich(val)
            return True
        if at == "layout":
            if self.layout_switcher:
                lang_id = val.strip()
                self.sender.submit_fn(lambda lid=lang_id: self.layout_switcher(lid))  # type: ignore[misc]
            return True
        if at == "ime_toggle":
            layout = self.layout_getter() if self.layout_getter else 0
            if (layout & 0xFFFF) == 0x0411 or layout == 68224017:
                self.sender.submit_scancode(0x29, (VK_LMENU,))
            else:
                self.sender.submit(KeyAction(0xA1, (), "rshift"))
            return True
        if at == "vscode_search":
            self.sender.submit_mouse_dblclick()
            self.sender.submit(KeyAction(ord("F"), (VK_LCONTROL, VK_LSHIFT), "ctrl+shift+f"))
            self.sender.submit(KeyAction(VK_RETURN, (), "enter"))
            return True
        if at == "show_window":
            if self.on_show_window is not None:
                self.on_show_window()
                self._log("ok", "WIN", "快捷键 -> 恢复 KeyDeck 窗口")
            return True
        if at == "toggle_launcher":
            if self.on_toggle_launcher is not None:
                self.on_toggle_launcher()
                self._log("ok", "LAUNCH", "快捷键 -> 切换快速启动器")
            return True
        if at == "toggle_clipboard":
            if self.on_toggle_clipboard is not None:
                self.on_toggle_clipboard()
                self._log("ok", "CLIP", "快捷键 -> 切换剪贴板侧边栏")
            return True
        if at == "screenshot":
            if self.on_screenshot is not None:
                self.on_screenshot()
                self._log("ok", "SHOT", "快捷键 -> 屏幕截图工作区")
            return True
        if at == "launch":
            if val.strip():
                self.sender.submit_launch(val.strip())
                return True
            return False
        return False

    def _match_and_run_layer(self, layer_name: str, vk: int, *, strict_mods: bool) -> bool:
        candidates = self._layers.get(layer_name, {}).get(vk)
        if not candidates:
            return False
        fg: WindowInfo | None = None
        for b in candidates:
            if not self._mods_match(b.trigger.mods, strict=strict_mods):
                continue
            if b.app_filter:
                if fg is None:
                    fg = self.foreground_provider()
                if not _app_filter_matches(b.app_filter, fg):
                    continue
            return self._execute_binding(b)
        return False

    # ---------------- Mouse middle-button hook ----------------
    def needs_mouse_hook(self, fg: WindowInfo) -> bool:
        """True only when an enabled app group with mbutton bindings matches fg."""
        with self._lock:
            if not self.config.app_hotkeys_enabled:
                return False
            groups = self._app_groups
        return any(g.mbutton_bindings and g.matches(fg) for g in groups)

    def on_mouse_mbutton(self, down: bool) -> bool:
        with self._lock:
            if not self.config.app_hotkeys_enabled:
                return False
            groups = self._app_groups
        fg = self.foreground_provider()
        for g in groups:
            if g.mbutton_bindings and g.matches(fg):
                if down:
                    self._execute_binding(g.mbutton_bindings[0])
                return True
        return False

    # ---------------- Keyboard hook entry ----------------
    def on_hook_key(self, event: HookKey, *, is_remote: bool, now: float | None = None) -> bool:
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
                    if not was_used and elapsed_ms <= cfg.f13_tap_ms and self.on_toggle_ime_indicator:
                        self.on_toggle_ime_indicator()
                    return True
            elif self._f13_down:
                if not event.down:
                    if vk in self._swallowed_vks:
                        self._swallowed_vks.discard(vk)
                        return True
                    return False
                if self._match_and_run_layer("f13", vk, strict_mods=False):
                    self._f13_used = True
                    self._swallowed_vks.add(vk)
                    self._hs_buf = ""
                    return True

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
                if not event.down:
                    if vk in self._swallowed_vks:
                        self._swallowed_vks.discard(vk)
                        return True
                    return False
                if self._match_and_run_layer("numpad_enter", vk, strict_mods=False):
                    self._np_enter_used = True
                    self._swallowed_vks.add(vk)
                    self._hs_buf = ""
                    return True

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
                        self.sender.submit(KeyAction(VK_J, (VK_LSHIFT,) if shift else (), ch))
                        self._append_hotstring_char(ch)
                    return True
            elif self._j_down:
                if not event.down:
                    if vk in self._swallowed_vks:
                        self._swallowed_vks.discard(vk)
                        return True
                    return False
                if self._match_and_run_layer("j", vk, strict_mods=False):
                    self._j_used = True
                    self._swallowed_vks.add(vk)
                    self._hs_buf = ""
                    return True
                if vk in self._j_passthrough_vks:
                    self._j_used = True
                    self._swallowed_vks.add(vk)
                    self._hs_buf = ""
                    self.sender.submit(KeyAction(VK_J, (), "j"))
                    self.sender.submit(KeyAction(vk, (), chr(vk).lower()))
                    return True

        if not event.down:
            if vk in self._swallowed_vks:
                self._swallowed_vks.discard(vk)
                return True
            return False

        # ---- 4. App-specific hotkeys ----
        if cfg.app_hotkeys_enabled and vk in self._app_trigger_vks:
            fg = self.foreground_provider()
            for g in self._app_groups:
                if not g.matches(fg):
                    continue
                for b in g.kb_bindings:
                    if b.trigger.vk == vk and self._mods_match(b.trigger.mods, strict=True):
                        if self._execute_binding(b):
                            self._swallowed_vks.add(vk)
                            self._hs_buf = ""
                            return True

        # ---- 5. Global layer shortcuts ----
        if cfg.space_esc_enabled:
            if self._match_and_run_layer("global", vk, strict_mods=True):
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

    def _handle_japanese_layout(self, event: HookKey) -> bool:
        vk = event.vk
        shift = self._shift_down()
        ctrl = self._ctrl_down()
        if self._alt_down():
            return False
        if ctrl and not shift:
            if vk == 0xDD:
                self.sender.submit(KeyAction(0xDC, (VK_LCONTROL,), "ctrl+\\"))
                return True
            if event.scan == 0x29:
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
                ord("2"): "@", ord("6"): "^", ord("7"): "&", ord("8"): "*",
                ord("9"): "(", ord("0"): ")", 0xBD: "_", 0xDE: "+",
                0xC0: "{", 0xDB: "}", 0xDD: "|", 0xBB: ":", 0xBA: '"',
            }
            if vk in shift_map:
                self.sender.submit_text(shift_map[vk])
                return True
        else:
            plain_map = {0xDE: "=", 0xC0: "[", 0xDB: "]", 0xDD: "\\", 0xBA: "'"}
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
                    pre_idx = len(buf_low) - len(trig) - 1
                    if pre_idx >= 0 and not buf_low[pre_idx].isspace() and not trig.startswith(";"):
                        continue
                    self._hs_buf = ""
                    self.sender.submit_backspaces(len(entry.trigger))
                    expanded = expand_template_vars(entry.replacement)
                    self.sender.submit_rich(expanded)
                    self._log("ok", "HOTSTR", f"{entry.trigger} -> 展开 ({len(expanded)} 字符)")
                    return True
            self._hs_buf = ch if any(e.enabled and e.trigger.startswith(ch) for e in cfg.hotstrings) else ""
            return False

        if ch:
            self._append_hotstring_char(ch)
        return False
