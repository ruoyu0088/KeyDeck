#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
87键（TKL）机械键盘双击（Chattering / Double-trigger）检测与防重复触发器
(Dear ImGui 单进程 run_async 版)

架构：
    - 单进程运行：pynput 键盘钩子在后台线程运行，GUI 主循环通过 `immapp.run_async()` 运行。
    - `run_async()` 在 C++ 侧使用 `EarlyReturn` 不阻塞，把空闲等待移到 Python 的
      `await asyncio.sleep(wait_time)` 中，从而在空闲降频期间释放 Python GIL，
      避免同进程键盘监听线程被 C++ 休眠锁死，同时保持极低的空闲 CPU 占用。

依赖：
    pip install imgui-bundle pynput
"""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue
from typing import Dict, List, Optional, Tuple

try:
    from imgui_bundle import imgui
    from imgui_kit import (
        DesktopApp,
        ThemePalette,
        blend_vec4,
        default_settings_path,
        list_themes,
        with_alpha,
    )
except ImportError:
    raise SystemExit("需要先安装依赖：pip install imgui-bundle 与 imgui-kit")

try:
    from pynput import keyboard
except ImportError:
    raise SystemExit("需要先安装依赖：pip install pynput")


# ============================ 基础配置 ============================
DEFAULT_THRESHOLD_MS = 50       # 默认双击判定阈值（毫秒）
DEFAULT_SUPPRESS = True         # Windows 下默认启用防重复触发
TOTAL_COLS = 74                 # 60列主键盘(15U) + 2列间距(0.5U) + 12列编辑/方向区(3U)
MAX_LOG_LINES = 5000            # 日志最大保留条数
KEY_FLASH_MIN_SEC = 0.065       # 短按最小视觉高亮时长（秒），防止单帧内按下+抬起吞掉闪烁

APP_TITLE = "87键机械键盘状态与双击检测 / 防重复触发"

# ============================ 87键 TKL 键盘布局 ============================
# 网格精度：1U = 4 列。每项：(grid_row, start_col, span_cols, 显示文本, 键 ID)
# row=1 为功能区与主键区之间的视觉间隔空行
LAYOUT_87: List[Tuple[int, int, int, str, str]] = [
    # ---- Row 0: 功能键区 (13主功能 + 3系统键 = 16键) ----
    (0, 0,  4, 'Esc',   'esc'),
    (0, 8,  4, 'F1',    'f1'),
    (0, 12, 4, 'F2',    'f2'),
    (0, 16, 4, 'F3',    'f3'),
    (0, 20, 4, 'F4',    'f4'),
    (0, 26, 4, 'F5',    'f5'),
    (0, 30, 4, 'F6',    'f6'),
    (0, 34, 4, 'F7',    'f7'),
    (0, 38, 4, 'F8',    'f8'),
    (0, 44, 4, 'F9',    'f9'),
    (0, 48, 4, 'F10',   'f10'),
    (0, 52, 4, 'F11',   'f11'),
    (0, 56, 4, 'F12',   'f12'),
    (0, 62, 4, 'PrtSc', 'print_screen'),
    (0, 66, 4, 'ScrLk', 'scroll_lock'),
    (0, 70, 4, 'Pause', 'pause'),

    # ---- Row 2: 数字行 (14 + 3 = 17键) ----
    (2, 0,  4, '`',    '`'),
    (2, 4,  4, '1',    '1'),
    (2, 8,  4, '2',    '2'),
    (2, 12, 4, '3',    '3'),
    (2, 16, 4, '4',    '4'),
    (2, 20, 4, '5',    '5'),
    (2, 24, 4, '6',    '6'),
    (2, 28, 4, '7',    '7'),
    (2, 32, 4, '8',    '8'),
    (2, 36, 4, '9',    '9'),
    (2, 40, 4, '0',    '0'),
    (2, 44, 4, '-',    '-'),
    (2, 48, 4, '=',    '='),
    (2, 52, 8, 'Back', 'backspace'),
    (2, 62, 4, 'Ins',  'insert'),
    (2, 66, 4, 'Home', 'home'),
    (2, 70, 4, 'PgUp', 'page_up'),

    # ---- Row 3: 字母上排 (14 + 3 = 17键) ----
    (3, 0,  6, 'Tab',  'tab'),
    (3, 6,  4, 'Q',    'q'),
    (3, 10, 4, 'W',    'w'),
    (3, 14, 4, 'E',    'e'),
    (3, 18, 4, 'R',    'r'),
    (3, 22, 4, 'T',    't'),
    (3, 26, 4, 'Y',    'y'),
    (3, 30, 4, 'U',    'u'),
    (3, 34, 4, 'I',    'i'),
    (3, 38, 4, 'O',    'o'),
    (3, 42, 4, 'P',    'p'),
    (3, 46, 4, '[',    '['),
    (3, 50, 4, ']',    ']'),
    (3, 54, 6, '\\',   '\\'),
    (3, 62, 4, 'Del',  'delete'),
    (3, 66, 4, 'End',  'end'),
    (3, 70, 4, 'PgDn', 'page_down'),

    # ---- Row 4: 字母中排 (13键) ----
    (4, 0,  7, 'Caps',  'caps_lock'),
    (4, 7,  4, 'A',     'a'),
    (4, 11, 4, 'S',     's'),
    (4, 15, 4, 'D',     'd'),
    (4, 19, 4, 'F',     'f'),
    (4, 23, 4, 'G',     'g'),
    (4, 27, 4, 'H',     'h'),
    (4, 31, 4, 'J',     'j'),
    (4, 35, 4, 'K',     'k'),
    (4, 39, 4, 'L',     'l'),
    (4, 43, 4, ';',     ';'),
    (4, 47, 4, "'",     "'"),
    (4, 51, 9, 'Enter', 'enter'),

    # ---- Row 5: 字母下排 + 上方向键 (12 + 1 = 13键) ----
    (5, 0,  9,  'Shift', 'shift_l'),
    (5, 9,  4,  'Z',     'z'),
    (5, 13, 4,  'X',     'x'),
    (5, 17, 4,  'C',     'c'),
    (5, 21, 4,  'V',     'v'),
    (5, 25, 4,  'B',     'b'),
    (5, 29, 4,  'N',     'n'),
    (5, 33, 4,  'M',     'm'),
    (5, 37, 4,  ',',     ','),
    (5, 41, 4,  '.',     '.'),
    (5, 45, 4,  '/',     '/'),
    (5, 49, 11, 'Shift', 'shift_r'),
    (5, 66, 4,  '↑',     'up'),

    # ---- Row 6: 控制行 + 左下右方向键 (8 + 3 = 11键) ----
    (6, 0,  5,  'Ctrl',  'ctrl_l'),
    (6, 5,  5,  'Win',   'cmd_l'),
    (6, 10, 5,  'Alt',   'alt_l'),
    (6, 15, 25, 'Space', 'space'),
    (6, 40, 5,  'Alt',   'alt_r'),
    (6, 45, 5,  'Win',   'cmd_r'),
    (6, 50, 5,  'Menu',  'menu'),
    (6, 55, 5,  'Ctrl',  'ctrl_r'),
    (6, 62, 4,  '←',     'left'),
    (6, 66, 4,  '↓',     'down'),
    (6, 70, 4,  '→',     'right'),
]


# ============================ 按键归一化 ============================
KEYMAP: Dict[str, str] = {
    'shift': 'shift_l', 'shift_l': 'shift_l', 'shift_r': 'shift_r',
    'ctrl': 'ctrl_l',   'ctrl_l': 'ctrl_l',   'ctrl_r': 'ctrl_r',
    'alt': 'alt_l',     'alt_l': 'alt_l',     'alt_r': 'alt_r',
    'alt_gr': 'alt_r',
    'cmd': 'cmd_l',     'cmd_l': 'cmd_l',     'cmd_r': 'cmd_r',
    'caps_lock': 'caps_lock', 'tab': 'tab', 'space': 'space',
    'enter': 'enter', 'backspace': 'backspace', 'menu': 'menu',
    'esc': 'esc',
    'f1': 'f1', 'f2': 'f2', 'f3': 'f3', 'f4': 'f4',
    'f5': 'f5', 'f6': 'f6', 'f7': 'f7', 'f8': 'f8',
    'f9': 'f9', 'f10': 'f10', 'f11': 'f11', 'f12': 'f12',
    'print_screen': 'print_screen', 'scroll_lock': 'scroll_lock', 'pause': 'pause',
    'insert': 'insert', 'delete': 'delete',
    'home': 'home', 'end': 'end',
    'page_up': 'page_up', 'page_down': 'page_down',
    'up': 'up', 'down': 'down', 'left': 'left', 'right': 'right',
}

SHIFT_MAP: Dict[str, str] = {
    '~': '`', '!': '1', '@': '2', '#': '3', '$': '4', '%': '5',
    '^': '6', '&': '7', '*': '8', '(': '9', ')': '0', '_': '-', '+': '=',
    '{': '[', '}': ']', '|': '\\', ':': ';', '"': "'",
    '<': ',', '>': '.', '?': '/',
}


def normalize_key(key) -> Optional[str]:
    """把 pynput 的按键对象映射为布局中的键 ID，不在布局中则返回 None。"""
    if isinstance(key, keyboard.Key):
        return KEYMAP.get(key.name, key.name)
    ch = getattr(key, 'char', None)
    if not ch:
        return None
    if ch in SHIFT_MAP:
        return SHIFT_MAP[ch]
    return ch.lower()


# Windows 虚拟键码 → 布局中的键 ID（用于系统钩子层过滤重复事件）
VK_KEYMAP: Dict[int, str] = {
    **{ord(c): c.lower() for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'},
    **{ord(c): c for c in '0123456789'},
    0x1B: 'esc',
    **{0x70 + i: f'f{i + 1}' for i in range(12)},
    0x2C: 'print_screen', 0x91: 'scroll_lock', 0x13: 'pause',
    0x2D: 'insert', 0x2E: 'delete',
    0x24: 'home',   0x23: 'end',
    0x21: 'page_up', 0x22: 'page_down',
    0x25: 'left', 0x26: 'up', 0x27: 'right', 0x28: 'down',
    0x08: 'backspace', 0x09: 'tab', 0x0D: 'enter',
    0x10: 'shift_l', 0xA0: 'shift_l', 0xA1: 'shift_r',
    0x11: 'ctrl_l',  0xA2: 'ctrl_l',  0xA3: 'ctrl_r',
    0x12: 'alt_l',   0xA4: 'alt_l',   0xA5: 'alt_r',
    0x5B: 'cmd_l',   0x5C: 'cmd_r',   0x5D: 'menu',
    0x14: 'caps_lock', 0x20: 'space',
    0xC0: '`', 0xBD: '-', 0xBB: '=', 0xDB: '[',
    0xDD: ']', 0xDC: '\\', 0xBA: ';', 0xDE: "'",
    0xBC: ',', 0xBE: '.', 0xBF: '/',
}


# ============================ 键盘动态主题配色 ============================
@dataclass(frozen=True)
class KeyboardColors:
    kb_chassis: imgui.ImVec4
    kb_chassis_border: imgui.ImVec4
    key_idle: imgui.ImVec4
    key_idle_test: imgui.ImVec4
    key_idle_hit: imgui.ImVec4
    key_press: imgui.ImVec4
    key_press_hit: imgui.ImVec4
    key_border: imgui.ImVec4
    key_border_hover: imgui.ImVec4
    key_shadow: imgui.ImVec4
    key_fg: imgui.ImVec4
    key_press_fg: imgui.ImVec4
    key_state_press_fg: imgui.ImVec4
    key_test_fg: imgui.ImVec4
    key_hit_fg: imgui.ImVec4
    log_hit_fg: imgui.ImVec4
    log_sys_fg: imgui.ImVec4


def derive_keyboard_colors(t: ThemePalette) -> KeyboardColors:
    if t.is_dark:
        kb_chassis = blend_vec4(t.window_bg, imgui.ImVec4(0.0, 0.0, 0.0, 1.0), 0.25)
        key_idle = t.input_bg
        key_idle_test = blend_vec4(t.input_bg, t.green, 0.24)
        key_idle_hit = blend_vec4(t.input_bg, t.red, 0.34)
        key_shadow = with_alpha(blend_vec4(t.window_bg, imgui.ImVec4(0.0, 0.0, 0.0, 1.0), 0.60), 0.70)
    else:
        kb_chassis = blend_vec4(t.window_bg, t.border, 0.45)
        key_idle = t.card_bg
        key_idle_test = blend_vec4(t.card_bg, t.green, 0.18)
        key_idle_hit = blend_vec4(t.card_bg, t.red, 0.18)
        key_shadow = with_alpha(t.border, 0.55)
    return KeyboardColors(
        kb_chassis=kb_chassis,
        kb_chassis_border=t.border,
        key_idle=key_idle,
        key_idle_test=key_idle_test,
        key_idle_hit=key_idle_hit,
        key_press=t.accent,
        key_press_hit=t.red,
        key_border=t.border,
        key_border_hover=t.accent_hover,
        key_shadow=key_shadow,
        key_fg=t.text,
        key_press_fg=t.text_on_accent,
        key_state_press_fg=blend_vec4(t.text_on_accent, t.accent_hover, 0.25),
        key_test_fg=t.green,
        key_hit_fg=t.red,
        log_hit_fg=t.red,
        log_sys_fg=t.text_muted,
    )


# ============================ 主应用 ============================
class KeyboardDebouncerImGuiApp(DesktopApp):

    def __init__(self, initial_theme: Optional[str] = None, start_listener: bool = True) -> None:
        self._is_windows = (os.name == "nt")
        script_dir = Path(__file__).resolve().parent
        super().__init__(
            app_id="Scripts.KeyboardDoubleType.Async",
            title=APP_TITLE,
            size=(1160, 760),
            min_size=(860, 560),
            icon_path=str(script_dir / "keyboard.png"),
            ico_path=str(script_dir / "keyboard.ico"),
            default_theme=initial_theme or "light",
            settings_path=default_settings_path("KeyboardDoubleType"),
            settings_defaults={
                "threshold_ms": DEFAULT_THRESHOLD_MS,
                "suppress_enabled": self._is_windows and DEFAULT_SUPPRESS,
            },
        )
        if initial_theme:
            self.request_theme(initial_theme)

        # 键盘与单进程后台线程监听状态
        self.queue: Queue = Queue()
        self.keys: Dict[str, dict] = {}
        for _, _, _, label, kid in LAYOUT_87:
            self.keys[kid] = {
                'label': label,
                'count': 0,
                'press_total': 0,
                'down': False,
                'flash_until': 0.0,
                'last_release': None,
            }

        self.threshold_ms: int = max(1, min(500, int(self.settings.get("threshold_ms", DEFAULT_THRESHOLD_MS))))
        self.suppress_enabled: bool = self._is_windows and bool(self.settings.get("suppress_enabled", DEFAULT_SUPPRESS))
        self._filter_threshold_ms: int = self.threshold_ms
        self._filter_enabled: bool = self.suppress_enabled
        self._hook_last_release: Dict[int, float] = {}
        self._hook_suppressed: set = set()

        self.status_text: str = "监听中 · 87键全区域就绪（单进程 run_async）"
        self.logs: List[Tuple[str, str]] = []   # (kind: 'hit'|'sys', message)
        self._scroll_log_to_bottom: bool = False
        self._last_activity_ts: float = 0.0

        self.listener: Optional[keyboard.Listener] = None
        if start_listener:
            self._start_listener()

    # ---------------- 全局监听（同进程后台线程 + run_async Python 休眠释放 GIL） ----------------
    def _start_listener(self) -> None:
        kwargs = dict(
            on_press=self._on_press_raw,
            on_release=self._on_release_raw,
        )
        if self._is_windows:
            kwargs['win32_event_filter'] = self._win32_event_filter
        self.listener = keyboard.Listener(**kwargs)
        self.listener.daemon = True
        self.listener.start()

    def stop_listener(self) -> None:
        if self.listener is not None:
            try:
                self.listener.stop()
            except Exception:
                pass
            self.listener = None

    def _win32_event_filter(self, msg, data) -> None:
        if not self._filter_enabled:
            return

        is_down = msg in (0x0100, 0x0104)
        is_up = msg in (0x0101, 0x0105)
        if not (is_down or is_up):
            return

        vk = int(data.vkCode)
        kid = VK_KEYMAP.get(vk)
        if not kid:
            return

        now = time.perf_counter()

        if is_down:
            if vk in self._hook_suppressed:
                if self.listener is not None:
                    self.listener.suppress_event()
                return

            last_release = self._hook_last_release.get(vk)
            if last_release is not None:
                dt_ms = (now - last_release) * 1000.0
                if dt_ms < self._filter_threshold_ms:
                    self._hook_suppressed.add(vk)
                    self.queue.put(('chatter', kid, dt_ms, time.time()))
                    if self.listener is not None:
                        self.listener.suppress_event()
                    return
        else:
            if vk in self._hook_suppressed:
                self._hook_suppressed.discard(vk)
                self._hook_last_release[vk] = now
                if self.listener is not None:
                    self.listener.suppress_event()
                return
            self._hook_last_release[vk] = now

    def _on_press_raw(self, key) -> None:
        kid = normalize_key(key)
        if kid:
            self.queue.put(('press', kid, time.time()))

    def _on_release_raw(self, key) -> None:
        kid = normalize_key(key)
        if kid:
            self.queue.put(('release', kid, time.time()))

    # ---------------- 事件处理 ----------------
    def _drain_queue(self) -> bool:
        self._filter_threshold_ms = max(1, int(self.threshold_ms))
        self._filter_enabled = self._is_windows and bool(self.suppress_enabled)

        had_events = False
        processed = 0
        while processed < 512:
            try:
                item = self.queue.get_nowait()
            except Empty:
                break
            had_events = True
            processed += 1
            try:
                evt = item[0]
                if evt == 'chatter':
                    _, kid, dt_ms, t = item
                    self._handle_chatter(kid, dt_ms, t)
                else:
                    _, kid, t = item
                    if evt == 'press':
                        self._handle_press(kid, t)
                    else:
                        self._handle_release(kid, t)
            except Exception as e:
                print("处理事件出错:", e)

        if had_events:
            self._last_activity_ts = time.perf_counter()
        return had_events

    def _handle_chatter(self, kid: str, dt_ms: float, t: float) -> None:
        k = self.keys.get(kid)
        if k is None:
            return
        k['count'] += 1
        k['flash_until'] = time.perf_counter() + KEY_FLASH_MIN_SEC
        self._log_double(k, dt_ms, t, intercepted=True)

    def _handle_press(self, kid: str, t: float) -> None:
        k = self.keys.get(kid)
        if k is None or k['down']:
            return

        if k['last_release'] is not None:
            dt_ms = (t - k['last_release']) * 1000.0
            if dt_ms < max(1, int(self.threshold_ms)):
                k['count'] += 1
                self._log_double(k, dt_ms, t, intercepted=False)

        k['down'] = True
        k['flash_until'] = time.perf_counter() + KEY_FLASH_MIN_SEC
        k['press_total'] += 1
        self.status_text = f"当前按下：{k['label']}（累计触发 {k['press_total']} 次）"

    def _handle_release(self, kid: str, t: float) -> None:
        k = self.keys.get(kid)
        if k is None or not k['down']:
            return
        k['down'] = False
        k['last_release'] = t

    # ---------------- 日志与操作 ----------------
    @staticmethod
    def _fmt_time(t: float) -> str:
        return (
            time.strftime('%H:%M:%S', time.localtime(t))
            + '.%03d' % int((t % 1) * 1000)
        )

    def _append_log(self, kind: str, msg: str) -> None:
        self.logs.append((kind, msg))
        if len(self.logs) > MAX_LOG_LINES:
            del self.logs[:len(self.logs) - MAX_LOG_LINES]
        self._scroll_log_to_bottom = True

    def _log_double(self, k: dict, dt_ms: float, t: float, intercepted: bool = False) -> None:
        tag = "[已拦截]" if intercepted else "[仅记录]"
        self._append_log(
            'hit',
            f"{self._fmt_time(t)}   [{k['label']:<6s}]   双击 #{k['count']:<3d}   Δt = {dt_ms:5.1f} ms   {tag}",
        )
        self.status_text = f"最近一次双击：{k['label']}（Δt={dt_ms:.1f} ms）"

    def reset_counts(self) -> None:
        self._hook_last_release.clear()
        self._hook_suppressed.clear()
        for k in self.keys.values():
            k['count'] = 0
            k['press_total'] = 0
            k['down'] = False
            k['flash_until'] = 0.0
            k['last_release'] = None
        self._append_log('sys', '———  所有按键状态与双击计数已重置  ———')
        self.status_text = "状态与计数已重置"

    def clear_log(self) -> None:
        self.logs.clear()

    # ---------------- 生命周期回调 ----------------
    def on_before_exit(self) -> None:
        self.stop_listener()

    def on_settings_save(self) -> None:
        self.settings.set("threshold_ms", int(self.threshold_ms))
        self.settings.set("suppress_enabled", bool(self.suppress_enabled))

    def is_busy(self) -> bool:
        now_perf = time.perf_counter()
        any_visual_active = any(k['down'] or (now_perf < k['flash_until']) for k in self.keys.values())
        recently_active = (now_perf - self._last_activity_ts) < 0.4
        return any_visual_active or recently_active

    def on_pre_new_frame(self) -> None:
        self._drain_queue()

    # ---------------- 主界面渲染 ----------------
    def render_body(self) -> None:
        self._render_toolbar()
        self._render_keyboard_panel()
        self._render_legend_and_stats()
        self._render_log_panel()

    def _render_toolbar(self) -> None:
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() + style.window_padding.y * 1.6 + 2.0
        child_flags = imgui.ChildFlags_.borders
        win_flags = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse

        imgui.begin_child("##Toolbar", imgui.ImVec2(0.0, bar_h), child_flags, win_flags)
        try:
            imgui.align_text_to_frame_padding()
            imgui.text("双击判定阈值 (ms)：")
            imgui.same_line()

            imgui.set_next_item_width(115.0)
            changed, new_thr = imgui.input_int("##threshold", self.threshold_ms, 5, 25)
            if changed:
                self.threshold_ms = max(1, min(500, int(new_thr)))
                self._filter_threshold_ms = self.threshold_ms

            if self._is_windows:
                imgui.same_line(0.0, 14.0)
                cb_changed, new_sup = imgui.checkbox("拦截重复触发 (Windows)", self.suppress_enabled)
                if cb_changed:
                    self.suppress_enabled = new_sup
                    self._filter_enabled = new_sup
                    self.status_text = (
                        "防重复触发已启用（Windows 系统级过滤）"
                        if new_sup
                        else "仅记录模式：不会拦截按键"
                    )

            imgui.same_line(0.0, 14.0)
            if imgui.button("重置状态与计数"):
                self.reset_counts()

            imgui.same_line()
            if imgui.button("清空日志"):
                self.clear_log()
        finally:
            imgui.end_child()

    def _render_keyboard_panel(self) -> None:
        avail_w = imgui.get_content_region_avail().x
        # 根据可用宽度动态缩放键盘尺寸，同时限制合理上下界
        pad_outer = 14.0
        inner_w = max(680.0, avail_w - pad_outer * 2.0)
        unit = inner_w / TOTAL_COLS
        # 限制单键高度在 40~62px 之间，保持比例协调
        key_h = max(40.0, min(62.0, unit * 3.85))
        gap_row_h = max(10.0, key_h * 0.28)
        row_gap = 4.0
        col_gap = 4.0

        # 计算 7 行总高度：row 0, row 1(空行), row 2..6 (共6个按键行 + 1个空行)
        kb_content_h = 6 * key_h + 5 * row_gap + gap_row_h + row_gap
        panel_h = kb_content_h + pad_outer * 2.0 + 4.0

        child_flags = imgui.ChildFlags_.borders
        win_flags = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse

        kb_col = derive_keyboard_colors(self.theme)
        imgui.push_style_color(imgui.Col_.child_bg, kb_col.kb_chassis)
        imgui.push_style_color(imgui.Col_.border, kb_col.kb_chassis_border)
        imgui.begin_child("##KeyboardPanel", imgui.ImVec2(0.0, panel_h), child_flags, win_flags)
        try:
            origin = imgui.get_cursor_screen_pos()
            # 居中显示键盘矩阵
            kb_w = unit * TOTAL_COLS
            start_x = origin.x + max(0.0, (imgui.get_content_region_avail().x - kb_w) * 0.5)
            start_y = origin.y + 2.0

            row_y: Dict[int, float] = {}
            cur_y = start_y
            for r in range(7):
                row_y[r] = cur_y
                if r == 1:
                    cur_y += gap_row_h + row_gap
                else:
                    cur_y += key_h + row_gap

            dl = imgui.get_window_draw_list()
            mouse_pos = imgui.get_mouse_pos()
            hovered_window = imgui.is_window_hovered()

            col_shadow = imgui.get_color_u32(kb_col.key_shadow)
            col_border = imgui.get_color_u32(kb_col.key_border)
            col_border_hover = imgui.get_color_u32(kb_col.key_border_hover)
            col_idle = imgui.get_color_u32(kb_col.key_idle)
            col_idle_test = imgui.get_color_u32(kb_col.key_idle_test)
            col_idle_hit = imgui.get_color_u32(kb_col.key_idle_hit)
            col_press = imgui.get_color_u32(kb_col.key_press)
            col_press_hit = imgui.get_color_u32(kb_col.key_press_hit)
            col_fg = imgui.get_color_u32(kb_col.key_fg)
            col_press_fg = imgui.get_color_u32(kb_col.key_press_fg)
            col_state_press_fg = imgui.get_color_u32(kb_col.key_state_press_fg)
            col_test_fg = imgui.get_color_u32(kb_col.key_test_fg)
            col_hit_fg = imgui.get_color_u32(kb_col.key_hit_fg)

            main_font = self.fonts.ui_font
            main_size = max(11.0, min(self.fonts.ui_size, key_h * 0.31))
            small_size = max(10.0, min(self.fonts.ui_size * 0.78, key_h * 0.24))

            now_perf = time.perf_counter()
            hovered_kid: Optional[str] = None
            label_draw_items: List[Tuple[float, float, float, float, str, int]] = []
            badge_draw_items: List[Tuple[float, float, float, float, str, int, str, int]] = []

            # Pass 1: 绘制全部 87 个键帽背景与边框（避免在循环内频繁切换字体）
            for r, c, span, text, kid in LAYOUT_87:
                k = self.keys[kid]
                x0 = start_x + c * unit + col_gap * 0.5
                y0 = row_y[r]
                x1 = start_x + (c + span) * unit - col_gap * 0.5
                y1 = y0 + key_h

                is_hovered = (
                    hovered_window
                    and (x0 <= mouse_pos.x <= x1)
                    and (y0 <= mouse_pos.y <= y1)
                )
                if is_hovered:
                    hovered_kid = kid

                vis_down = k['down'] or (now_perf < k['flash_until'])

                if vis_down:
                    bg_u32 = col_press_hit if k['count'] else col_press
                    fg_u32 = col_press_fg
                    state_txt = "按下"
                    state_u32 = col_state_press_fg
                    cnt_u32 = col_press_fg
                    press_offset = 1.5
                else:
                    if k['count']:
                        bg_u32 = col_idle_hit
                    elif k['press_total'] > 0:
                        bg_u32 = col_idle_test
                    else:
                        bg_u32 = col_idle
                    fg_u32 = col_fg
                    state_txt = f"✓{k['press_total']}" if k['press_total'] > 0 else ""
                    state_u32 = col_test_fg
                    cnt_u32 = col_hit_fg
                    press_offset = 0.0

                if not vis_down:
                    dl.add_rect_filled(
                        imgui.ImVec2(x0, y0 + 2.5),
                        imgui.ImVec2(x1, y1 + 2.5),
                        col_shadow,
                        6.0,
                    )

                px0 = x0
                py0 = y0 + press_offset
                px1 = x1
                py1 = y1 + press_offset
                p0 = imgui.ImVec2(px0, py0)
                p1 = imgui.ImVec2(px1, py1)
                dl.add_rect_filled(p0, p1, bg_u32, 6.0)
                dl.add_rect(
                    p0, p1,
                    col_border_hover if is_hovered else col_border,
                    6.0, 1.5 if is_hovered else 1.0,
                )

                label_draw_items.append((px0, py0, px1, py1, text, fg_u32))
                cnt_txt = f"×{k['count']}" if k['count'] > 0 else ""
                if state_txt or cnt_txt:
                    badge_draw_items.append((px0, py0, px1, py1, state_txt, state_u32, cnt_txt, cnt_u32))

            # Pass 2: 仅 push_font 一次，批量绘制全部主键帽文字
            if main_font is not None:
                imgui.push_font(main_font, main_size)
            for px0, py0, px1, py1, text, fg_u32 in label_draw_items:
                txt_sz = imgui.calc_text_size(text)
                tx = px0 + ((px1 - px0) - txt_sz.x) * 0.5
                ty = py0 + (py1 - py0) * 0.36 - txt_sz.y * 0.5
                dl.add_text(imgui.ImVec2(tx, ty), fg_u32, text)
            if main_font is not None:
                imgui.pop_font()

            # Pass 3: 仅 push_font 一次，批量绘制全部状态与双击计数小字
            if badge_draw_items:
                if main_font is not None:
                    imgui.push_font(main_font, small_size)
                for px0, py0, px1, py1, state_txt, state_u32, cnt_txt, cnt_u32 in badge_draw_items:
                    if state_txt:
                        st_sz = imgui.calc_text_size(state_txt)
                        dl.add_text(
                            imgui.ImVec2(px0 + 4.0, py1 - st_sz.y - 3.0),
                            state_u32,
                            state_txt,
                        )
                    if cnt_txt:
                        cn_sz = imgui.calc_text_size(cnt_txt)
                        dl.add_text(
                            imgui.ImVec2(px1 - cn_sz.x - 4.0, py1 - cn_sz.y - 3.0),
                            cnt_u32,
                            cnt_txt,
                        )
                if main_font is not None:
                    imgui.pop_font()

            # 鼠标悬停显示详细统计 Tooltip
            if hovered_kid is not None:
                hk = self.keys[hovered_kid]
                imgui.begin_tooltip()
                imgui.text(f"按键：{hk['label']}  ({hovered_kid})")
                imgui.separator()
                imgui.text(f"累计触发：{hk['press_total']} 次")
                imgui.text(f"双击次数：{hk['count']} 次")
                if hk['last_release'] is not None:
                    imgui.text(f"最近释放：{self._fmt_time(hk['last_release'])}")
                imgui.end_tooltip()
        finally:
            imgui.end_child()
            imgui.pop_style_color(2)

    def _render_legend_and_stats(self) -> None:
        tested_keys = sum(1 for k in self.keys.values() if k['press_total'] > 0)
        total_presses = sum(k['press_total'] for k in self.keys.values())
        total_chatter = sum(k['count'] for k in self.keys.values())

        style = imgui.get_style()
        bar_h = imgui.get_text_line_height() + style.window_padding.y * 2.0 + 2.0
        imgui.begin_child(
            "##LegendStrip",
            imgui.ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            kb_col = derive_keyboard_colors(self.theme)
            dl = imgui.get_window_draw_list()
            swatches = [
                (kb_col.key_idle, "未测"),
                (kb_col.key_idle_test, "已测通"),
                (kb_col.key_idle_hit, "有双击记录"),
                (kb_col.key_press, "按下"),
            ]
            line_h = imgui.get_text_line_height()
            box_sz = max(11.0, line_h * 0.72)

            for idx, (col, label) in enumerate(swatches):
                if idx > 0:
                    imgui.same_line(0.0, 12.0)
                p = imgui.get_cursor_screen_pos()
                y_off = (line_h - box_sz) * 0.5
                dl.add_rect_filled(
                    imgui.ImVec2(p.x, p.y + y_off),
                    imgui.ImVec2(p.x + box_sz, p.y + y_off + box_sz),
                    imgui.get_color_u32(col),
                    3.0,
                )
                dl.add_rect(
                    imgui.ImVec2(p.x, p.y + y_off),
                    imgui.ImVec2(p.x + box_sz, p.y + y_off + box_sz),
                    imgui.get_color_u32(kb_col.key_border),
                    3.0,
                )
                imgui.dummy(imgui.ImVec2(box_sz, line_h))
                imgui.same_line(0.0, 5.0)
                imgui.text(label)

            imgui.same_line(0.0, 18.0)
            imgui.text_colored(self.theme.text_muted, "|")
            imgui.same_line(0.0, 14.0)
            imgui.text(f"已测：{tested_keys}/{len(self.keys)}")
            imgui.same_line(0.0, 12.0)
            imgui.text(f"总触发：{total_presses}")
            imgui.same_line(0.0, 12.0)
            chatter_col = kb_col.log_hit_fg if total_chatter > 0 else self.theme.text
            imgui.text_colored(chatter_col, f"双击：{total_chatter}")

            # 右对齐状态提示
            status_w = imgui.calc_text_size(self.status_text).x
            target_x = imgui.get_window_width() - style.window_padding.x - status_w
            imgui.same_line()
            if target_x > imgui.get_cursor_pos_x() + 12.0:
                imgui.set_cursor_pos_x(target_x)
            imgui.text_colored(self.theme.text_muted, self.status_text)
        finally:
            imgui.end_child()

    def _render_log_panel(self) -> None:
        imgui.begin_child(
            "##LogWrapper",
            imgui.ImVec2(0.0, 0.0),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            imgui.align_text_to_frame_padding()
            imgui.text(f"按键与双击检测日志 ({len(self.logs)})")

            copy_label = "复制日志"
            copy_w = imgui.calc_text_size(copy_label).x + imgui.get_style().frame_padding.x * 2.0
            target_x = imgui.get_window_width() - imgui.get_style().window_padding.x - copy_w
            imgui.same_line()
            if target_x > imgui.get_cursor_pos_x() + 8.0:
                imgui.set_cursor_pos_x(target_x)
            if imgui.button(copy_label):
                imgui.set_clipboard_text("\n".join(msg for _, msg in self.logs))
                self.status_text = "日志已复制到剪贴板"

            imgui.separator()

            # 实际可滚动的日志内容区域（使用等宽字体 + ListClipper 虚拟化）
            imgui.begin_child(
                "##LogScroll",
                imgui.ImVec2(0.0, 0.0),
                imgui.ChildFlags_.none,
                imgui.WindowFlags_.horizontal_scrollbar,
            )
            try:
                if self.fonts.mono_font is not None:
                    imgui.push_font(self.fonts.mono_font, self.fonts.mono_size)

                if not self.logs:
                    imgui.text_colored(
                        self.theme.text_muted,
                        "暂无双击记录。敲击键盘测试各按键状态，触发双击时会在此记录详细时间戳与间隔 (ms)。",
                    )
                else:
                    clipper = imgui.ListClipper()
                    clipper.begin(len(self.logs))
                    while clipper.step():
                        for idx in range(clipper.display_start, clipper.display_end):
                            kind, msg = self.logs[idx]
                            col = self.theme.red if kind == 'hit' else self.theme.text_muted
                            imgui.text_colored(col, msg)

                if self._scroll_log_to_bottom:
                    imgui.set_scroll_here_y(1.0)
                    self._scroll_log_to_bottom = False

                if self.fonts.mono_font is not None:
                    imgui.pop_font()
            finally:
                imgui.end_child()
        finally:
            imgui.end_child()

def main() -> None:
    theme_choices = [t.name for t in list_themes()]
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--theme", choices=theme_choices, default=None, help="初始主题（默认使用上次保存的主题）")
    parser.add_argument("--no-listener", action="store_true", help="禁用全局键盘监听（仅 UI 预览）")
    args = parser.parse_args()

    app = KeyboardDebouncerImGuiApp(
        initial_theme=args.theme,
        start_listener=not args.no_listener,
    )
    app.run(force_theme=args.theme)


if __name__ == "__main__":
    main()
