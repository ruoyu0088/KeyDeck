"""Screenshot Studio Settings Tab (screenshot.toml configuration)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import (
    ThemePalette,
    accent_button,
    current_dialogs,
    int_stepper,
    open_in_explorer,
    teal_button,
)

from ..screenshot.config import ScreenshotConfig

_MERGE_MODES: tuple[tuple[str, str], ...] = (
    ("bbox", "外接矩形（合并为一个完整区域）"),
    ("stitch_v", "纵向拼图（多个区域垂直拼接）"),
    ("stitch_h", "横向拼图（多个区域水平拼接）"),
)

_OCR_LANGS: tuple[tuple[str, str], ...] = (
    ("auto", "自动（跟随系统语言）"),
    ("zh-Hans-CN", "简体中文 (zh-Hans-CN)"),
    ("en-US", "英文 (en-US)"),
    ("ja", "日文 (ja)"),
)


class ScreenshotSettingsTab:
    def __init__(
        self,
        *,
        get_config: Callable[[], ScreenshotConfig],
        on_changed: Callable[[str], None],
        on_start_capture: Callable[[], None],
        on_open_toml_file: Callable[[Path | None], None] | None = None,
        get_toml_path: Callable[[], Path] | None = None,
        get_hotkey_text: Callable[[], str] | None = None,
        on_open_enhancer: Callable[[], None] | None = None,
        toast: Callable[[str, str], None],
    ) -> None:
        self.get_config = get_config
        self.on_changed = on_changed
        self.on_start_capture = on_start_capture
        self.on_open_toml_file = on_open_toml_file
        self.get_toml_path = get_toml_path
        self.get_hotkey_text = get_hotkey_text
        self.on_open_enhancer = on_open_enhancer
        self.toast = toast

    def render(self, theme: ThemePalette) -> None:
        cfg = self.get_config()
        changed = False

        # Top action bar
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() + style.window_padding.y * 2.0 + 4.0
        imgui.begin_child(
            "##ShotTopBar",
            ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            ch_en, nv_en = imgui.checkbox("启用截图工作区", cfg.enabled)
            if ch_en:
                cfg.enabled = nv_en
                changed = True

            imgui.same_line(0.0, 14.0)
            hk = self.get_hotkey_text() if self.get_hotkey_text else "未绑定"
            imgui.text_colored(theme.text_muted, f"触发热键: {hk}")
            if self.on_open_enhancer is not None:
                imgui.same_line()
                if imgui.small_button("在「增强」中绑定热键##sh_bind"):
                    self.on_open_enhancer()

            imgui.same_line(0.0, 16.0)
            with teal_button(theme):
                if imgui.button("立即截屏##sh_now"):
                    self.on_start_capture()

            if self.on_open_toml_file is not None and self.get_toml_path is not None:
                imgui.same_line()
                if imgui.button("编辑 screenshot.toml##sh_toml"):
                    self.on_open_toml_file(self.get_toml_path())
        finally:
            imgui.end_child()

        imgui.spacing()

        imgui.begin_child("##ShotBody", ImVec2(0.0, 0.0), imgui.ChildFlags_.borders)
        try:
            imgui.text_colored(theme.accent, "保存与输出")
            imgui.separator()

            imgui.align_text_to_frame_padding()
            imgui.text("默认保存目录:")
            imgui.same_line(148.0)
            bw = 150.0
            imgui.set_next_item_width(max(200.0, imgui.get_content_region_avail().x - bw - 16.0))
            ch_d, nv_d = imgui.input_text("##sh_dir", cfg.save_dir)
            if ch_d:
                cfg.save_dir = nv_d
                changed = True
            imgui.same_line()
            if imgui.button("浏览...##sh_br_dir", ImVec2(66.0, 0.0)):
                dlgs = current_dialogs()
                if dlgs is not None:
                    init_p = os.path.expandvars(cfg.save_dir)
                    dlgs.select_folder("选择截图保存目录", initial_path=init_p, callback=self._on_dir_picked)
            imgui.same_line()
            if imgui.button("打开目录##sh_open_dir", ImVec2(76.0, 0.0)):
                p = Path(os.path.expandvars(cfg.save_dir)).expanduser()
                p.mkdir(parents=True, exist_ok=True)
                open_in_explorer(str(p))

            imgui.align_text_to_frame_padding()
            imgui.text("文件名模板:")
            imgui.same_line(148.0)
            imgui.set_next_item_width(340.0)
            ch_fn, nv_fn = imgui.input_text("##sh_fn", cfg.filename_template)
            if ch_fn:
                cfg.filename_template = nv_fn
                changed = True
            imgui.same_line()
            imgui.text_disabled("支持 {date} / {time} / {datetime}")

            imgui.align_text_to_frame_padding()
            imgui.text("图片格式:")
            imgui.same_line(148.0)
            fmts = ["png", "jpg"]
            f_idx = fmts.index(cfg.image_format) if cfg.image_format in fmts else 0
            imgui.set_next_item_width(110.0)
            ch_f, nf = imgui.combo("##sh_fmt", f_idx, ["PNG (无损)", "JPG"])
            if ch_f:
                cfg.image_format = fmts[nf]
                changed = True
            if cfg.image_format == "jpg":
                imgui.same_line(0.0, 14.0)
                imgui.text("JPG 质量:")
                imgui.same_line()
                ch_q, nq = int_stepper("##sh_jq", cfg.jpg_quality, step=2, min_val=50, max_val=100, width=100.0)
                if ch_q:
                    cfg.jpg_quality = nq
                    changed = True

            ch_cp, nv_cp = imgui.checkbox("保存后自动复制完整图片文件路径到剪贴板", cfg.copy_path_after_save)
            if ch_cp:
                cfg.copy_path_after_save = nv_cp
                changed = True

            imgui.spacing()
            imgui.text_colored(theme.accent, "选区识别与放大镜")
            imgui.separator()

            ch_u, nv_u = imgui.checkbox("抓屏时自动采集窗口内部 UIA 区域树", cfg.enable_uia_tree)
            if ch_u:
                cfg.enable_uia_tree = nv_u
                changed = True

            if cfg.enable_uia_tree:
                imgui.align_text_to_frame_padding()
                imgui.text("UIA 最大遍历深度:")
                imgui.same_line(148.0)
                ch_dp, nv_dp = int_stepper("##sh_depth", cfg.uia_max_depth, step=1, min_val=1, max_val=8, width=110.0)
                if ch_dp:
                    cfg.uia_max_depth = nv_dp
                    changed = True
                imgui.same_line(0.0, 20.0)
                imgui.text("超时预算 (ms):")
                imgui.same_line()
                ch_to, nv_to = int_stepper("##sh_to", cfg.uia_timeout_ms, step=20, min_val=50, max_val=1500, width=120.0)
                if ch_to:
                    cfg.uia_timeout_ms = nv_to
                    changed = True

            imgui.align_text_to_frame_padding()
            imgui.text("智能选区描边外扩:")
            imgui.same_line(148.0)
            ch_ex, nv_ex = int_stepper("##sh_ex", cfg.smart_expand_px, step=1, min_val=0, max_val=16, width=110.0)
            if ch_ex:
                cfg.smart_expand_px = nv_ex
                changed = True
            imgui.same_line()
            imgui.text_disabled("px（自动包含区域边框与圆角）")

            ch_mag, nv_mag = imgui.checkbox("手工框选时自动在鼠标旁显示像素放大镜与取色器", cfg.show_magnifier)
            if ch_mag:
                cfg.show_magnifier = nv_mag
                changed = True
            if cfg.show_magnifier:
                imgui.align_text_to_frame_padding()
                imgui.text("放大镜倍率:")
                imgui.same_line(148.0)
                ch_zm, nv_zm = int_stepper("##sh_zm", cfg.magnifier_zoom, step=1, min_val=2, max_val=8, width=110.0)
                if ch_zm:
                    cfg.magnifier_zoom = nv_zm
                    changed = True

            imgui.align_text_to_frame_padding()
            imgui.text("多选默认合成方式:")
            imgui.same_line(148.0)
            m_keys = [k for k, _ in _MERGE_MODES]
            m_lbls = [lbl for _, lbl in _MERGE_MODES]
            m_idx = m_keys.index(cfg.multi_select_mode) if cfg.multi_select_mode in m_keys else 0
            imgui.set_next_item_width(280.0)
            ch_mm, nv_mm = imgui.combo("##sh_mm", m_idx, m_lbls)
            if ch_mm:
                cfg.multi_select_mode = m_keys[nv_mm]
                changed = True

            imgui.align_text_to_frame_padding()
            imgui.text("离线 OCR 语言:")
            imgui.same_line(148.0)
            o_keys = [k for k, _ in _OCR_LANGS]
            o_lbls = [lbl for _, lbl in _OCR_LANGS]
            o_idx = o_keys.index(cfg.ocr_language) if cfg.ocr_language in o_keys else 0
            imgui.set_next_item_width(240.0)
            ch_ol, nv_ol = imgui.combo("##sh_ocr_l", o_idx, o_lbls)
            if ch_ol:
                cfg.ocr_language = o_keys[nv_ol]
                changed = True
        finally:
            imgui.end_child()

        if changed:
            self.on_changed("")

    def _on_dir_picked(self, paths: str | list[str]) -> None:
        if not paths:
            return
        p = paths[0] if isinstance(paths, (list, tuple)) else str(paths)
        if p:
            self.get_config().save_dir = p
            self.on_changed("已更新截图保存目录")
