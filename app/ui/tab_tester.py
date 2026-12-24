"""Tab 2: Main-keyboard 87-key TKL tester and chatter (double-type) debouncer."""

from __future__ import annotations

from typing import Callable

from imgui_bundle import imgui
from imgui_kit import FontManager, SteppedSlider, ThemePalette, u32

from ..core.debouncer import DebouncerEngine
from .keyboard_canvas import derive_keyboard_colors, render_tkl_keyboard


class MainKeyboardTesterTab:
    def __init__(
        self,
        *,
        debouncer: DebouncerEngine,
        on_debouncer_changed: Callable[[int, bool], None],
        toast: Callable[[str, str], None],
    ) -> None:
        self.debouncer = debouncer
        self.on_debouncer_changed = on_debouncer_changed
        self.toast = toast

        self.threshold_slider = SteppedSlider(
            "##deb_thr",
            label="双击阈值(ms):",
            value=float(debouncer.threshold_ms),
            min_val=5.0,
            max_val=300.0,
            step=5.0,
            is_int=True,
            tooltip_text="同按键抬起后在此毫秒内再次按下即判定为机械键盘双击",
            on_change=self._on_threshold_changed,
        )

    def _on_threshold_changed(self, val: float) -> None:
        ms = max(1, min(500, int(round(val))))
        self.on_debouncer_changed(ms, self.debouncer.suppress_enabled)

    def sync_from_debouncer(self) -> None:
        self.threshold_slider.set_value(float(self.debouncer.threshold_ms), emit=False)

    def render(self, theme: ThemePalette, fonts: FontManager) -> None:
        self._render_toolbar(theme)
        render_tkl_keyboard(theme=theme, fonts=fonts, debouncer=self.debouncer)
        self._render_legend_and_stats(theme)

    def _render_toolbar(self, theme: ThemePalette) -> None:
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() + style.window_padding.y * 2.0 + 4.0
        imgui.begin_child(
            "##TesterToolbar",
            imgui.ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            imgui.begin_child(
                "##thr_wrap",
                imgui.ImVec2(430.0, imgui.get_frame_height() + 2.0),
                imgui.ChildFlags_.none,
                imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
            )
            try:
                self.threshold_slider.render()
            finally:
                imgui.end_child()

            imgui.same_line(0.0, 16.0)
            ch_sup, new_sup = imgui.checkbox("拦截重复触发（仅主键盘生效）", self.debouncer.suppress_enabled)
            if ch_sup:
                self.on_debouncer_changed(self.debouncer.threshold_ms, new_sup)
                self.toast(
                    "已开启主键盘双击拦截" if new_sup else "已切换为仅记录模式",
                    "ok" if new_sup else "info",
                )

            imgui.same_line(0.0, 16.0)
            if imgui.button("重置状态与计数"):
                self.debouncer.reset()
                self.toast("主键盘按键状态与计数已重置", "info")
        finally:
            imgui.end_child()

    def _render_legend_and_stats(self, theme: ThemePalette) -> None:
        tested, total_keys, total_press, total_chatter = self.debouncer.snapshot_stats()
        style = imgui.get_style()
        bar_h = imgui.get_text_line_height() + style.window_padding.y * 2.0 + 4.0
        imgui.begin_child(
            "##TesterLegend",
            imgui.ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            kb_col = derive_keyboard_colors(theme)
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
                    u32(col),
                    3.0,
                )
                dl.add_rect(
                    imgui.ImVec2(p.x, p.y + y_off),
                    imgui.ImVec2(p.x + box_sz, p.y + y_off + box_sz),
                    u32(kb_col.key_border),
                    3.0,
                    1.0,
                )
                imgui.dummy(imgui.ImVec2(box_sz, line_h))
                imgui.same_line(0.0, 5.0)
                imgui.text(label)

            imgui.same_line(0.0, 16.0)
            imgui.text_colored(theme.text_muted, "|")
            imgui.same_line(0.0, 12.0)
            imgui.text(f"已测：{tested}/{total_keys}")
            imgui.same_line(0.0, 12.0)
            imgui.text(f"总触发：{total_press}")
            imgui.same_line(0.0, 12.0)
            imgui.text_colored(theme.red if total_chatter > 0 else theme.text, f"双击：{total_chatter}")

            status = self.debouncer.last_status
            sw = imgui.calc_text_size(status).x
            tx = imgui.get_window_width() - style.window_padding.x - sw
            imgui.same_line()
            if tx > imgui.get_cursor_pos_x() + 12.0:
                imgui.set_cursor_pos_x(tx)
            imgui.text_colored(theme.text_muted, status)
        finally:
            imgui.end_child()
