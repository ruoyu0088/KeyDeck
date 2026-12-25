"""87-key TKL main-keyboard state model and chatter (double-type) debouncer."""

from __future__ import annotations

from collections import deque
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .keymap import HookKey, MEDIA_VKS, key_name

KEY_FLASH_MIN_SEC = 0.065
TOTAL_COLS = 74

# 87-key TKL layout: (grid_row, start_col, span_cols, label, key_id)
LAYOUT_87: tuple[tuple[int, int, int, str, str], ...] = (
    # Row 0: Function row
    (0, 0,  4, "Esc",   "esc"),
    (0, 8,  4, "F1",    "f1"),
    (0, 12, 4, "F2",    "f2"),
    (0, 16, 4, "F3",    "f3"),
    (0, 20, 4, "F4",    "f4"),
    (0, 26, 4, "F5",    "f5"),
    (0, 30, 4, "F6",    "f6"),
    (0, 34, 4, "F7",    "f7"),
    (0, 38, 4, "F8",    "f8"),
    (0, 44, 4, "F9",    "f9"),
    (0, 48, 4, "F10",   "f10"),
    (0, 52, 4, "F11",   "f11"),
    (0, 56, 4, "F12",   "f12"),
    (0, 62, 4, "PrtSc", "print_screen"),
    (0, 66, 4, "ScrLk", "scroll_lock"),
    (0, 70, 4, "Pause", "pause"),
    # Row 2: Number row
    (2, 0,  4, "`",     "`"),
    (2, 4,  4, "1",     "1"),
    (2, 8,  4, "2",     "2"),
    (2, 12, 4, "3",     "3"),
    (2, 16, 4, "4",     "4"),
    (2, 20, 4, "5",     "5"),
    (2, 24, 4, "6",     "6"),
    (2, 28, 4, "7",     "7"),
    (2, 32, 4, "8",     "8"),
    (2, 36, 4, "9",     "9"),
    (2, 40, 4, "0",     "0"),
    (2, 44, 4, "-",     "-"),
    (2, 48, 4, "=",     "="),
    (2, 52, 8, "Back",  "backspace"),
    (2, 62, 4, "Ins",   "insert"),
    (2, 66, 4, "Home",  "home"),
    (2, 70, 4, "PgUp",  "page_up"),
    # Row 3: QWERTY
    (3, 0,  6, "Tab",   "tab"),
    (3, 6,  4, "Q",     "q"),
    (3, 10, 4, "W",     "w"),
    (3, 14, 4, "E",     "e"),
    (3, 18, 4, "R",     "r"),
    (3, 22, 4, "T",     "t"),
    (3, 26, 4, "Y",     "y"),
    (3, 30, 4, "U",     "u"),
    (3, 34, 4, "I",     "i"),
    (3, 38, 4, "O",     "o"),
    (3, 42, 4, "P",     "p"),
    (3, 46, 4, "[",     "["),
    (3, 50, 4, "]",     "]"),
    (3, 54, 6, "\\",    "\\"),
    (3, 62, 4, "Del",   "delete"),
    (3, 66, 4, "End",   "end"),
    (3, 70, 4, "PgDn",  "page_down"),
    # Row 4: ASDF
    (4, 0,  7, "Caps",  "caps_lock"),
    (4, 7,  4, "A",     "a"),
    (4, 11, 4, "S",     "s"),
    (4, 15, 4, "D",     "d"),
    (4, 19, 4, "F",     "f"),
    (4, 23, 4, "G",     "g"),
    (4, 27, 4, "H",     "h"),
    (4, 31, 4, "J",     "j"),
    (4, 35, 4, "K",     "k"),
    (4, 39, 4, "L",     "l"),
    (4, 43, 4, ";",     ";"),
    (4, 47, 4, "'",     "'"),
    (4, 51, 9, "Enter", "enter"),
    # Row 5: ZXCV + Up
    (5, 0,  9,  "Shift", "shift_l"),
    (5, 9,  4,  "Z",     "z"),
    (5, 13, 4,  "X",     "x"),
    (5, 17, 4,  "C",     "c"),
    (5, 21, 4,  "V",     "v"),
    (5, 25, 4,  "B",     "b"),
    (5, 29, 4,  "N",     "n"),
    (5, 33, 4,  "M",     "m"),
    (5, 37, 4,  ",",     ","),
    (5, 41, 4,  ".",     "."),
    (5, 45, 4,  "/",     "/"),
    (5, 49, 11, "Shift", "shift_r"),
    (5, 66, 4,  "↑",     "up"),
    # Row 6: Control row + Arrows
    (6, 0,  5,  "Ctrl",  "ctrl_l"),
    (6, 5,  5,  "Win",   "cmd_l"),
    (6, 10, 5,  "Alt",   "alt_l"),
    (6, 15, 25, "Space", "space"),
    (6, 40, 5,  "Alt",   "alt_r"),
    (6, 45, 5,  "Win",   "cmd_r"),
    (6, 50, 5,  "Menu",  "menu"),
    (6, 55, 5,  "Ctrl",  "ctrl_r"),
    (6, 62, 4,  "←",     "left"),
    (6, 66, 4,  "↓",     "down"),
    (6, 70, 4,  "→",     "right"),
)

VK_TO_TKL: dict[int, str] = {
    **{ord(c): c.lower() for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **{ord(c): c for c in "0123456789"},
    0x1B: "esc",
    **{0x70 + i: f"f{i + 1}" for i in range(12)},
    0x2C: "print_screen",
    0x91: "scroll_lock",
    0x13: "pause",
    0x2D: "insert",
    0x2E: "delete",
    0x24: "home",
    0x23: "end",
    0x21: "page_up",
    0x22: "page_down",
    0x25: "left",
    0x26: "up",
    0x27: "right",
    0x28: "down",
    0x08: "backspace",
    0x09: "tab",
    0x0D: "enter",
    0x10: "shift_l",
    0xA0: "shift_l",
    0xA1: "shift_r",
    0x11: "ctrl_l",
    0xA2: "ctrl_l",
    0xA3: "ctrl_r",
    0x12: "alt_l",
    0xA4: "alt_l",
    0xA5: "alt_r",
    0x5B: "cmd_l",
    0x5C: "cmd_r",
    0x5D: "menu",
    0x14: "caps_lock",
    0x20: "space",
    0xC0: "`",
    0xBD: "-",
    0xBB: "=",
    0xDB: "[",
    0xDD: "]",
    0xDC: "\\",
    0xBA: ";",
    0xDE: "'",
    0xBC: ",",
    0xBE: ".",
    0xBF: "/",
}


@dataclass
class KeyVisualState:
    label: str
    count: int = 0
    press_total: int = 0
    down: bool = False
    flash_until: float = 0.0
    last_release: float | None = None
    min_dt_ms: float | None = None
    last_dt_ms: float | None = None


class DebouncerEngine:
    """Main-keyboard-only chatter detector and optional hook-level suppressor."""

    def __init__(
        self,
        *,
        threshold_ms: int = 50,
        suppress_enabled: bool = True,
        on_chatter: Callable[[str, str, float, bool], None] | None = None,
        on_activity: Callable[[str, str, int], None] | None = None,
        on_unmapped_key: Callable[[HookKey, str], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.threshold_ms = max(1, min(500, int(threshold_ms)))
        self.suppress_enabled = bool(suppress_enabled)
        self.on_chatter = on_chatter
        self.on_activity = on_activity
        self.on_unmapped_key = on_unmapped_key

        self._hook_last_release: dict[int, float] = {}
        self._hook_suppressed: set[int] = set()
        self._unmapped_down: set[int] = set()
        self.recent_intervals: deque[tuple[str, float, bool]] = deque(maxlen=60)
        self.keys: dict[str, KeyVisualState] = {
            kid: KeyVisualState(label=label) for _, _, _, label, kid in LAYOUT_87
        }
        self.last_status: str = "主键盘监听就绪（双击防抖仅作用于主键盘）"

    def set_config(self, threshold_ms: int, suppress_enabled: bool) -> None:
        with self._lock:
            self.threshold_ms = max(1, min(500, int(threshold_ms)))
            self.suppress_enabled = bool(suppress_enabled)

    def reset(self) -> None:
        with self._lock:
            self._hook_last_release.clear()
            self._hook_suppressed.clear()
            self._unmapped_down.clear()
            self.recent_intervals.clear()
            for st in self.keys.values():
                st.count = 0
                st.press_total = 0
                st.down = False
                st.flash_until = 0.0
                st.last_release = None
                st.min_dt_ms = None
                st.last_dt_ms = None
            self.last_status = "主键盘状态与双击计数已重置"

    def on_hook_key(self, event: HookKey, *, is_remote: bool, now: float | None = None) -> bool:
        """Process a physical hook event. Returns True to swallow chatter.

        Strictly ignores remote-device events (main keyboard only).
        Keys outside the 87-key TKL layout are reported via ``on_unmapped_key``.
        """
        if is_remote:
            return False
        if event.injected and event.vk not in MEDIA_VKS:
            return False

        kid = VK_TO_TKL.get(event.vk)
        if not kid:
            notify_name: str | None = None
            with self._lock:
                if event.down:
                    if event.vk not in self._unmapped_down:
                        self._unmapped_down.add(event.vk)
                        notify_name = key_name(event.vk)
                        self.last_status = (
                            f"非87键按键：{notify_name} (VK=0x{event.vk:02X}, Scan=0x{event.scan:02X})"
                        )
                else:
                    self._unmapped_down.discard(event.vk)
            if notify_name is not None and self.on_unmapped_key is not None:
                self.on_unmapped_key(event, notify_name)
            return False

        now_perf = time.perf_counter() if now is None else now
        chatter_info: tuple[str, str, float, bool] | None = None
        activity_info: tuple[str, str, int] | None = None
        swallow = False

        with self._lock:
            st = self.keys[kid]
            if event.down:
                if event.vk in self._hook_suppressed:
                    return True

                last_rel = self._hook_last_release.get(event.vk)
                if last_rel is not None and not st.down:
                    dt_ms = (now_perf - last_rel) * 1000.0
                    is_chatter = dt_ms < self.threshold_ms
                    if dt_ms <= 500.0:
                        st.last_dt_ms = dt_ms
                        if st.min_dt_ms is None or dt_ms < st.min_dt_ms:
                            st.min_dt_ms = dt_ms
                        self.recent_intervals.append((st.label, dt_ms, is_chatter))
                    if is_chatter:
                        st.count += 1
                        st.flash_until = now_perf + KEY_FLASH_MIN_SEC
                        self.last_status = f"检测到双击：{st.label}（Δt={dt_ms:.1f} ms）"
                        if self.suppress_enabled:
                            self._hook_suppressed.add(event.vk)
                            swallow = True
                            chatter_info = (kid, st.label, dt_ms, True)
                        else:
                            chatter_info = (kid, st.label, dt_ms, False)

                if not swallow and not st.down:
                    st.down = True
                    st.flash_until = now_perf + KEY_FLASH_MIN_SEC
                    st.press_total += 1
                    self.last_status = f"当前按下：{st.label}（累计 {st.press_total} 次）"
                    activity_info = (kid, st.label, st.press_total)
            else:
                if event.vk in self._hook_suppressed:
                    self._hook_suppressed.discard(event.vk)
                    self._hook_last_release[event.vk] = now_perf
                    return True
                if st.down:
                    st.down = False
                    st.last_release = time.time()
                self._hook_last_release[event.vk] = now_perf

        if chatter_info is not None and self.on_chatter is not None:
            self.on_chatter(*chatter_info)
        if activity_info is not None and self.on_activity is not None:
            self.on_activity(*activity_info)
        return swallow

    def snapshot_stats(self) -> tuple[int, int, int, int]:
        with self._lock:
            tested = sum(1 for k in self.keys.values() if k.press_total > 0)
            total_press = sum(k.press_total for k in self.keys.values())
            total_chatter = sum(k.count for k in self.keys.values())
            return tested, len(self.keys), total_press, total_chatter

    def snapshot_intervals(self) -> list[tuple[str, float, bool]]:
        with self._lock:
            return list(self.recent_intervals)

    def snapshot_top_risk_keys(self, limit: int = 20) -> list[tuple[str, int, int, float | None]]:
        """Return (label, chatter_count, press_total, min_dt_ms) sorted by risk."""
        with self._lock:
            rows = [
                (k.label, k.count, k.press_total, k.min_dt_ms)
                for k in self.keys.values()
                if k.count > 0 or k.min_dt_ms is not None
            ]
        rows.sort(key=lambda r: (-r[1], r[3] if r[3] is not None else 9999.0, -r[2]))
        return rows[:limit]

    def any_visual_active(self, now_perf: float | None = None) -> bool:
        t = time.perf_counter() if now_perf is None else now_perf
        with self._lock:
            return any(k.down or t < k.flash_until for k in self.keys.values())
