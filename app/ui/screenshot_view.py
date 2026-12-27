"""Screenshot Studio overlay view (single-screen capture -> UIA tree / OpenCV smart select / manual + magnifier -> export/OCR)."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from typing import Callable

from PIL import Image

from imgui_bundle import ImVec2, ImVec4, imgui
from imgui_kit import (
    FontManager,
    GLTexture,
    ImageAnnotationCanvas,
    ThemePalette,
    accent_button,
    copy_text,
    danger_button,
    draw_gear_icon,
    draw_pixel_magnifier,
    icon_tool_button,
    int_stepper,
    teal_button,
    toolbar_separator,
    trim_label,
    u32,
    with_alpha,
)

from ..clipboard.win32_clip import write_clipboard_image_file
from ..core.app_log import log_event
from ..screenshot.capture import (
    CaptureSession,
    Rect,
    RegionNode,
    compose_selected_regions,
    find_smart_region_at,
    is_opencv_available,
    save_screenshot_image,
)
from ..screenshot.config import ScreenshotConfig
from ..screenshot.ocr import ocr_pil_image_detailed

_MERGE_MODES: tuple[tuple[str, str, str, str], ...] = (
    ("bbox", "merge_bbox", "外接矩形", "外接矩形 (P 循环切换)\n取所有选区的最小外接矩形"),
    ("stitch_v", "merge_v", "纵向拼图", "纵向拼图 (P 循环切换)\n将多个选区垂直拼接"),
    ("stitch_h", "merge_h", "横向拼图", "横向拼图 (P 循环切换)\n将多个选区水平拼接"),
    ("pack", "merge_pack", "紧凑排布", "智能紧凑排布 (P 循环切换)\n二维均衡装箱，不过宽也不过高"),
)


class ScreenshotStudioView:
    """Post-capture Screenshot Studio: left UI region tree + right interactive canvas + pipeline bar."""

    def __init__(
        self,
        *,
        get_config: Callable[[], ScreenshotConfig],
        on_config_changed: Callable[[], None],
        on_open_full_ui: Callable[[], None],
        on_dismiss: Callable[[], None],
        toast: Callable[[str, str], None],
    ) -> None:
        self.get_config = get_config
        self.on_config_changed = on_config_changed
        self.on_open_full_ui = on_open_full_ui
        self.on_dismiss = on_dismiss
        self.toast = toast

        self.session: CaptureSession | None = None
        self._tex: GLTexture | None = None
        self._tex_dirty: bool = False

        # Selection state: node IDs in UI tree + custom (smart/manual) regions
        self._selected_ids: list[str] = []
        self._custom_nodes: list[RegionNode] = []
        self._custom_seq: int = 0
        self._tree_filter: str = ""
        self._hover_tree_rect: Rect | None = None
        self._expand_ids: set[str] = set()
        self._reveal_node_id: str | None = None

        # Canvas interaction state
        self._pick_mode: str = "uia"  # "uia" (1) | "cv" (2) | "manual" (3)
        self._multi_mode: bool = False
        self._hover_level: int = 0
        self._last_hover_xy: tuple[int, int] = (-1, -1)
        self._dragging_new: bool = False
        self._drag_start_px: tuple[int, int] = (0, 0)
        self._drag_cur_px: tuple[int, int] = (0, 0)
        self._down_hover_node: RegionNode | None = None
        self._down_hover_smart_rect: Rect | None = None
        self._ocr_busy: bool = False
        self._ocr_result_open: bool = False
        self._ocr_text: str = ""
        self._ocr_model: str = ""
        self._ocr_err: str = ""
        self._ocr_img: Image.Image | None = None
        self._ocr_tex: GLTexture | None = None
        self._ocr_tex_dirty: bool = False

        # Live multi-select composition preview cache
        self._preview_key: tuple | None = None
        self._preview_img: Image.Image | None = None
        self._preview_tex: GLTexture | None = None
        self._preview_tex_dirty: bool = False

        # Stage & Vector Annotation Editor ("select" | "edit") powered by imgui-kit
        self._stage: str = "select"
        self.annotator = ImageAnnotationCanvas("##kd_shot_annotator", show_toolbar=False)

    def load_session(self, session: CaptureSession) -> None:
        self.session = session
        self._tex_dirty = True
        self._stage = "select"
        self.annotator.history.clear(record_undo=False)
        self.annotator.selected_idx = None
        self._selected_ids = []
        self._custom_nodes = []
        self._custom_seq = 0
        self._tree_filter = ""
        self._hover_tree_rect = None
        self._expand_ids = set()
        self._reveal_node_id = None
        self._hover_level = 0
        self._dragging_new = False
        self._ocr_busy = False
        self._ocr_result_open = False
        self._ocr_text = ""
        self._ocr_model = ""
        self._ocr_err = ""
        self._ocr_img = None
        self._ocr_tex_dirty = False
        self._preview_key = None
        self._preview_img = None
        self._preview_tex_dirty = False
        if self._pick_mode == "cv" and not is_opencv_available():
            self._pick_mode = "uia"
        log_event(
            "SHOT_UI",
            "SESSION_LOADED",
            size=f"{session.width}x{session.height}",
            nodes=len(session.iter_all_nodes()),
            cv=len(session.cv_regions),
        )

    def destroy(self) -> None:
        self.annotator.destroy()
        for attr in ("_tex", "_ocr_tex", "_preview_tex"):
            tex = getattr(self, attr, None)
            if tex is not None:
                try:
                    tex.destroy()
                except Exception:
                    pass
                setattr(self, attr, None)

    def _ensure_texture(self) -> int:
        if self.session is None:
            return 0
        if self._tex is None:
            self._tex = GLTexture(nearest=False)
            self._tex_dirty = True
        if self._tex_dirty:
            self._tex.update_from_pil(self.session.image)
            self._tex_dirty = False
        return self._tex.tex_id

    def _all_node_map(self) -> dict[str, RegionNode]:
        out: dict[str, RegionNode] = {}
        if self.session is not None:
            for n in self.session.iter_all_nodes():
                out[n.id] = n
        for n in self._custom_nodes:
            out[n.id] = n
        return out

    def _selected_rects(self) -> list[Rect]:
        nmap = self._all_node_map()
        rects: list[Rect] = []
        for nid in self._selected_ids:
            n = nmap.get(nid)
            if n is not None:
                rects.append(n.rect)
        return rects

    def _ancestor_ids(self, target_id: str) -> set[str]:
        if self.session is None:
            return set()
        path: list[str] = []

        def _find(n: RegionNode) -> bool:
            if n.id == target_id:
                return True
            for c in n.children:
                if _find(c):
                    path.append(n.id)
                    return True
            return False

        _find(self.session.root_node)
        return set(path)

    def _reveal_in_tree(self, nid: str) -> None:
        self._expand_ids = self._ancestor_ids(nid)
        self._reveal_node_id = nid

    def _toggle_select(self, nid: str, *, multi: bool, reveal: bool = False) -> None:
        if multi:
            if nid in self._selected_ids:
                self._selected_ids.remove(nid)
            else:
                self._selected_ids.append(nid)
        else:
            self._selected_ids = [nid]
        if reveal:
            self._reveal_in_tree(nid)
        log_event("SHOT_UI", "SELECT", nid=nid, multi=multi, total_sel=len(self._selected_ids))

    def _add_custom_region(self, rect: Rect, *, kind: str, multi: bool) -> None:
        self._custom_seq += 1
        w = max(1, rect[2] - rect[0])
        h = max(1, rect[3] - rect[1])
        prefix = "智能区域" if kind == "smart" else "手工选区"
        node = RegionNode(
            id=f"{kind}_{self._custom_seq}",
            name=f"{prefix} #{self._custom_seq} ({w}×{h})",
            kind=kind,
            rect=rect,
            control_type=prefix,
        )
        self._custom_nodes.append(node)
        log_event("SHOT_UI", "ADD_REGION", id=node.id, kind=kind, rect=rect, size=f"{w}x{h}")
        self._toggle_select(node.id, multi=multi, reveal=True)

    def _find_uia_candidates_at(self, px: int, py: int) -> list[RegionNode]:
        """Return UIA/window nodes containing (px, py), sorted smallest area first (excluding full screen)."""
        if self.session is None:
            return []
        hits: list[RegionNode] = []
        for n in self.session.iter_all_nodes():
            if n.kind == "screen":
                continue
            r = n.rect
            if r[0] <= px <= r[2] and r[1] <= py <= r[3]:
                hits.append(n)
        hits.sort(key=lambda n: (n.rect[2] - n.rect[0]) * (n.rect[3] - n.rect[1]))
        return hits

    def _composed_image(self):
        assert self.session is not None
        cfg = self.get_config()
        rects = self._selected_rects()
        return compose_selected_regions(
            self.session.image,
            rects,
            mode=cfg.multi_select_mode,
            gap_px=cfg.stitch_gap_px,
            bbox_mask_opacity=cfg.bbox_mask_opacity,
        )

    def _enter_edit_stage(self) -> None:
        if self.session is None:
            return
        base = self._composed_image()
        self.annotator.set_image(base)
        self._stage = "edit"
        log_event("SHOT_UI", "ENTER_EDIT", size=f"{base.width}x{base.height}")

    def _leave_edit_stage(self) -> None:
        self._stage = "select"
        self.annotator.selected_idx = None
        log_event("SHOT_UI", "LEAVE_EDIT")

    def _current_export_image(self) -> Image.Image:
        """Composite vector annotations onto the base image ONLY at export time."""
        if self._stage == "edit":
            exported = self.annotator.export_image()
            if exported is not None:
                return exported
        return self._composed_image()

    def _action_copy_image(self) -> None:
        if self.session is None:
            return
        img = self._current_export_image()
        w, h = img.size

        def _worker() -> None:
            tmp = Path(tempfile.gettempdir()) / "keydeck_shot_clip.png"
            try:
                img.save(tmp, format="PNG")
                ok = write_clipboard_image_file(str(tmp))
                log_event("SHOT", "COPY_IMG", ok=ok, size=f"{w}x{h}")
                self.toast(
                    f"已复制截图到剪贴板 ({w}×{h})" if ok else "复制截图失败",
                    "ok" if ok else "err",
                )
            except Exception as exc:
                log_event("SHOT", "COPY_IMG_ERR", level="err", err=str(exc))
                self.toast(f"复制截图失败: {exc}", "err")

        self.on_dismiss()
        threading.Thread(target=_worker, daemon=True, name="shot-copy").start()

    def _action_save_image(self) -> None:
        if self.session is None:
            return
        cfg = self.get_config()
        img = self._current_export_image()

        def _worker() -> None:
            try:
                dst = save_screenshot_image(img, cfg)
                if cfg.copy_path_after_save:
                    copy_text(str(dst))
                log_event("SHOT", "SAVE_IMG", path=str(dst), copied_path=cfg.copy_path_after_save)
                msg = (
                    f"已保存并复制路径: {dst.name}"
                    if cfg.copy_path_after_save
                    else f"已保存截图: {dst.name}"
                )
                self.toast(msg, "ok")
            except Exception as exc:
                log_event("SHOT", "SAVE_IMG_ERR", level="err", err=str(exc))
                self.toast(f"保存截图失败: {exc}", "err")

        self.on_dismiss()
        threading.Thread(target=_worker, daemon=True, name="shot-save").start()

    def _ensure_preview_texture(self, sel_rects: list[Rect], cfg: ScreenshotConfig) -> tuple[int, int, int]:
        """Return ``(tex_id, width, height)`` for live multi-select composition preview."""
        if self.session is None or len(sel_rects) < 2:
            return 0, 0, 0
        key = (tuple(sel_rects), cfg.multi_select_mode, int(cfg.stitch_gap_px), int(cfg.bbox_mask_opacity))
        if key != self._preview_key or self._preview_img is None:
            self._preview_img = compose_selected_regions(
                self.session.image,
                sel_rects,
                mode=cfg.multi_select_mode,
                gap_px=cfg.stitch_gap_px,
                bbox_mask_opacity=cfg.bbox_mask_opacity,
            )
            self._preview_key = key
            self._preview_tex_dirty = True
        if self._preview_tex is None:
            self._preview_tex = GLTexture(nearest=False)
            self._preview_tex_dirty = True
        if self._preview_tex_dirty and self._preview_img is not None:
            self._preview_tex.update_from_pil(self._preview_img)
            self._preview_tex_dirty = False
        return self._preview_tex.tex_id, self._preview_img.width, self._preview_img.height

    def _ensure_ocr_texture(self) -> int:
        if self._ocr_img is None:
            return 0
        if self._ocr_tex is None:
            self._ocr_tex = GLTexture(nearest=False)
            self._ocr_tex_dirty = True
        if self._ocr_tex_dirty:
            self._ocr_tex.update_from_pil(self._ocr_img)
            self._ocr_tex_dirty = False
        return self._ocr_tex.tex_id

    def _action_copy_ocr_and_close(self) -> None:
        txt = self._ocr_text.strip()
        if not txt:
            return
        copy_text(txt)
        preview = txt.replace("\n", " ")[:40]
        tag = f" [{self._ocr_model}]" if self._ocr_model else ""
        log_event("SHOT", "OCR_COPY_CLOSE", model=self._ocr_model, chars=len(txt))
        self.toast(f"OCR{tag} 已复制 ({len(txt)} 字): {preview}", "ok")
        self._ocr_result_open = False
        self.on_dismiss()

    def _action_ocr(self, *, force_rerun: bool = False) -> None:
        if self.session is None or self._ocr_busy:
            return
        # Second press of O while OCR result is displayed -> copy & close immediately
        if not force_rerun and self._ocr_result_open and self._ocr_text.strip():
            self._action_copy_ocr_and_close()
            return

        cfg = self.get_config()
        img = self._ocr_img if (force_rerun and self._ocr_img is not None) else self._current_export_image()
        self._ocr_img = img
        self._ocr_tex_dirty = True
        self._ocr_busy = True
        self._ocr_result_open = True
        self._ocr_text = ""
        self._ocr_model = ""
        self._ocr_err = ""

        def _worker() -> None:
            ok, text_or_err, used_model = ocr_pil_image_detailed(img, cfg=cfg)
            self._ocr_model = used_model
            if ok:
                self._ocr_text = text_or_err
                self._ocr_err = ""
                log_event("SHOT", "OCR_OK", model=used_model, chars=len(text_or_err))
            else:
                self._ocr_text = ""
                self._ocr_err = text_or_err
                log_event("SHOT", "OCR_FAIL", level="warn", model=used_model, detail=text_or_err)
            self._ocr_busy = False

        threading.Thread(target=_worker, daemon=True, name="shot-ocr").start()

    def _render_ocr_result_stage(self, theme: ThemePalette) -> None:
        io = imgui.get_io()
        no_popup = not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)

        # Second press of O copies OCR text & closes; R reruns; Esc returns to selection/editor
        if no_popup and not io.want_text_input:
            if imgui.is_key_pressed(imgui.Key.escape, False):
                self._ocr_result_open = False
                return
            elif not self._ocr_busy and not io.key_ctrl and not io.key_alt and imgui.is_key_pressed(imgui.Key.r, False):
                self._action_ocr(force_rerun=True)
                return
            elif (
                not self._ocr_busy
                and self._ocr_text.strip()
                and (
                    (imgui.is_key_pressed(imgui.Key.o, False) and not io.key_ctrl and not io.key_alt)
                    or imgui.is_key_pressed(imgui.Key.enter, False)
                    or imgui.is_key_pressed(imgui.Key.keypad_enter, False)
                )
            ):
                self._action_copy_ocr_and_close()
                return

        # ---- Top Vector-Icon Header ----
        if icon_tool_button("##ocr_back", "back", theme, tooltip="返回选区 (Esc)"):
            self._ocr_result_open = False
            return
        imgui.same_line(0.0, 4.0)
        if icon_tool_button(
            "##ocr_rerun_top",
            "rerun",
            theme,
            disabled=self._ocr_busy,
            badge="R",
            tooltip="重新识别 (R)",
        ):
            self._action_ocr(force_rerun=True)
            return
        imgui.same_line(0.0, 4.0)
        if icon_tool_button(
            "##ocr_copy_top",
            "copy",
            theme,
            active=not self._ocr_busy and bool(self._ocr_text.strip()),
            disabled=self._ocr_busy or not self._ocr_text.strip(),
            badge="O",
            tooltip="复制文字并关闭 (O / Enter)",
        ):
            self._action_copy_ocr_and_close()
            return

        toolbar_separator(theme)
        imgui.align_text_to_frame_padding()
        imgui.text_colored(theme.accent, "OCR 识别结果")
        imgui.same_line(0.0, 10.0)
        if self._ocr_busy:
            imgui.text_colored(theme.amber, "正在识别中，请稍候...")
        elif self._ocr_err:
            imgui.text_colored(theme.amber, f"识别失败: {self._ocr_err}")
        else:
            tag = f"模型: {self._ocr_model} · " if self._ocr_model else ""
            imgui.text_colored(theme.teal, f"{tag}共 {len(self._ocr_text)} 字 · 再按一次 O 复制并关闭")

        imgui.separator()

        # ---- Body: Left cropped image preview + Right editable OCR text ----
        footer_h = imgui.get_frame_height() + 18.0
        avail = imgui.get_content_region_avail()
        body_h = max(180.0, avail.y - footer_h)
        gap = imgui.get_style().item_spacing.x
        left_w = max(240.0, avail.x * 0.42)
        right_w = max(260.0, avail.x - left_w - gap)

        imgui.begin_child(
            "##shot_ocr_img_pane",
            ImVec2(left_w, body_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            if self._ocr_img is not None:
                tex_id = self._ensure_ocr_texture()
                ca = imgui.get_content_region_avail()
                iw, ih = float(self._ocr_img.width), float(self._ocr_img.height)
                sc = min(2.0, min(max(0.05, ca.x / max(1.0, iw)), max(0.05, ca.y / max(1.0, ih))))
                dw, dh = iw * sc, ih * sc
                ox = max(0.0, (ca.x - dw) * 0.5)
                oy = max(0.0, (ca.y - dh) * 0.5)
                imgui.set_cursor_pos(ImVec2(ox, oy))
                p0 = imgui.get_cursor_screen_pos()
                p1 = ImVec2(p0.x + dw, p0.y + dh)
                dl = imgui.get_window_draw_list()
                if tex_id > 0:
                    dl.add_image(imgui.ImTextureRef(tex_id), p0, p1)
                dl.add_rect(p0, p1, u32(with_alpha(theme.text, 0.25)), 0.0, 1.0)
                imgui.dummy(ImVec2(dw, dh))
        finally:
            imgui.end_child()

        imgui.same_line()

        imgui.begin_child("##shot_ocr_txt_pane", ImVec2(right_w, body_h), imgui.ChildFlags_.borders)
        try:
            if self._ocr_busy:
                imgui.spacing()
                imgui.text_colored(theme.text_muted, "正在调用离线 OCR 模型识别文字，请稍候...")
            elif self._ocr_err:
                imgui.spacing()
                imgui.text_colored(theme.amber, self._ocr_err)
            else:
                ta = imgui.get_content_region_avail()
                _, self._ocr_text = imgui.input_text_multiline(
                    "##shot_ocr_edit",
                    self._ocr_text,
                    ImVec2(max(100.0, ta.x), max(100.0, ta.y)),
                )
        finally:
            imgui.end_child()

        # ---- Bottom Action Bar ----
        imgui.spacing()
        summary = "可直接在右侧微调文字 · 再按一次 O 复制到剪贴板并关闭 · Esc 返回选区"
        lbl_rerun = "重新识别"
        lbl_copy = "复制文字并关闭 (O)"
        lbl_cancel = "取消"
        st = imgui.get_style()
        pad_x2 = st.frame_padding.x * 2.0
        sp_x = st.item_spacing.x
        btn_area_w = (
            imgui.calc_text_size(lbl_rerun).x + pad_x2
            + imgui.calc_text_size(lbl_copy).x + pad_x2
            + imgui.calc_text_size(lbl_cancel).x + pad_x2
            + sp_x * 2.0
        )
        win_w = imgui.get_window_width()
        win_pad = st.window_padding.x
        bx = max(win_pad, win_w - win_pad - btn_area_w)
        max_sum_w = max(80.0, bx - win_pad - 12.0)

        imgui.align_text_to_frame_padding()
        imgui.text_colored(theme.text_muted, trim_label(summary, max_sum_w))

        imgui.same_line()
        imgui.set_cursor_pos_x(bx)

        imgui.begin_disabled(self._ocr_busy)
        do_rerun = imgui.button(f"{lbl_rerun}##ocr_rerun")
        imgui.end_disabled()
        if do_rerun:
            self._action_ocr(force_rerun=True)
            return

        imgui.same_line()
        imgui.begin_disabled(self._ocr_busy or not self._ocr_text.strip())
        with accent_button(theme):
            do_copy = imgui.button(f"{lbl_copy}##ocr_copy_close")
        imgui.end_disabled()
        if do_copy:
            self._action_copy_ocr_and_close()
            return

        imgui.same_line()
        with danger_button(theme):
            if imgui.button(f"{lbl_cancel}##ocr_cancel"):
                self._ocr_result_open = False
                self.on_dismiss()
                return

    def _draw_magnifier(
        self,
        dl: imgui.ImDrawList,
        tex_id: int,
        px: int,
        py: int,
        mouse_pos: ImVec2,
        cur_rect: Rect | None,
        theme: ThemePalette,
    ) -> None:
        assert self.session is not None
        cfg = self.get_config()
        if not cfg.show_magnifier or tex_id <= 0:
            return
        draw_pixel_magnifier(
            dl,
            tex_id,
            self.session.image,
            px,
            py,
            mouse_pos,
            zoom=int(cfg.magnifier_zoom),
            selection_rect=cur_rect,
            hint="[C复制色值]",
            theme=theme,
        )

    def _render_tree_node(self, node: RegionNode, filter_low: str, theme: ThemePalette) -> None:
        # Check if node or any descendant matches filter
        def _matches(n: RegionNode) -> bool:
            if not filter_low:
                return True
            if filter_low in n.name.lower() or filter_low in n.process.lower() or filter_low in n.control_type.lower():
                return True
            return any(_matches(c) for c in n.children)

        if not _matches(node):
            return

        sel = node.id in self._selected_ids
        ch, nv = imgui.checkbox(f"##chk_{node.id}", sel)
        if ch:
            self._toggle_select(node.id, multi=True)
        imgui.same_line(0.0, 4.0)

        if node.id in self._expand_ids:
            imgui.set_next_item_open(True, imgui.Cond_.always)

        flags = (
            imgui.TreeNodeFlags_.span_avail_width
            | imgui.TreeNodeFlags_.open_on_arrow
            | (imgui.TreeNodeFlags_.leaf if not node.children else imgui.TreeNodeFlags_.default_open if node.kind == "screen" else 0)
            | (imgui.TreeNodeFlags_.selected if sel else 0)
        )
        rw = node.rect[2] - node.rect[0]
        rh = node.rect[3] - node.rect[1]
        opened = imgui.tree_node_ex(f"{node.name}##tn_{node.id}", flags)
        if node.id == self._reveal_node_id:
            imgui.set_scroll_here_y(0.5)
            self._reveal_node_id = None
        if imgui.is_item_hovered():
            self._hover_tree_rect = node.rect
            imgui.set_tooltip(f"{node.name}\n类型: {node.control_type or node.kind}\n区域: {rw}×{rh} ({node.rect[0]},{node.rect[1]})")
        if imgui.is_item_clicked() and not imgui.is_item_toggled_open():
            self._toggle_select(node.id, multi=bool(imgui.get_io().key_ctrl))
        if opened:
            for child in node.children:
                self._render_tree_node(child, filter_low, theme)
            imgui.tree_pop()

    def render(self, theme: ThemePalette, fonts: FontManager) -> None:
        if self.session is None:
            imgui.text_colored(theme.text_muted, "暂无截屏数据，请按截图热键重新抓屏。")
            if imgui.button("关闭"):
                self.on_dismiss()
            return

        if self._ocr_result_open:
            self._render_ocr_result_stage(theme)
            return

        if self._stage == "edit" and self.annotator._base_img is not None:
            self._render_edit_stage(theme, fonts)
            return

        cfg = self.get_config()
        tex_id = self._ensure_texture()
        io = imgui.get_io()
        no_popup = not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)

        # Global shortcuts inside Screenshot Studio
        if no_popup and not io.want_text_input:
            if imgui.is_key_pressed(imgui.Key.escape, False):
                if self._selected_ids:
                    self._selected_ids.clear()
                else:
                    self.on_dismiss()
                    return
            elif imgui.is_key_pressed(imgui.Key.f1, False):
                self.on_open_full_ui()
                return
            elif imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False):
                self._action_copy_image()
                return
            elif io.key_ctrl and imgui.is_key_pressed(imgui.Key.s, False):
                self._action_save_image()
                return
            elif imgui.is_key_pressed(imgui.Key.o, False) and not io.key_ctrl:
                self._action_ocr()
                return
            elif imgui.is_key_pressed(imgui.Key.e, False) and not io.key_ctrl and not io.key_alt:
                self._enter_edit_stage()
                return
            elif not io.key_ctrl and not io.key_alt:
                if imgui.is_key_pressed(imgui.Key._1, False):
                    self._pick_mode = "uia"
                    self._hover_level = 0
                    log_event("SHOT_UI", "MODE", mode="uia")
                elif imgui.is_key_pressed(imgui.Key._2, False):
                    if is_opencv_available():
                        self._pick_mode = "cv"
                        self._hover_level = 0
                        log_event("SHOT_UI", "MODE", mode="cv")
                    else:
                        self.toast("未安装 opencv-python，智能选择不可用", "warn")
                elif imgui.is_key_pressed(imgui.Key._3, False):
                    self._pick_mode = "manual"
                    self._hover_level = 0
                    log_event("SHOT_UI", "MODE", mode="manual")
                elif imgui.is_key_pressed(imgui.Key.m, False):
                    self._multi_mode = not self._multi_mode
                    log_event("SHOT_UI", "MULTI_MODE", enabled=self._multi_mode)
                elif imgui.is_key_pressed(imgui.Key.a, False):
                    self._selected_ids = [self.session.root_node.id]
                    log_event("SHOT_UI", "SELECT_ALL")
                elif imgui.is_key_pressed(imgui.Key.x, False):
                    self._selected_ids.clear()
                    log_event("SHOT_UI", "CLEAR_SEL")
                elif imgui.is_key_pressed(imgui.Key.p, False):
                    m_keys = [m[0] for m in _MERGE_MODES]
                    cur_i = m_keys.index(cfg.multi_select_mode) if cfg.multi_select_mode in m_keys else 0
                    cfg.multi_select_mode = m_keys[(cur_i + 1) % len(m_keys)]
                    self.on_config_changed()
                    log_event("SHOT_UI", "MERGE_MODE", mode=cfg.multi_select_mode)

        # ---- Top Vector-Icon Toolbar ----
        has_cv = is_opencv_available()
        for m_key, m_badge, m_lbl, m_tip in (
            ("uia", "1", "UIA", "UIA 区域树选择 (1)\n识别窗口与控件树，滚轮切换父/子层级"),
            (
                "cv",
                "2",
                "智能",
                "OpenCV 智能选择 (2)\n自动吸附面板/卡片区域并外扩描边，滚轮切换内外轮廓"
                if has_cv
                else "未安装 opencv-python，智能选择不可用 (可使用 1 UIA 或 3 框选)",
            ),
            ("manual", "3", "框选", "鼠标自由框选 (3)\n纯手工拖拽框选，自动显示像素放大镜与取色器"),
        ):
            if m_key != "uia":
                imgui.same_line(0.0, 4.0)
            is_dis = m_key == "cv" and not has_cv
            is_act = self._pick_mode == m_key and not is_dis
            if icon_tool_button(
                f"##sh_m_{m_key}",
                m_key,
                theme,
                active=is_act,
                disabled=is_dis,
                badge="" if is_act else m_badge,
                label=f"{m_badge} {m_lbl}" if is_act else "",
                tooltip=m_tip,
            ):
                self._pick_mode = m_key
                self._hover_level = 0
                log_event("SHOT_UI", "MODE", mode=m_key)

        toolbar_separator(theme)

        if icon_tool_button(
            "##sh_multi",
            "multi",
            theme,
            active=self._multi_mode,
            tone="teal",
            badge="M",
            tooltip="多选模式: 开/关 (M)\n开启后左键点击追加/切换多选（关闭时可用 Ctrl+左键 或 右键）",
        ):
            self._multi_mode = not self._multi_mode
            log_event("SHOT_UI", "MULTI_MODE", enabled=self._multi_mode)
        imgui.same_line(0.0, 4.0)
        if icon_tool_button(
            "##sh_full",
            "fullscreen",
            theme,
            badge="A",
            tooltip="选中当前全屏 (A)",
        ):
            self._selected_ids = [self.session.root_node.id]
        imgui.same_line(0.0, 4.0)
        if icon_tool_button(
            "##sh_clr",
            "clear",
            theme,
            disabled=not self._selected_ids,
            badge="X",
            tooltip="清空当前选区 (X)",
        ):
            self._selected_ids.clear()

        toolbar_separator(theme)

        # 4 merge-mode vector icon buttons (replacing dropdown combo)
        for idx_m, (mk, m_icon, _mlbl, m_tip) in enumerate(_MERGE_MODES):
            if idx_m > 0:
                imgui.same_line(0.0, 4.0)
            if icon_tool_button(
                f"##sh_mg_{mk}",
                m_icon,
                theme,
                active=cfg.multi_select_mode == mk,
                tooltip=m_tip,
            ):
                if cfg.multi_select_mode != mk:
                    cfg.multi_select_mode = mk
                    self.on_config_changed()
                    log_event("SHOT_UI", "MERGE_MODE", mode=mk)

        # Unselected-area mask opacity control when in bbox merge mode
        if cfg.multi_select_mode == "bbox":
            imgui.same_line(0.0, 8.0)
            imgui.align_text_to_frame_padding()
            imgui.text_colored(theme.text_muted, "遮罩:")
            imgui.same_line(0.0, 4.0)
            ch_mo, nv_mo = int_stepper("##sh_bmask", cfg.bbox_mask_opacity, step=5, min_val=0, max_val=100, width=108.0)
            if ch_mo:
                cfg.bbox_mask_opacity = nv_mo
                self.on_config_changed()
            if imgui.is_item_hovered():
                imgui.set_tooltip("外接矩形多选时，非选区暗化遮罩的不透明度 (0% 无遮罩 / 55% 半透明聚焦 / 100% 纯色遮挡)")
            imgui.same_line(0.0, 2.0)
            imgui.text_colored(theme.text_muted, "%")

        # Border expand stepper is only relevant in OpenCV smart-select mode
        if self._pick_mode == "cv":
            toolbar_separator(theme)
            imgui.align_text_to_frame_padding()
            imgui.text_colored(theme.text_muted, "外扩:")
            imgui.same_line(0.0, 4.0)
            ch_pad, nv_pad = int_stepper("##sh_pad", cfg.smart_expand_px, step=1, min_val=0, max_val=16, width=108.0)
            if ch_pad:
                cfg.smart_expand_px = nv_pad
                self.on_config_changed()
            if imgui.is_item_hovered():
                imgui.set_tooltip("仅在「2 智能选择」时生效：将识别到的卡片/面板向外扩展若干像素，避免裁掉边框或圆角")

        # Right-aligned Settings gear
        gear_w = 30.0
        rx = imgui.get_window_width() - imgui.get_style().window_padding.x - gear_w
        if rx > imgui.get_cursor_pos_x() + 8.0:
            imgui.same_line()
            imgui.set_cursor_pos_x(rx)
            gpos = imgui.get_cursor_screen_pos()
            fh = imgui.get_frame_height()
            if imgui.button("##sh_gear", ImVec2(gear_w, fh)):
                self.on_open_full_ui()
                return
            draw_gear_icon(
                imgui.get_window_draw_list(),
                gpos.x + gear_w * 0.5,
                gpos.y + fh * 0.5,
                min(gear_w, fh) * 0.55,
                u32(theme.text if imgui.is_item_hovered() else theme.text_muted),
            )
            if imgui.is_item_hovered():
                imgui.set_tooltip("打开截图设置 (F1)")

        imgui.separator()

        # ---- Main Split: Left Tree + Right Canvas ----
        footer_h = imgui.get_frame_height() + 18.0
        avail = imgui.get_content_region_avail()
        body_h = max(160.0, avail.y - footer_h)
        gap = imgui.get_style().item_spacing.x
        left_w = max(230.0, min(300.0, avail.x * 0.24))
        right_w = max(300.0, avail.x - left_w - gap)

        self._hover_tree_rect = None
        sel_rects_pre = self._selected_rects()
        show_merge_preview = len(sel_rects_pre) >= 2
        prev_h = min(230.0, max(150.0, body_h * 0.36)) if show_merge_preview else 0.0
        tree_h = max(120.0, body_h - prev_h - (6.0 if show_merge_preview else 0.0))

        imgui.begin_child("##shot_left_col", ImVec2(left_w, body_h), 0, imgui.WindowFlags_.no_scrollbar)
        try:
            imgui.begin_child("##shot_tree_pane", ImVec2(left_w, tree_h), imgui.ChildFlags_.borders)
            try:
                imgui.set_next_item_width(-1.0)
                _, self._tree_filter = imgui.input_text_with_hint("##sh_flt", "过滤窗口或控件...", self._tree_filter)
                imgui.separator()
                self._render_tree_node(self.session.root_node, self._tree_filter.strip().lower(), theme)

                if self._custom_nodes:
                    imgui.spacing()
                    imgui.separator()
                    imgui.text_colored(theme.teal, f"自定义 / 智能选区 ({len(self._custom_nodes)})")
                    for cnode in list(self._custom_nodes):
                        sel = cnode.id in self._selected_ids
                        ch, _ = imgui.checkbox(f"##cchk_{cnode.id}", sel)
                        if ch:
                            self._toggle_select(cnode.id, multi=True)
                        imgui.same_line(0.0, 4.0)
                        if imgui.selectable(f"{cnode.name}##csel_{cnode.id}", sel, 0, ImVec2(left_w - 76.0, 0.0))[0]:
                            self._toggle_select(cnode.id, multi=bool(io.key_ctrl))
                        if cnode.id == self._reveal_node_id:
                            imgui.set_scroll_here_y(0.5)
                            self._reveal_node_id = None
                        if imgui.is_item_hovered():
                            self._hover_tree_rect = cnode.rect
                        imgui.same_line()
                        if imgui.small_button(f"×##cdel_{cnode.id}"):
                            self._custom_nodes.remove(cnode)
                            if cnode.id in self._selected_ids:
                                self._selected_ids.remove(cnode.id)
            finally:
                self._expand_ids.clear()
                imgui.end_child()

            if show_merge_preview:
                imgui.spacing()
                imgui.begin_child(
                    "##shot_merge_preview",
                    ImVec2(left_w, prev_h),
                    imgui.ChildFlags_.borders,
                    imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
                )
                try:
                    ptex, pw, ph = self._ensure_preview_texture(sel_rects_pre, cfg)
                    mode_lbl = next((m[2] for m in _MERGE_MODES if m[0] == cfg.multi_select_mode), cfg.multi_select_mode)
                    imgui.text_colored(theme.teal, f"合成预览 · {mode_lbl} ({pw}×{ph})")
                    imgui.separator()
                    pa = imgui.get_content_region_avail()
                    if pw > 0 and ph > 0 and pa.x > 10.0 and pa.y > 10.0:
                        sc = min(1.0, min(pa.x / float(pw), pa.y / float(ph)))
                        dw, dh = max(2.0, pw * sc), max(2.0, ph * sc)
                        ox = max(0.0, (pa.x - dw) * 0.5)
                        oy = max(0.0, (pa.y - dh) * 0.5)
                        cur = imgui.get_cursor_pos()
                        imgui.set_cursor_pos(ImVec2(cur.x + ox, cur.y + oy))
                        p0 = imgui.get_cursor_screen_pos()
                        p1 = ImVec2(p0.x + dw, p0.y + dh)
                        pdl = imgui.get_window_draw_list()
                        if ptex > 0:
                            pdl.add_image(imgui.ImTextureRef(ptex), p0, p1)
                        pdl.add_rect(p0, p1, u32(with_alpha(theme.teal, 0.55)), 2.0, 1.2)
                        imgui.dummy(ImVec2(dw, dh))
                finally:
                    imgui.end_child()
        finally:
            imgui.end_child()

        imgui.same_line()

        # ---- Right Interactive Canvas ----
        imgui.begin_child(
            "##shot_canvas_pane",
            ImVec2(right_w, body_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            ca = imgui.get_content_region_avail()
            img_w, img_h = float(self.session.width), float(self.session.height)
            scale = min(max(0.05, ca.x / max(1.0, img_w)), max(0.05, ca.y / max(1.0, img_h)))
            disp_w = img_w * scale
            disp_h = img_h * scale
            ox = (ca.x - disp_w) * 0.5
            oy = (ca.y - disp_h) * 0.5

            imgui.set_cursor_pos(ImVec2(max(0.0, ox), max(0.0, oy)))
            img_p0 = imgui.get_cursor_screen_pos()
            img_p1 = ImVec2(img_p0.x + disp_w, img_p0.y + disp_h)

            dl = imgui.get_window_draw_list()
            if tex_id > 0:
                dl.add_image(imgui.ImTextureRef(tex_id), img_p0, img_p1)

            imgui.invisible_button("##shot_canvas_hit", ImVec2(disp_w, disp_h))
            hovered = imgui.is_item_hovered()

            def _to_screen(r: Rect) -> tuple[ImVec2, ImVec2]:
                return (
                    ImVec2(img_p0.x + r[0] * scale, img_p0.y + r[1] * scale),
                    ImVec2(img_p0.x + r[2] * scale, img_p0.y + r[3] * scale),
                )

            def _to_img(pos: ImVec2) -> tuple[int, int]:
                px = int(round((pos.x - img_p0.x) / scale))
                py = int(round((pos.y - img_p0.y) / scale))
                return (max(0, min(self.session.width - 1, px)), max(0, min(self.session.height - 1, py)))

            # Hover candidate detection & mouse interactions
            hover_rect: Rect | None = self._hover_tree_rect
            hover_node: RegionNode | None = None
            hover_is_smart = False
            mpos = imgui.get_mouse_pos()
            cur_px, cur_py = _to_img(mpos)

            if hovered:
                if abs(cur_px - self._last_hover_xy[0]) > 6 or abs(cur_py - self._last_hover_xy[1]) > 6:
                    self._hover_level = 0
                    self._last_hover_xy = (cur_px, cur_py)
                if io.mouse_wheel != 0.0:
                    self._hover_level = max(0, self._hover_level + (1 if io.mouse_wheel > 0 else -1))

                # Copy pixel HEX on 'C'
                if not io.want_text_input and not io.key_ctrl and imgui.is_key_pressed(imgui.Key.c, False):
                    rc, gc, bc = self.session.image.getpixel((cur_px, cur_py))
                    hx = f"#{rc:02X}{gc:02X}{bc:02X}"
                    copy_text(hx)
                    self.toast(f"已复制颜色 {hx}", "ok")

                if not self._dragging_new:
                    if self._pick_mode == "uia":
                        uia_hits = self._find_uia_candidates_at(cur_px, cur_py)
                        if uia_hits:
                            idx_u = max(0, min(len(uia_hits) - 1, self._hover_level))
                            hover_node = uia_hits[idx_u]
                            hover_rect = hover_node.rect
                    elif self._pick_mode == "cv":
                        cv_hit = find_smart_region_at(
                            cur_px,
                            cur_py,
                            self.session.cv_regions,
                            self.session.width,
                            self.session.height,
                            expand_px=cfg.smart_expand_px,
                            level_offset=self._hover_level,
                        )
                        if cv_hit is not None:
                            hover_rect = cv_hit
                            hover_is_smart = True

                if imgui.is_mouse_clicked(0):
                    self._drag_start_px = (cur_px, cur_py)
                    self._drag_cur_px = (cur_px, cur_py)
                    self._down_hover_node = hover_node
                    self._down_hover_smart_rect = hover_rect if hover_is_smart else None
                    self._dragging_new = True
                elif imgui.is_mouse_clicked(1):
                    # Right-click directly toggles multi-select on hovered UIA or OpenCV region
                    if hover_node is not None:
                        self._toggle_select(hover_node.id, multi=True, reveal=True)
                    elif hover_is_smart and hover_rect is not None:
                        self._add_custom_region(hover_rect, kind="smart", multi=True)

            if self._dragging_new:
                self._drag_cur_px = (cur_px, cur_py)
                dx = abs(self._drag_cur_px[0] - self._drag_start_px[0])
                dy = abs(self._drag_cur_px[1] - self._drag_start_px[1])
                if imgui.is_mouse_released(0):
                    self._dragging_new = False
                    use_multi = self._multi_mode or bool(io.key_ctrl)
                    picked_node = self._down_hover_node
                    picked_smart = self._down_hover_smart_rect
                    self._down_hover_node = None
                    self._down_hover_smart_rect = None
                    if dx >= 8 or dy >= 8:
                        # Completed manual box drag
                        r = (
                            min(self._drag_start_px[0], self._drag_cur_px[0]),
                            min(self._drag_start_px[1], self._drag_cur_px[1]),
                            max(self._drag_start_px[0], self._drag_cur_px[0]),
                            max(self._drag_start_px[1], self._drag_cur_px[1]),
                        )
                        self._add_custom_region(r, kind="manual", multi=use_multi)
                    elif picked_node is not None:
                        self._toggle_select(picked_node.id, multi=use_multi, reveal=True)
                    elif picked_smart is not None:
                        self._add_custom_region(picked_smart, kind="smart", multi=use_multi)

            # Draw dim mask & selected regions (live spotlight effect matching exported image)
            sel_rects = self._selected_rects()
            if sel_rects:
                if len(sel_rects) == 1:
                    sp0, sp1 = _to_screen(sel_rects[0])
                    mask = u32(ImVec4(0.0, 0.0, 0.0, 0.48))
                    dl.add_rect_filled(img_p0, ImVec2(img_p1.x, sp0.y), mask)
                    dl.add_rect_filled(ImVec2(img_p0.x, sp1.y), img_p1, mask)
                    dl.add_rect_filled(ImVec2(img_p0.x, sp0.y), ImVec2(sp0.x, sp1.y), mask)
                    dl.add_rect_filled(ImVec2(sp1.x, sp0.y), ImVec2(img_p1.x, sp1.y), mask)
                elif cfg.multi_select_mode == "bbox":
                    ux1 = min(r[0] for r in sel_rects)
                    uy1 = min(r[1] for r in sel_rects)
                    ux2 = max(r[2] for r in sel_rects)
                    uy2 = max(r[3] for r in sel_rects)
                    bp0, bp1 = _to_screen((ux1, uy1, ux2, uy2))
                    # Dim outside the bounding box
                    out_mask = u32(ImVec4(0.0, 0.0, 0.0, 0.52))
                    dl.add_rect_filled(img_p0, ImVec2(img_p1.x, bp0.y), out_mask)
                    dl.add_rect_filled(ImVec2(img_p0.x, bp1.y), img_p1, out_mask)
                    dl.add_rect_filled(ImVec2(img_p0.x, bp0.y), ImVec2(bp0.x, bp1.y), out_mask)
                    dl.add_rect_filled(ImVec2(bp1.x, bp0.y), ImVec2(img_p1.x, bp1.y), out_mask)
                    # Dim unselected gaps INSIDE the bounding box using exact bbox_mask_opacity
                    in_alpha = max(0.0, min(1.0, float(cfg.bbox_mask_opacity) / 100.0))
                    if in_alpha > 0.0:
                        dl.add_rect_filled(bp0, bp1, u32(ImVec4(14 / 255.0, 16 / 255.0, 22 / 255.0, in_alpha)))
                    # Punch out every selected rect at 100% original brightness
                    if tex_id > 0:
                        for r in sel_rects:
                            rp0, rp1 = _to_screen(r)
                            uv0 = ImVec2(r[0] / max(1.0, img_w), r[1] / max(1.0, img_h))
                            uv1 = ImVec2(r[2] / max(1.0, img_w), r[3] / max(1.0, img_h))
                            dl.add_image(imgui.ImTextureRef(tex_id), rp0, rp1, uv0, uv1)
                    # Subtle outer bounding-box frame so the final export bounds are clear
                    dl.add_rect(bp0, bp1, u32(with_alpha(theme.teal, 0.75)), 0.0, 1.4)
                else:
                    dl.add_rect_filled(img_p0, img_p1, u32(ImVec4(0.0, 0.0, 0.0, 0.42)))
                    if tex_id > 0:
                        for r in sel_rects:
                            rp0, rp1 = _to_screen(r)
                            uv0 = ImVec2(r[0] / max(1.0, img_w), r[1] / max(1.0, img_h))
                            uv1 = ImVec2(r[2] / max(1.0, img_w), r[3] / max(1.0, img_h))
                            dl.add_image(imgui.ImTextureRef(tex_id), rp0, rp1, uv0, uv1)

                for idx_r, r in enumerate(sel_rects, start=1):
                    sp0, sp1 = _to_screen(r)
                    dl.add_rect(sp0, sp1, u32(theme.accent), 0.0, 2.2)
                    if len(sel_rects) > 1:
                        dl.add_rect_filled(sp0, ImVec2(sp0.x + 20.0, sp0.y + 18.0), u32(theme.accent), 3.0)
                        dl.add_text(ImVec2(sp0.x + 6.0, sp0.y + 1.0), u32(ImVec4(1.0, 1.0, 1.0, 1.0)), str(idx_r))

            # Draw hover preview
            if hover_rect is not None and not (self._dragging_new and (abs(self._drag_cur_px[0] - self._drag_start_px[0]) >= 8 or abs(self._drag_cur_px[1] - self._drag_start_px[1]) >= 8)):
                hp0, hp1 = _to_screen(hover_rect)
                col = theme.teal if hover_is_smart else theme.amber
                dl.add_rect_filled(hp0, hp1, u32(with_alpha(col, 0.14)))
                dl.add_rect(hp0, hp1, u32(col), 0.0, 1.8)

            # Draw active manual drag box + auto pixel magnifier
            drag_rect: Rect | None = None
            if self._dragging_new:
                dx = abs(self._drag_cur_px[0] - self._drag_start_px[0])
                dy = abs(self._drag_cur_px[1] - self._drag_start_px[1])
                if dx >= 4 or dy >= 4:
                    drag_rect = (
                        min(self._drag_start_px[0], self._drag_cur_px[0]),
                        min(self._drag_start_px[1], self._drag_cur_px[1]),
                        max(self._drag_start_px[0], self._drag_cur_px[0]),
                        max(self._drag_start_px[1], self._drag_cur_px[1]),
                    )
                    dp0, dp1 = _to_screen(drag_rect)
                    dl.add_rect_filled(dp0, dp1, u32(with_alpha(theme.accent, 0.16)))
                    dl.add_rect(dp0, dp1, u32(theme.accent), 0.0, 2.0)

            if self._dragging_new or (self._pick_mode == "manual" and hovered):
                self._draw_magnifier(dl, tex_id, cur_px, cur_py, mpos, drag_rect, theme)
        finally:
            imgui.end_child()

        # ---- Bottom Action Pipeline Bar (dynamically measured so right buttons never clip) ----
        imgui.spacing()
        sel_rects = self._selected_rects()
        if not sel_rects:
            summary = f"未选局部（全屏 {self.session.width}×{self.session.height}）· 左键选 / 右键或Ctrl多选 / 拖拽框选 / 滚轮切层级"
        else:
            out_img = self._composed_image()
            summary = f"已选 {len(sel_rects)} 区域 · 输出 {out_img.width}×{out_img.height} px · 右键或Ctrl继续多选"

        lbl_edit = "编辑 (E)"
        lbl_copy = "复制图片 (Enter)"
        lbl_save = "保存并复制路径 (Ctrl+S)"
        lbl_ocr = "OCR (O)"
        lbl_cancel = "取消"
        st = imgui.get_style()
        pad_x2 = st.frame_padding.x * 2.0
        sp_x = st.item_spacing.x
        btn_area_w = (
            imgui.calc_text_size(lbl_edit).x + pad_x2
            + imgui.calc_text_size(lbl_copy).x + pad_x2
            + imgui.calc_text_size(lbl_save).x + pad_x2
            + imgui.calc_text_size(lbl_ocr).x + pad_x2
            + imgui.calc_text_size(lbl_cancel).x + pad_x2
            + sp_x * 4.0
        )
        win_w = imgui.get_window_width()
        win_pad = st.window_padding.x
        bx = max(win_pad, win_w - win_pad - btn_area_w)
        max_sum_w = max(80.0, bx - win_pad - 12.0)

        imgui.align_text_to_frame_padding()
        imgui.text_colored(theme.text_muted, trim_label(summary, max_sum_w))

        imgui.same_line()
        imgui.set_cursor_pos_x(bx)

        if imgui.button(f"{lbl_edit}##sh_edit"):
            self._enter_edit_stage()
            return
        imgui.same_line()
        with accent_button(theme):
            if imgui.button(f"{lbl_copy}##sh_copy"):
                self._action_copy_image()
                return
        imgui.same_line()
        with teal_button(theme):
            if imgui.button(f"{lbl_save}##sh_save"):
                self._action_save_image()
                return
        imgui.same_line()
        imgui.begin_disabled(self._ocr_busy)
        do_ocr = imgui.button(f"{lbl_ocr}##sh_ocr")
        imgui.end_disabled()
        if do_ocr:
            self._action_ocr()
            return
        imgui.same_line()
        with danger_button(theme):
            if imgui.button(f"{lbl_cancel}##sh_cancel"):
                self.on_dismiss()
                return

    # ------------------------------------------------------------------
    # Stage 2: Pure-Vector In-Place Annotation Editor (imgui-kit ImageAnnotationCanvas)
    # ------------------------------------------------------------------
    def _render_edit_stage(self, theme: ThemePalette, fonts: FontManager) -> None:
        base_img = self.annotator._base_img
        if base_img is None:
            self._leave_edit_stage()
            return

        io = imgui.get_io()
        no_popup = not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        bw, bh = base_img.width, base_img.height

        # Global Stage-2 shortcuts (delegate element/tool shortcuts to ImageAnnotationCanvas)
        if no_popup and self.annotator._text_pos_px is None and not io.want_text_input:
            if imgui.is_key_pressed(imgui.Key.escape, False):
                if self.annotator.selected_idx is not None:
                    self.annotator.selected_idx = None
                else:
                    self._leave_edit_stage()
                    return
            elif imgui.is_key_pressed(imgui.Key.enter, False) or imgui.is_key_pressed(imgui.Key.keypad_enter, False):
                self._action_copy_image()
                return
            elif io.key_ctrl and imgui.is_key_pressed(imgui.Key.s, False):
                self._action_save_image()
                return

        # ---- Top Unified Vector-Icon Editor Toolbar ----
        if icon_tool_button("##ed_back", "back", theme, tooltip="返回区域选择 (Esc)"):
            self._leave_edit_stage()
            return
        toolbar_separator(theme)
        self.annotator.render_toolbar(theme=theme)
        imgui.separator()

        # ---- Center Vector Editor Canvas ----
        footer_h = imgui.get_frame_height() + 18.0
        avail = imgui.get_content_region_avail()
        body_h = max(180.0, avail.y - footer_h)
        self.annotator.render(width=avail.x, height=body_h, theme=theme)

        # ---- Bottom Editor Action Bar ----
        imgui.spacing()
        summary = (
            f"矢量编辑 · {bw}×{bh} px · {len(self.annotator.history.items)} 个图元 · "
            "右键拖拽移动 · 方向键微调(Shift×10) · C切色 · Ctrl+Z/Y撤销重做"
        )
        lbl_copy = "复制图片 (Enter)"
        lbl_save = "保存并复制路径 (Ctrl+S)"
        lbl_cancel = "取消"
        st = imgui.get_style()
        pad_x2 = st.frame_padding.x * 2.0
        sp_x = st.item_spacing.x
        btn_area_w = (
            imgui.calc_text_size(lbl_copy).x + pad_x2
            + imgui.calc_text_size(lbl_save).x + pad_x2
            + imgui.calc_text_size(lbl_cancel).x + pad_x2
            + sp_x * 2.0
        )
        win_w = imgui.get_window_width()
        win_pad = st.window_padding.x
        bx = max(win_pad, win_w - win_pad - btn_area_w)
        max_sum_w = max(80.0, bx - win_pad - 12.0)

        imgui.align_text_to_frame_padding()
        imgui.text_colored(theme.text_muted, trim_label(summary, max_sum_w))

        imgui.same_line()
        imgui.set_cursor_pos_x(bx)

        with accent_button(theme):
            if imgui.button(f"{lbl_copy}##ed_copy"):
                self._action_copy_image()
                return
        imgui.same_line()
        with teal_button(theme):
            if imgui.button(f"{lbl_save}##ed_save"):
                self._action_save_image()
                return
        imgui.same_line()
        with danger_button(theme):
            if imgui.button(f"{lbl_cancel}##ed_cancel"):
                self.on_dismiss()
                return
