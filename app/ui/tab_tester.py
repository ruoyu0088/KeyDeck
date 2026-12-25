"""Tab 2: Main-keyboard 87-key TKL tester, chatter debouncer, Δt monitor, and typing pad."""

from __future__ import annotations

from typing import Callable

from imgui_bundle import imgui
from imgui_kit import FontManager, SteppedSlider, ThemePalette, u32, with_alpha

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
        self.typing_text: str = ""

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
        self._render_bottom_analytics_and_pad(theme, fonts)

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

    def _render_bottom_analytics_and_pad(self, theme: ThemePalette, fonts: FontManager) -> None:
        avail = imgui.get_content_region_avail()
        h = max(130.0, avail.y)
        gap = imgui.get_style().item_spacing.x
        w_chart = max(240.0, (avail.x - gap * 2.0) * 0.37)
        w_rank = max(220.0, (avail.x - gap * 2.0) * 0.31)
        w_pad = max(220.0, avail.x - w_chart - w_rank - gap * 2.0)

        # Panel 1: Real-time Δt bar chart with threshold line
        imgui.begin_child(
            "##DeltaTChartPanel",
            imgui.ImVec2(w_chart, h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            self._render_delta_t_chart(theme, fonts)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Panel 2: Top risk / chattering switches ranking
        imgui.begin_child(
            "##RiskRankingPanel",
            imgui.ImVec2(w_rank, h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            self._render_risk_table(theme)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Panel 3: Typing playground
        imgui.begin_child(
            "##TypingPadPanel",
            imgui.ImVec2(w_pad, h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            self._render_typing_pad(theme, fonts)
        finally:
            imgui.end_child()

    def _render_delta_t_chart(self, theme: ThemePalette, fonts: FontManager) -> None:
        intervals = self.debouncer.snapshot_intervals()
        thr = float(self.debouncer.threshold_ms)

        imgui.text("实时按键间隔 Δt (ms)")
        imgui.same_line()
        hint = f"红线={int(thr)}ms · 近{len(intervals)}次"
        hw = imgui.calc_text_size(hint).x
        tx = imgui.get_window_width() - imgui.get_style().window_padding.x - hw
        if tx > imgui.get_cursor_pos_x() + 6.0:
            imgui.set_cursor_pos_x(tx)
        imgui.text_colored(theme.text_muted, hint)
        imgui.separator()

        avail = imgui.get_content_region_avail()
        cw = max(80.0, avail.x)
        ch = max(60.0, avail.y)
        p0 = imgui.get_cursor_screen_pos()
        p1 = imgui.ImVec2(p0.x + cw, p0.y + ch)
        dl = imgui.get_window_draw_list()

        dl.add_rect_filled(p0, p1, u32(theme.stats_bg), 5.0)
        dl.add_rect(p0, p1, u32(theme.border), 5.0, 1.0)

        max_ms = max(thr * 2.4, 150.0, max((d for _, d, _ in intervals), default=0.0) * 1.1)
        max_ms = min(520.0, max_ms)

        pad_l, pad_r, pad_t, pad_b = 6.0, 6.0, 10.0, 8.0
        plot_x0 = p0.x + pad_l
        plot_x1 = p1.x - pad_r
        plot_y0 = p0.y + pad_t
        plot_y1 = p1.y - pad_b
        plot_w = max(10.0, plot_x1 - plot_x0)
        plot_h = max(10.0, plot_y1 - plot_y0)

        # Threshold reference line
        thr_y = plot_y1 - min(1.0, thr / max_ms) * plot_h
        dl.add_line(
            imgui.ImVec2(plot_x0, thr_y),
            imgui.ImVec2(plot_x1, thr_y),
            u32(with_alpha(theme.red, 0.85)),
            1.4,
        )

        mouse = imgui.get_mouse_pos()
        hov_win = imgui.is_window_hovered()
        hovered_item: tuple[str, float, bool] | None = None

        if not intervals:
            msg = "连续敲击同一按键时将绘制释放→再按下间隔"
            with fonts.use_ui(max(11.0, fonts.ui_size * 0.86)):
                msz = imgui.calc_text_size(msg)
                dl.add_text(
                    imgui.ImVec2(p0.x + (cw - msz.x) * 0.5, p0.y + (ch - msz.y) * 0.5),
                    u32(theme.text_muted),
                    msg,
                )
        else:
            slots = 60
            bar_step = plot_w / slots
            bar_w = max(2.0, bar_step - 1.5)
            start_slot = slots - len(intervals)
            for idx, (lbl, dt_ms, is_chatter) in enumerate(intervals):
                bx0 = plot_x0 + (start_slot + idx) * bar_step
                bx1 = bx0 + bar_w
                frac = max(0.03, min(1.0, dt_ms / max_ms))
                by0 = plot_y1 - frac * plot_h
                if is_chatter:
                    col = theme.red
                elif dt_ms < thr * 1.5:
                    col = theme.amber
                else:
                    col = theme.green
                dl.add_rect_filled(imgui.ImVec2(bx0, by0), imgui.ImVec2(bx1, plot_y1), u32(col), 1.5)
                if hov_win and (bx0 <= mouse.x <= bx0 + bar_step) and (plot_y0 <= mouse.y <= plot_y1):
                    hovered_item = (lbl, dt_ms, is_chatter)

        imgui.dummy(imgui.ImVec2(cw, ch))
        if hovered_item is not None:
            lbl, dt_ms, is_ch = hovered_item
            imgui.begin_tooltip()
            imgui.text(f"按键 [{lbl}] · Δt = {dt_ms:.1f} ms")
            imgui.text_colored(theme.red if is_ch else theme.green, "判定：双击" if is_ch else "判定：正常")
            imgui.end_tooltip()

    def _render_risk_table(self, theme: ThemePalette) -> None:
        rows = self.debouncer.snapshot_top_risk_keys(limit=24)
        thr = float(self.debouncer.threshold_ms)

        imgui.text("易双击 / 高频轴体排行")
        imgui.separator()

        if not rows:
            imgui.text_colored(theme.text_muted, "敲击键盘后自动统计最短 Δt 与双击排行。")
            return

        flags = (
            imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.sizing_stretch_prop
        )
        if imgui.begin_table("##risk_tbl", 4, flags, imgui.ImVec2(0.0, 0.0)):
            imgui.table_setup_scroll_freeze(0, 1)
            imgui.table_setup_column("按键", imgui.TableColumnFlags_.width_stretch, 0.28)
            imgui.table_setup_column("双击", imgui.TableColumnFlags_.width_stretch, 0.22)
            imgui.table_setup_column("最短Δt", imgui.TableColumnFlags_.width_stretch, 0.28)
            imgui.table_setup_column("总计", imgui.TableColumnFlags_.width_stretch, 0.22)
            imgui.table_headers_row()

            for lbl, cnt, total, min_dt in rows:
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text(lbl)

                imgui.table_set_column_index(1)
                if cnt > 0:
                    imgui.text_colored(theme.red, str(cnt))
                else:
                    imgui.text_colored(theme.text_muted, "0")

                imgui.table_set_column_index(2)
                if min_dt is not None:
                    c = theme.red if min_dt < thr else (theme.amber if min_dt < thr * 1.5 else theme.text)
                    imgui.text_colored(c, f"{min_dt:.1f}ms")
                else:
                    imgui.text_colored(theme.text_muted, "—")

                imgui.table_set_column_index(3)
                imgui.text_colored(theme.text_muted, str(total))
            imgui.end_table()

    def _render_typing_pad(self, theme: ThemePalette, fonts: FontManager) -> None:
        imgui.text("打字试手区")
        imgui.same_line()
        clr = "清空"
        cw = imgui.calc_text_size(clr).x + imgui.get_style().frame_padding.x * 2.0
        tx = imgui.get_window_width() - imgui.get_style().window_padding.x - cw
        if tx > imgui.get_cursor_pos_x() + 6.0:
            imgui.set_cursor_pos_x(tx)
        if imgui.small_button(clr):
            self.typing_text = ""
        imgui.separator()

        with fonts.use_mono():
            imgui.push_style_color(imgui.Col_.frame_bg, theme.stats_bg)
            ch, nv = imgui.input_text_multiline(
                "##typing_pad",
                self.typing_text,
                imgui.ImVec2(-1.0, -1.0),
            )
            if ch:
                self.typing_text = nv
            imgui.pop_style_color()
