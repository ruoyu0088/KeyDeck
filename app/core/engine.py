"""Unified KeyboardEngine coordinating single WH_KEYBOARD_LL hook, Raw Input,
main-keyboard debouncer, G20S remote remapper, key capture, and recent window tracking."""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .app_log import log_event
from .debouncer import DebouncerEngine
from .enhancements_config import EnhancementsConfig
from .ime_indicator import ImeIndicatorThread, get_cur_layout, switch_to_layout
from .keymap import (
    HookKey,
    MEDIA_VKS,
    MODIFIER_VKS,
    RawKey,
    WindowInfo,
    consumer_usage,
    consumer_usage_name,
    format_combo,
    key_name,
)
from .main_kb_enhancer import MainKeyboardEnhancer, parse_trigger
from .remapper import CompiledProfile, RemapEngine
from .toml_config import RemapperProfile
from .win32_input import (
    ActionSender,
    KeyboardHook,
    MAGIC,
    MouseHook,
    RawDeviceInfo,
    extract_vid_pid,
    foreground_info,
    is_admin,
    is_vk_down,
    list_raw_devices,
)

CaptureMode = Literal["none", "remote_key", "combo", "device"]


@dataclass(frozen=True)
class EngineEvent:
    kind: str  # "log" | "remote_flash" | "mode" | "capture" | "device_activity"
    payload: Any


class KeyboardEngine:
    """Single-hook orchestrator safe for integration with DesktopApp."""

    def __init__(
        self,
        profile: RemapperProfile,
        enhancements: EnhancementsConfig | None = None,
        *,
        remapper_enabled: bool = True,
        debouncer_enabled: bool = True,
        debouncer_threshold_ms: int = 50,
        enable_ime_thread: bool = True,
    ) -> None:
        self._enable_ime_thread = enable_ime_thread
        self.events: queue.Queue[EngineEvent] = queue.Queue()
        self.sender = ActionSender(on_log=self._emit_log)
        compiled = CompiledProfile.compile(profile)
        self.enhancements_cfg = enhancements or EnhancementsConfig()

        self.remapper = RemapEngine(
            compiled,
            self.sender,
            on_log=self._emit_log,
            on_remote_button=self._emit_remote_flash,
            on_mode_change=self._emit_mode_change,
            on_show_window=self.request_show_window,
        )
        self.remapper.enabled = remapper_enabled

        self.debouncer = DebouncerEngine(
            threshold_ms=debouncer_threshold_ms,
            suppress_enabled=debouncer_enabled,
            on_chatter=self._on_chatter,
            on_unmapped_key=self._on_unmapped_main_key,
        )

        self.ime_indicator = ImeIndicatorThread(self.enhancements_cfg.ime)
        self.enhancer = MainKeyboardEnhancer(
            self.enhancements_cfg,
            self.sender,
            foreground_provider=foreground_info,
            vk_down_provider=is_vk_down,
            layout_getter=get_cur_layout,
            layout_switcher=switch_to_layout,
            on_toggle_ime_indicator=self.toggle_ime_indicator_visibility,
            on_show_window=self.request_show_window,
            on_toggle_launcher=self.request_toggle_launcher,
            on_toggle_clipboard=self.request_toggle_clipboard,
            on_screenshot=self.request_screenshot,
            on_log=self._emit_log,
        )

        self.hook: KeyboardHook | None = None
        self.mouse_hook: MouseHook | None = None
        self._raw_proc: subprocess.Popen[str] | None = None
        self._raw_reader: threading.Thread | None = None
        self._raw_ready = threading.Event()
        self.running = False
        self.admin = is_admin()
        self.raw_ok = False
        self.consumer_ok = False
        self.hook_ok = False

        # Capture state (for GUI "press to record" buttons)
        self._capture_lock = threading.Lock()
        self._capture_mode: CaptureMode = "none"

        # Global Launcher & Clipboard wake hotkeys
        self._launcher_hotkey_enabled: bool = True
        self._launcher_trigger = parse_trigger("pause")
        self._launcher_swallowed_vk: int = 0
        self._clipboard_hotkey_enabled: bool = False
        self._clipboard_trigger = None
        self._clipboard_swallowed_vk: int = 0

        # Diagnostics & recent foreground windows
        self.last_raw_text: str = "—"
        self.last_consumer_text: str = "—"
        self.last_active_device: str = ""
        self.last_activity_ts: float = 0.0
        self.recent_windows: list[WindowInfo] = []
        self._last_fg_poll: float = 0.0
        self.current_fg: WindowInfo = WindowInfo(0, "", "", 0, "")
        self.own_pid: int = 0

        # Remote button flash timestamps for G20S canvas
        self.remote_flash_until: dict[str, float] = {}

    def start(self) -> None:
        if self.running:
            return
        import os

        self.own_pid = os.getpid()
        self.sender.start()
        self.hook = KeyboardHook(self._on_hook_key, on_log=self._emit_log)
        self.hook.start()
        self._start_raw_worker()
        if self._enable_ime_thread:
            self.ime_indicator.start()
        self.hook.ready.wait(2.0)
        self._raw_ready.wait(2.0)
        self.hook_ok = bool(self.hook.ok)
        self.running = True
        self._sync_mouse_hook(foreground_info())
        if not self.admin:
            self._emit_log(
                "warn",
                "MAIN",
                "当前为标准权限运行；管理员权限窗口（如任务管理器）会绕过低级钩子。",
            )

    def _start_raw_worker(self) -> None:
        self._raw_ready.clear()
        worker_script = Path(__file__).with_name("raw_worker.py")
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [sys.executable, "-u", str(worker_script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                creationflags=creation_flags,
            )
        except Exception as exc:
            self._emit_log("err", "RAW!", f"启动 Raw Input 独立进程失败: {exc!r}")
            self._raw_ready.set()
            return
        self._raw_proc = proc

        def _reader() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    t = msg.get("t")
                    if t == "ready":
                        self.raw_ok = bool(msg.get("raw_ok"))
                        self.consumer_ok = bool(msg.get("consumer_ok"))
                        self._emit_log("ok" if self.raw_ok else "err", "RAW", f"独立进程 Raw Input 注册 -> {self.raw_ok}")
                        self._emit_log("ok" if self.consumer_ok else "warn", "RAW", f"独立进程 Consumer HID 注册 -> {self.consumer_ok}")
                        self._raw_ready.set()
                    elif t == "k":
                        self._on_raw_key(
                            RawKey(
                                vk=int(msg["vk"]),
                                scan=int(msg["scan"]),
                                down=bool(msg["down"]),
                                hdevice=int(msg["h"]),
                                name=str(msg["dev"]),
                                extra=int(msg["ex"]),
                            )
                        )
                    elif t == "c":
                        self._on_raw_consumer(str(msg["dev"]), bytes.fromhex(str(msg["hex"])))
            finally:
                self._raw_ready.set()

        self._raw_reader = threading.Thread(target=_reader, name="raw-pipe", daemon=True)
        self._raw_reader.start()

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        if self.hook is not None:
            self.hook.stop()
            self.hook = None
        if self.mouse_hook is not None:
            self.mouse_hook.stop()
            self.mouse_hook = None
        if self._raw_proc is not None:
            try:
                if self._raw_proc.stdin:
                    self._raw_proc.stdin.close()
                self._raw_proc.terminate()
                self._raw_proc.wait(timeout=1.0)
            except Exception:
                pass
            self._raw_proc = None
        self.ime_indicator.stop()
        self.sender.stop()

    def apply_enhancements(self, cfg: EnhancementsConfig) -> None:
        self.enhancements_cfg = cfg
        self.enhancer.update_config(cfg)
        self.ime_indicator.update_config(cfg.ime)
        self._sync_mouse_hook(self.current_fg)

    def _sync_mouse_hook(self, fg: WindowInfo) -> None:
        want = self.running and self.enhancer.needs_mouse_hook(fg)
        if want and self.mouse_hook is None:
            mh = MouseHook(self.enhancer.on_mouse_mbutton, on_log=self._emit_log)
            mh.start()
            self.mouse_hook = mh
        elif not want and self.mouse_hook is not None:
            self.mouse_hook.stop()
            self.mouse_hook = None

    def toggle_ime_indicator_visibility(self) -> None:
        self.ime_indicator.toggle_manual_hidden()

    def request_show_window(self) -> None:
        self.last_activity_ts = time.perf_counter()
        self.events.put(EngineEvent("show_window", None))

    def request_toggle_launcher(self) -> None:
        self.last_activity_ts = time.perf_counter()
        fg = foreground_info()
        self.events.put(EngineEvent("toggle_launcher", fg))

    def request_toggle_clipboard(self) -> None:
        self.last_activity_ts = time.perf_counter()
        fg = foreground_info()
        self.events.put(EngineEvent("toggle_clipboard", fg))

    def request_screenshot(self) -> None:
        self.last_activity_ts = time.perf_counter()
        fg = foreground_info()
        self.events.put(EngineEvent("screenshot", fg))

    def set_launcher_hotkey(self, enabled: bool, spec: str) -> None:
        # Unified into MainKeyboardEnhancer (configs/enhancements.toml action_type="toggle_launcher")
        self._launcher_hotkey_enabled = False
        self._launcher_trigger = None

    def set_clipboard_hotkey(self, enabled: bool, spec: str) -> None:
        # Unified into MainKeyboardEnhancer (configs/enhancements.toml action_type="toggle_clipboard")
        self._clipboard_hotkey_enabled = False
        self._clipboard_trigger = None

    def apply_profile(
        self,
        profile: RemapperProfile,
        *,
        base_dir: Path | list[Path] | None = None,
        reload_handlers: bool = False,
    ) -> None:
        compiled = CompiledProfile.compile(profile, base_dir=base_dir, reload_handlers=reload_handlers)
        self.remapper.update_profile(compiled)

    def set_remapper_enabled(self, enabled: bool) -> None:
        self.remapper.enabled = bool(enabled)
        self._emit_log("info", "REMAP", f"遥控器映射已{'启用' if enabled else '暂停'}")

    def set_debouncer_config(self, threshold_ms: int, enabled: bool) -> None:
        self.debouncer.set_config(threshold_ms, enabled)

    # ---------------- Capture API for GUI ----------------
    def start_capture(self, mode: CaptureMode) -> None:
        with self._capture_lock:
            self._capture_mode = mode

    def cancel_capture(self) -> None:
        with self._capture_lock:
            self._capture_mode = "none"

    @property
    def capture_mode(self) -> CaptureMode:
        with self._capture_lock:
            return self._capture_mode

    # ---------------- Internal hook & raw callbacks ----------------
    def _emit_log(self, level: str, src: str, msg: str) -> None:
        log_event(src, msg, level=level)
        ts = time.strftime("%H:%M:%S")
        self.events.put(EngineEvent("log", (level, f"[{ts}] {src:<6} {msg}")))

    def _emit_remote_flash(self, kind: str, key_token: str) -> None:
        self.remote_flash_until[key_token] = time.perf_counter() + 0.25
        self.last_activity_ts = time.perf_counter()
        self.events.put(EngineEvent("remote_flash", (kind, key_token)))

    def _emit_mode_change(self, mode: str) -> None:
        self.last_activity_ts = time.perf_counter()
        self.events.put(EngineEvent("mode", mode))

    def _on_chatter(self, kid: str, label: str, dt_ms: float, intercepted: bool) -> None:
        tag = "[已拦截]" if intercepted else "[仅记录]"
        self._emit_log("err", "CHATTER", f"主键盘 [{label}] 双击 Δt = {dt_ms:.1f} ms {tag}")

    def _on_unmapped_main_key(self, event: HookKey, name: str) -> None:
        ext = 1 if (event.flags & 0x01) else 0
        inj = 1 if event.injected else 0
        self._emit_log(
            "cmd",
            "KEY",
            f"非87键按键: {name}  VK=0x{event.vk:02X}  Scan=0x{event.scan:02X}  flags=0x{event.flags:02X} (ext={ext}, inj={inj})",
        )

    def _on_raw_key(self, event: RawKey) -> None:
        if event.hdevice and event.extra != MAGIC:
            self.last_activity_ts = time.perf_counter()
            self.last_active_device = event.name
            self.last_raw_text = (
                f"{'按下' if event.down else '抬起'} {key_name(event.vk)} "
                f"(VK=0x{event.vk:02X}, Scan=0x{event.scan:02X}) · {extract_vid_pid(event.name)}"
            )
            self.events.put(EngineEvent("device_activity", event.name))

            with self._capture_lock:
                cmode = self._capture_mode
                if cmode == "device" and event.down:
                    self._capture_mode = "none"
                    self.events.put(
                        EngineEvent("capture", ("device", extract_vid_pid(event.name), event.name))
                    )
                    return

        self.remapper.on_raw(event)

    def _on_raw_consumer(self, name: str, data: bytes) -> None:
        usage = consumer_usage(data)
        self.last_activity_ts = time.perf_counter()
        if name:
            self.last_active_device = name
            self.events.put(EngineEvent("device_activity", name))
        if usage:
            uname = consumer_usage_name(usage)
            self.last_consumer_text = f"{uname} (0x{usage:04X}) · bytes={data.hex(' ')}"
            with self._capture_lock:
                cmode = self._capture_mode
                if cmode == "device" and name:
                    self._capture_mode = "none"
                    self.events.put(
                        EngineEvent("capture", ("device", extract_vid_pid(name), name))
                    )
                    return
                if cmode == "remote_key":
                    self._capture_mode = "none"
                    self.events.put(EngineEvent("capture", ("remote_key", "consumer", uname)))
                    return

        self.remapper.on_consumer(name, data)

    def _on_hook_key(self, event: HookKey) -> bool:
        if event.extra == MAGIC:
            return False

        self.last_activity_ts = time.perf_counter()

        # Check active GUI capture modes first
        with self._capture_lock:
            cmode = self._capture_mode

        if cmode in ("remote_key", "combo") and event.down:
            if event.vk == 0x1B:  # Esc cancels capture
                self.cancel_capture()
                self.events.put(EngineEvent("capture", ("cancelled",)))
                return True
            if cmode == "remote_key":
                if not event.injected or event.vk in MEDIA_VKS:
                    kname = key_name(event.vk)
                    self.cancel_capture()
                    self.events.put(EngineEvent("capture", ("remote_key", "vk", kname)))
                    return True
            elif cmode == "combo":
                if event.vk in MODIFIER_VKS:
                    return True
                mods: list[int] = []
                if is_vk_down(0xA2) or is_vk_down(0xA3) or is_vk_down(0x11):
                    mods.append(0xA2)
                if is_vk_down(0xA0) or is_vk_down(0xA1) or is_vk_down(0x10):
                    mods.append(0xA0)
                if is_vk_down(0xA4) or is_vk_down(0xA5) or is_vk_down(0x12):
                    mods.append(0xA4)
                if is_vk_down(0x5B) or is_vk_down(0x5C):
                    mods.append(0x5B)
                combo_str = format_combo(mods, event.vk)
                self.cancel_capture()
                self.events.put(EngineEvent("capture", ("combo", combo_str)))
                return True

        # Stage 0: Global Launcher wake hotkey (e.g. Pause / Alt+Space)
        if self._launcher_hotkey_enabled and self._launcher_trigger is not None and not self._launcher_trigger.is_mbutton:
            trig = self._launcher_trigger
            if event.vk == trig.vk:
                if event.down and self.enhancer._mods_match(trig.mods, strict=True):
                    self._launcher_swallowed_vk = event.vk
                    fg = foreground_info()
                    self.events.put(EngineEvent("toggle_launcher", fg))
                    return True
                elif not event.down and self._launcher_swallowed_vk == event.vk:
                    self._launcher_swallowed_vk = 0
                    return True

        # Stage 0b: Optional standalone Clipboard wake hotkey (in addition to j+tab)
        if self._clipboard_hotkey_enabled and self._clipboard_trigger is not None and not self._clipboard_trigger.is_mbutton:
            trig = self._clipboard_trigger
            if event.vk == trig.vk:
                if event.down and self.enhancer._mods_match(trig.mods, strict=True):
                    self._clipboard_swallowed_vk = event.vk
                    fg = foreground_info()
                    self.events.put(EngineEvent("toggle_clipboard", fg))
                    return True
                elif not event.down and self._clipboard_swallowed_vk == event.vk:
                    self._clipboard_swallowed_vk = 0
                    return True

        # Stage 1: Main-keyboard-only debouncer
        is_remote = self.remapper.mode.is_remote()
        if self.debouncer.on_hook_key(event, is_remote=is_remote):
            if event.vk == 0x0D and event.down:
                log_event("HOOK", "ENTER_SWALLOWED", stage="debouncer", ext=bool(event.flags & 0x01), scan=hex(event.scan))
            self._note_swallowed_key(event, "双击拦截")
            return True

        # Stage 2: Main-keyboard enhancer (F13/NumpadEnter/j layers, app hotkeys, JIS, hotstrings)
        if self.enhancer.on_hook_key(event, is_remote=is_remote):
            if event.vk == 0x0D and event.down:
                log_event("HOOK", "ENTER_SWALLOWED", stage="enhancer", ext=bool(event.flags & 0x01), scan=hex(event.scan))
            self._note_swallowed_key(event, "主键盘增强拦截")
            return True

        # Stage 3: Device-aware remapper
        if self.remapper.on_key(event):
            if event.vk == 0x0D and event.down:
                log_event("HOOK", "ENTER_SWALLOWED", stage="remapper", ext=bool(event.flags & 0x01), scan=hex(event.scan))
            self._note_swallowed_key(event, "遥控器映射拦截")
            return True
        if event.vk == 0x0D and event.down:
            fg = foreground_info()
            log_event("HOOK", "ENTER_PASS", ext=bool(event.flags & 0x01), scan=hex(event.scan), fg_proc=fg.process, fg_hwnd=fg.hwnd)
        return False

    def _note_swallowed_key(self, event: HookKey, reason: str) -> None:
        # Swallowed keys never generate WM_INPUT; mirror them into last_raw_text so
        # Devices & Monitor always displays every key (including F13, j-layer, etc.).
        dev_tag = extract_vid_pid(self.last_active_device) if self.last_active_device else "主键盘"
        self.last_raw_text = (
            f"{'按下' if event.down else '抬起'} {key_name(event.vk)} "
            f"(VK=0x{event.vk:02X}, Scan=0x{event.scan:02X}) · {dev_tag} [{reason}]"
        )

    # ---------------- UI frame polling ----------------
    def poll_foreground(self) -> None:
        now = time.perf_counter()
        if now - self._last_fg_poll < 0.35:
            return
        self._last_fg_poll = now
        fg = foreground_info()
        self.current_fg = fg
        self._sync_mouse_hook(fg)
        if not fg.process or fg.pid == self.own_pid:
            return
        # Maintain recent unique (process, title) list (max 15)
        key = (fg.process.casefold(), fg.title)
        self.recent_windows = [
            w for w in self.recent_windows if (w.process.casefold(), w.title) != key
        ]
        self.recent_windows.insert(0, fg)
        if len(self.recent_windows) > 15:
            del self.recent_windows[15:]

    def drain_events(self, limit: int = 256) -> list[EngineEvent]:
        out: list[EngineEvent] = []
        for _ in range(limit):
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                break
        return out

    def list_devices(self) -> list[RawDeviceInfo]:
        return list_raw_devices(include_hid=True)

    def is_visual_busy(self) -> bool:
        now = time.perf_counter()
        if self.debouncer.any_visual_active(now):
            return True
        if any(now < ts for ts in self.remote_flash_until.values()):
            return True
        if self.remapper.mode.is_remote():
            return True
        return (now - self.last_activity_ts) < 0.45
