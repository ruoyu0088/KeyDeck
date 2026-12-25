"""Sticky device mode and device-aware remapping engine with TOML window rules."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .keymap import (
    Action,
    AppAction,
    ConfigError,
    HookKey,
    KeyAction,
    KeyContext,
    MEDIA_VKS,
    MacroAction,
    NoAction,
    PythonAction,
    RawKey,
    SelfAction,
    WindowInfo,
    consumer_usage,
    consumer_usage_name,
    key_name,
    parse_action,
    parse_consumer_key,
    parse_key,
)
from .toml_config import RemapperProfile
from .win32_input import MAGIC, foreground_info


class StickyMode:
    """Tracks whether the active input device is the remote or main keyboard."""

    def __init__(self, remote_matches: tuple[str, ...], timeout: float) -> None:
        self.remote_matches = tuple(m.casefold() for m in remote_matches if m.strip())
        self.timeout = float(timeout)
        self._lock = threading.RLock()
        self._remote = False
        self._deadline = 0.0

    def update_config(self, remote_matches: tuple[str, ...], timeout: float) -> None:
        with self._lock:
            self.remote_matches = tuple(m.casefold() for m in remote_matches if m.strip())
            self.timeout = float(timeout)

    def name_is_remote(self, name: str) -> bool:
        if not name or not self.remote_matches:
            return False
        folded = name.casefold()
        return any(m in folded for m in self.remote_matches)

    def note_raw(self, event: RawKey) -> str | None:
        if not event.hdevice or event.extra == MAGIC:
            return None
        with self._lock:
            old = self._remote
            if self.name_is_remote(event.name):
                self._remote = True
                self._deadline = time.monotonic() + self.timeout if self.timeout > 0 else 0.0
            else:
                self._remote = False
                self._deadline = 0.0
            if old != self._remote:
                return "remote" if self._remote else "local"
        return None

    def note_consumer(self, name: str, data: bytes) -> str | None:
        if not data or not any(data[1:]):
            return None
        if not self.name_is_remote(name):
            return None
        with self._lock:
            old = self._remote
            self._remote = True
            self._deadline = time.monotonic() + self.timeout if self.timeout > 0 else 0.0
            return "remote" if not old else None

    def is_remote(self) -> bool:
        with self._lock:
            if self._remote and self.timeout > 0 and time.monotonic() > self._deadline:
                self._remote = False
                self._deadline = 0.0
            return self._remote

    def remaining_timeout(self) -> float:
        with self._lock:
            if not self._remote:
                return 0.0
            if self.timeout <= 0:
                return -1.0
            rem = self._deadline - time.monotonic()
            if rem <= 0:
                self._remote = False
                self._deadline = 0.0
                return 0.0
            return rem

    def reset(self) -> None:
        with self._lock:
            self._remote = False
            self._deadline = 0.0


@dataclass(frozen=True)
class CompiledWindowRule:
    name: str
    processes: tuple[str, ...]
    title_contains: tuple[str, ...]
    mappings: dict[int, Action]
    consumer_mappings: dict[int, Action]

    def matches(self, fg: WindowInfo) -> bool:
        if self.processes:
            proc_full = fg.process.casefold()
            proc_stem = Path(fg.process).stem.casefold() if fg.process else ""
            if not any(p == proc_full or p == proc_stem for p in self.processes):
                return False
        if self.title_contains:
            norm_title = " ".join(fg.title.casefold().split())
            if not any(tok in norm_title for tok in self.title_contains):
                return False
        return bool(self.processes or self.title_contains)


@dataclass(frozen=True)
class CompiledProfile:
    remote_match: tuple[str, ...]
    timeout: float
    default_action: Action | None
    media_action: Action | None
    suppress_unmapped: bool
    ignore_repeat: bool
    log_keys: bool
    mappings: dict[int, Action]
    consumer_mappings: dict[int, Action]
    window_rules: tuple[CompiledWindowRule, ...]

    @classmethod
    def compile(
        cls,
        profile: RemapperProfile,
        *,
        base_dir: Path | None = None,
        reload_handlers: bool = False,
    ) -> "CompiledProfile":
        bdir = base_dir or (profile.path.parent if profile.path else None)
        mappings: dict[int, Action] = {}
        for k, spec in profile.mappings.items():
            mappings[parse_key(k)] = parse_action(
                spec, base_dir=bdir, reload_module=reload_handlers
            )
        consumer_mappings: dict[int, Action] = {}
        for k, spec in profile.consumer_mappings.items():
            consumer_mappings[parse_consumer_key(k)] = parse_action(
                spec, base_dir=bdir, reload_module=reload_handlers
            )
        default_act = (
            parse_action(profile.default_action, base_dir=bdir, reload_module=reload_handlers)
            if profile.default_action
            else None
        )
        media_act = (
            parse_action(profile.media_action, base_dir=bdir, reload_module=reload_handlers)
            if profile.media_action
            else None
        )

        compiled_rules: list[CompiledWindowRule] = []
        for r in profile.window_rules:
            if not r.enabled:
                continue
            r_maps: dict[int, Action] = {}
            for k, spec in r.mappings.items():
                r_maps[parse_key(k)] = parse_action(
                    spec, base_dir=bdir, reload_module=reload_handlers
                )
            r_cons: dict[int, Action] = {}
            for k, spec in r.consumer_mappings.items():
                r_cons[parse_consumer_key(k)] = parse_action(
                    spec, base_dir=bdir, reload_module=reload_handlers
                )
            procs = tuple(
                p.strip().casefold() for p in r.processes if p.strip()
            )
            titles = tuple(
                " ".join(t.casefold().split()) for t in r.title_contains if t.strip()
            )
            compiled_rules.append(
                CompiledWindowRule(
                    name=r.name,
                    processes=procs,
                    title_contains=titles,
                    mappings=r_maps,
                    consumer_mappings=r_cons,
                )
            )

        return cls(
            remote_match=tuple(profile.remote_match),
            timeout=profile.mode_timeout_sec,
            default_action=default_act,
            media_action=media_act,
            suppress_unmapped=profile.suppress_unmapped,
            ignore_repeat=profile.ignore_repeat,
            log_keys=profile.log_keys,
            mappings=mappings,
            consumer_mappings=consumer_mappings,
            window_rules=tuple(compiled_rules),
        )

    def resolve_vk(self, vk: int, fg: WindowInfo | None) -> tuple[Action | None, str]:
        if fg is not None:
            for rule in self.window_rules:
                if rule.matches(fg) and vk in rule.mappings:
                    return rule.mappings[vk], rule.name
        if vk in self.mappings:
            return self.mappings[vk], "全局"
        if vk in MEDIA_VKS and self.media_action is not None:
            return self.media_action, "媒体默认"
        return self.default_action, "全局默认"

    def resolve_consumer(self, usage: int, fg: WindowInfo | None) -> tuple[Action | None, str]:
        if fg is not None:
            for rule in self.window_rules:
                if rule.matches(fg) and usage in rule.consumer_mappings:
                    return rule.consumer_mappings[usage], rule.name
        if usage in self.consumer_mappings:
            return self.consumer_mappings[usage], "全局"
        return None, ""


def coerce_handler_result(result: Any) -> list[Action]:
    if result is None:
        return []
    if isinstance(result, str):
        text = result.strip()
        if not text:
            return []
        return [parse_action(text, allow_python=False)]
    if isinstance(result, (KeyAction, NoAction, SelfAction, MacroAction)):
        return [result]
    if isinstance(result, (list, tuple)):
        actions: list[Action] = []
        for item in result:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    actions.append(parse_action(text, allow_python=False))
            elif isinstance(item, (KeyAction, NoAction, SelfAction, MacroAction)):
                actions.append(item)
            else:
                raise ConfigError(f"处理器返回了不支持的项: {item!r}")
        return actions
    raise ConfigError(f"处理器返回了不支持的类型: {type(result).__name__}")


class RemapEngine:
    """Evaluates compiled profile rules on Raw Input and WH_KEYBOARD_LL events."""

    def __init__(
        self,
        compiled: CompiledProfile,
        sender: Any,
        *,
        foreground_provider: Callable[[], WindowInfo] | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
        on_remote_button: Callable[[str, str], None] | None = None,
        on_mode_change: Callable[[str], None] | None = None,
        on_show_window: Callable[[], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.compiled = compiled
        self.sender = sender
        self.enabled = True
        self.mode = StickyMode(compiled.remote_match, compiled.timeout)
        self.blocked_down: set[int] = set()
        self.consumer_down: set[tuple[str, int]] = set()
        self.foreground_provider = foreground_provider or foreground_info
        self.on_log = on_log
        self.on_remote_button = on_remote_button
        self.on_mode_change = on_mode_change
        self.on_show_window = on_show_window
        self.last_device = ""

    def update_profile(self, compiled: CompiledProfile) -> None:
        with self._lock:
            self.compiled = compiled
            self.mode.update_config(compiled.remote_match, compiled.timeout)
            self.blocked_down.clear()

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    def on_raw(self, event: RawKey) -> None:
        if event.hdevice and event.extra != MAGIC:
            self.last_device = event.name
            change = self.mode.note_raw(event)
            if change:
                if change == "local":
                    self.blocked_down.clear()
                self._log("cmd" if change == "remote" else "muted", "MODE", f"切换为 {change.upper()}")
                if self.on_mode_change:
                    self.on_mode_change(change)
        else:
            self.mode.note_raw(event)

    def on_consumer(self, name: str, data: bytes) -> None:
        if name:
            self.last_device = name
        usage = consumer_usage(data)
        change = self.mode.note_consumer(name, data)
        if change:
            self._log("cmd", "MODE", "切换为 REMOTE (Consumer HID)")
            if self.on_mode_change:
                self.on_mode_change(change)

        if not usage:
            owner = name.casefold()
            self.consumer_down = {item for item in self.consumer_down if item[0] != owner}
            return

        ckey = (name.casefold(), usage)
        if ckey in self.consumer_down:
            return
        self.consumer_down.add(ckey)

        if not self.mode.is_remote():
            return

        uname = consumer_usage_name(usage)
        if self.on_remote_button:
            self.on_remote_button("consumer", uname)

        if not self.enabled:
            return

        with self._lock:
            compiled = self.compiled
        fg = self.foreground_provider() if compiled.window_rules else None
        action, scope = compiled.resolve_consumer(usage, fg)
        if action is None:
            return
        event = HookKey(vk=0, scan=0, flags=0, down=True, extra=0)
        self._apply_action(event, action, uname, scope=scope, fg_cached=fg)

    def _context(
        self,
        event: HookKey,
        name_override: str | None = None,
        fg_cached: WindowInfo | None = None,
    ) -> KeyContext:
        return KeyContext(
            vk=event.vk,
            name=name_override or key_name(event.vk),
            scan=event.scan,
            device=self.last_device,
            remote=self.mode.is_remote(),
            foreground=fg_cached or self.foreground_provider(),
        )

    def _call_python(
        self,
        action: PythonAction,
        event: HookKey,
        name_override: str | None = None,
        fg_cached: WindowInfo | None = None,
    ) -> list[Action] | None:
        try:
            ctx = self._context(event, name_override, fg_cached=fg_cached)
            started = time.perf_counter()
            raw_result = action.func(ctx)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if elapsed_ms > 50.0:
                self._log("warn", "PY", f"{action.label} 耗时 {elapsed_ms:.1f} ms")
            return coerce_handler_result(raw_result)
        except Exception as exc:
            self._log("err", "PY!", f"{action.label} 异常: {type(exc).__name__}: {exc}")
            return None

    def _emit_key_or_macro(self, item: KeyAction | MacroAction) -> None:
        if isinstance(item, KeyAction):
            self.sender.submit(item)
        elif isinstance(item, MacroAction):
            for step in item.steps:
                self.sender.submit(step)

    def _apply_action(
        self,
        event: HookKey,
        action: Action,
        name_override: str | None = None,
        *,
        scope: str = "",
        fg_cached: WindowInfo | None = None,
    ) -> bool:
        label = name_override or key_name(event.vk)
        scope_tag = f" [{scope}]" if scope else ""

        if isinstance(action, SelfAction):
            return False

        if isinstance(action, NoAction):
            if event.vk:
                self.blocked_down.add(event.vk)
            self._log("muted", "BLOCK", f"{label} -> 屏蔽{scope_tag}")
            return True

        if isinstance(action, (KeyAction, MacroAction)):
            if event.vk:
                self.blocked_down.add(event.vk)
            self._log("ok", "REMAP", f"{label} -> {action.label}{scope_tag}")
            self._emit_key_or_macro(action)
            return True

        if isinstance(action, AppAction):
            if event.vk:
                self.blocked_down.add(event.vk)
            self._log("ok", "REMAP", f"{label} -> {action.label}{scope_tag}")
            if action.kind == "show_window" and self.on_show_window is not None:
                self.on_show_window()
            elif action.kind == "launch":
                self.sender.submit_launch(action.arg)
            return True

        if isinstance(action, PythonAction):
            actions = self._call_python(action, event, name_override, fg_cached=fg_cached)
            if actions is None:
                self.blocked_down.discard(event.vk)
                return False
            if not actions:
                actions = [NoAction()]
            if any(isinstance(a, SelfAction) for a in actions):
                if len(actions) != 1:
                    self._log("err", "PY!", f"{action.label}: 'self' 不能与其他动作混用")
                    self.blocked_down.discard(event.vk)
                    return False
                return False
            if event.vk:
                self.blocked_down.add(event.vk)
            for item in actions:
                if isinstance(item, NoAction):
                    self._log("muted", "BLOCK", f"{label} -> 屏蔽 (py)")
                elif isinstance(item, (KeyAction, MacroAction)):
                    self._log("ok", "REMAP", f"{label} -> {item.label} (py)")
                    self._emit_key_or_macro(item)
            return True

        return False

    def on_key(self, event: HookKey) -> bool:
        if event.extra == MAGIC:
            return False
        if event.injected and event.vk not in MEDIA_VKS:
            return False

        with self._lock:
            compiled = self.compiled

        if event.down:
            if not self.mode.is_remote():
                if self.blocked_down:
                    self.blocked_down.clear()
                return False

            kname = key_name(event.vk)
            if self.on_remote_button:
                self.on_remote_button("vk", kname)

            if not self.enabled:
                return False

            fg = self.foreground_provider() if compiled.window_rules else None
            action, scope = compiled.resolve_vk(event.vk, fg)
            if action is not None:
                if compiled.ignore_repeat and event.vk in self.blocked_down:
                    return True
                return self._apply_action(event, action, kname, scope=scope, fg_cached=fg)
            if compiled.suppress_unmapped:
                self.blocked_down.add(event.vk)
                self._log("muted", "BLOCK", f"{kname} (未映射遥控键)")
                return True
            return False

        if event.vk in MEDIA_VKS and event.vk in self.blocked_down:
            self.blocked_down.discard(event.vk)
            return True
        if event.vk in self.blocked_down:
            self.blocked_down.discard(event.vk)
        return False

    def reset(self) -> None:
        self.mode.reset()
        self.blocked_down.clear()
        self.consumer_down.clear()
        if self.on_mode_change:
            self.on_mode_change("local")
