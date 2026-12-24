"""Tab 5: Floating IME language indicator configuration & live preview."""

from __future__ import annotations

from typing import Callable

from imgui_bundle import imgui
from imgui_kit import (
    Card,
    ColorPickerButton,
    FormGrid,
    ThemePalette,
    hex_to_vec4,
    int_stepper,
    u32,
)

from ..core.enhancements_config import EnhancementsConfig, ImeConfig


class ImeIndicatorTab:
    def __init__(
        self,
        *,
        get_config: Callable[[], EnhancementsConfig],
        is_manual_hidden: Callable[[], bool],
        on_toggle_manual_hidden: Callable[[], None],
        on_changed: Callable[[str], None],
    ) -> None:
        self.get_config = get_config
        self.is_manual_hidden = is_manual_hidden
        self.on_toggle_manual_hidden = on_toggle_manual_hidden
        self.on_changed = on_changed

        ime = get_config().ime
        self.cp_cn_bg = ColorPickerButton("##cn_bg", color=ime.color_cn_bg, label="中文背景", on_change=lambda _: self._sync_colors())
        self.cp_cn_fg = ColorPickerButton("##cn_fg", color=ime.color_cn_text, label="中文文字", on_change=lambda _: self._sync_colors())
        self.cp_en_bg = ColorPickerButton("##en_bg", color=ime.color_en_bg, label="英文背景", on_change=lambda _: self._sync_colors())
        self.cp_en_fg = ColorPickerButton("##en_fg", color=ime.color_en_text, label="英文文字", on_change=lambda _: self._sync_colors())
        self.cp_jp_bg = ColorPickerButton("##jp_bg", color=ime.color_jp_bg, label="日文背景", on_change=lambda _: self._sync_colors())
        self.cp_jp_fg = ColorPickerButton("##jp_fg", color=ime.color_jp_text, label="日文文字", on_change=lambda _: self._sync_colors())

    def _sync_colors(self) -> None:
        ime = self.get_config().ime
        ime.color_cn_bg = self.cp_cn_bg.hex
        ime.color_cn_text = self.cp_cn_fg.hex
        ime.color_en_bg = self.cp_en_bg.hex
        ime.color_en_text = self.cp_en_fg.hex
        ime.color_jp_bg = self.cp_jp_bg.hex
        ime.color_jp_text = self.cp_jp_fg.hex
        self.on_changed("已更新输入法指示器配色")

    def _reset_defaults(self) -> None:
        cfg = self.get_config()
        cfg.ime = ImeConfig()
        ime = cfg.ime
        self.cp_cn_bg = ColorPickerButton("##cn_bg", color=ime.color_cn_bg, label="中文背景", on_change=lambda _: self._sync_colors())
        self.cp_cn_fg = ColorPickerButton("##cn_fg", color=ime.color_cn_text, label="中文文字", on_change=lambda _: self._sync_colors())
        self.cp_en_bg = ColorPickerButton("##en_bg", color=ime.color_en_bg, label="英文背景", on_change=lambda _: self._sync_colors())
        self.cp_en_fg = ColorPickerButton("##en_fg", color=ime.color_en_text, label="英文文字", on_change=lambda _: self._sync_colors())
        self.cp_jp_bg = ColorPickerButton("##jp_bg", color=ime.color_jp_bg, label="日文背景", on_change=lambda _: self._sync_colors())
        self.cp_jp_fg = ColorPickerButton("##jp_fg", color=ime.color_jp_text, label="日文文字", on_change=lambda _: self._sync_colors())
        self.on_changed("已恢复输入法指示器默认样式")

    def render(self, theme: ThemePalette, fonts) -> None:
        ime = self.get_config().ime

        with Card("##ime_top_card", "输入法光标旁悬浮指示器 (InputTipLite)"):
            ch_en, nv_en = imgui.checkbox("启用悬浮指示器", ime.enabled)
            if ch_en:
                ime.enabled = nv_en
                self.on_changed(f"输入法指示器已{'开启' if nv_en else '关闭'}")

            imgui.same_line(0.0, 16.0)
            hidden = self.is_manual_hidden()
            if imgui.button("恢复显示 (F13)" if hidden else "临时隐藏 (F13)"):
                self.on_toggle_manual_hidden()

            imgui.same_line(0.0, 16.0)
            if imgui.button("恢复默认样式"):
                self._reset_defaults()

            imgui.spacing()
            # Live visual preview of Z / E / J badges
            imgui.align_text_to_frame_padding()
            imgui.text("实时样式预览:")
            dl = imgui.get_window_draw_list()
            alpha = max(0.15, min(1.0, ime.transparency / 255.0))
            badge_h = max(22.0, float(ime.font_size) * 2.4)
            badge_w = max(26.0, badge_h * 1.18)
            for lbl, bg_hex, fg_hex, caption in (
                ("Z", ime.color_cn_bg, ime.color_cn_text, "中文"),
                ("E", ime.color_en_bg, ime.color_en_text, "英文"),
                ("J", ime.color_jp_bg, ime.color_jp_text, "日文"),
            ):
                imgui.same_line(0.0, 14.0)
                p = imgui.get_cursor_screen_pos()
                bg_v = hex_to_vec4(bg_hex)
                bg_v.w = alpha
                fg_v = hex_to_vec4(fg_hex)
                p1 = imgui.ImVec2(p.x + badge_w, p.y + badge_h)
                dl.add_rect_filled(p, p1, u32(bg_v), 3.0)
                dl.add_rect(p, p1, u32(theme.border), 3.0, 1.0)
                with fonts.use_ui(max(11.0, float(ime.font_size) * 1.35)):
                    ts = imgui.calc_text_size(lbl)
                    dl.add_text(
                        imgui.ImVec2(p.x + (badge_w - ts.x) * 0.5, p.y + (badge_h - ts.y) * 0.5),
                        u32(fg_v),
                        lbl,
                    )
                imgui.dummy(imgui.ImVec2(badge_w, badge_h))
                imgui.same_line(0.0, 6.0)
                imgui.text_colored(theme.text_muted, caption)

        imgui.spacing()

        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        half_w = max(300.0, (avail.x - gap) * 0.5)

        imgui.begin_child("##ImeLeft", imgui.ImVec2(half_w, 0.0), imgui.ChildFlags_.none)
        try:
            with Card("##ime_behavior", "显示行为与位置"):
                ch_s, nv_s = imgui.checkbox("英文键盘状态下也显示 'E'", ime.show_on_english)
                if ch_s:
                    ime.show_on_english = nv_s
                    self.on_changed("已更新英文状态显示设置")

                ch_f, nv_f = imgui.checkbox("全屏应用 / 游戏时自动隐藏", ime.hide_in_fullscreen)
                if ch_f:
                    ime.hide_in_fullscreen = nv_f
                    self.on_changed("已更新全屏自动隐藏设置")

                imgui.spacing()
                with FormGrid("##ime_geom", label_width=125.0) as form:
                    def _row_ox():
                        ch, nv = int_stepper("##ox", ime.offset_x, -200, 200, 2, 10, width=120.0)
                        if ch:
                            ime.offset_x = nv
                            self.on_changed("已更新水平偏移")

                    def _row_oy():
                        ch, nv = int_stepper("##oy", ime.offset_y, -200, 200, 2, 10, width=120.0)
                        if ch:
                            ime.offset_y = nv
                            self.on_changed("已更新垂直偏移")

                    def _row_fs():
                        ch, nv = int_stepper("##fs", ime.font_size, 7, 24, 1, 2, width=120.0)
                        if ch:
                            ime.font_size = nv
                            self.on_changed("已更新指示器字号")

                    def _row_tr():
                        ch, nv = int_stepper("##tr", ime.transparency, 60, 255, 10, 25, width=120.0)
                        if ch:
                            ime.transparency = nv
                            self.on_changed("已更新指示器透明度")

                    def _row_poll():
                        ch, nv = int_stepper("##poll", ime.poll_ms, 50, 500, 10, 50, width=120.0)
                        if ch:
                            ime.poll_ms = nv
                            self.on_changed("已更新刷新间隔")

                    form.row("水平偏移 X (px)", _row_ox)
                    form.row("垂直偏移 Y (px)", _row_oy)
                    form.row("字体大小 (pt)", _row_fs)
                    form.row("不透明度 (60-255)", _row_tr)
                    form.row("刷新间隔 (ms)", _row_poll)
        finally:
            imgui.end_child()

        imgui.same_line()

        imgui.begin_child("##ImeRight", imgui.ImVec2(half_w, 0.0), imgui.ChildFlags_.none)
        try:
            with Card("##ime_colors", "中 / 英 / 日 三态配色"):
                self.cp_cn_bg.render()
                imgui.same_line(0.0, 20.0)
                self.cp_cn_fg.render()
                imgui.spacing()

                self.cp_en_bg.render()
                imgui.same_line(0.0, 20.0)
                self.cp_en_fg.render()
                imgui.spacing()

                self.cp_jp_bg.render()
                imgui.same_line(0.0, 20.0)
                self.cp_jp_fg.render()
        finally:
            imgui.end_child()
