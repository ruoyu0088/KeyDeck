"""Unit tests for Screenshot Studio config, OpenCV smart region detection, composition, and OCR."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from app.screenshot.capture import (
    compose_selected_regions,
    detect_cv_regions,
    find_smart_region_at,
    save_screenshot_image,
)
from app.screenshot.config import (
    ScreenshotConfig,
    load_screenshot_config,
    load_screenshot_config_merged,
    save_screenshot_config,
    save_screenshot_config_delta,
)
from app.screenshot.editor import (
    ANNOTATION_COLORS,
    Annotation,
    AnnotationHistory,
    hit_test_annotation,
    hit_test_handle,
    move_annotation,
    render_annotations_pil,
    resize_annotation,
    sample_mosaic_grid,
)
from app.screenshot.ocr import (
    check_ocr_model_usable,
    clean_ocr_text,
    ocr_pil_image,
    ocr_pil_image_detailed,
    reconstruct_ocr_paragraphs,
)


class TestScreenshotModules(unittest.TestCase):
    def test_config_roundtrip_and_delta_merge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo.toml"
            local = root / "local.toml"
            base = ScreenshotConfig(smart_expand_px=3, multi_select_mode="bbox")
            save_screenshot_config(base, repo)
            loaded = load_screenshot_config(repo)
            self.assertEqual(loaded.smart_expand_px, 3)

            # Delta save only writes changed fields
            mod = ScreenshotConfig(smart_expand_px=6, multi_select_mode="stitch_v")
            save_screenshot_config_delta(mod, repo, local)
            self.assertTrue(local.exists())
            ltxt = local.read_text(encoding="utf-8")
            self.assertIn("smart_expand_px = 6", ltxt)
            self.assertIn('multi_select_mode = "stitch_v"', ltxt)
            self.assertNotIn("jpg_quality", ltxt)

            merged = load_screenshot_config_merged(repo, local)
            self.assertEqual(merged.smart_expand_px, 6)
            self.assertEqual(merged.multi_select_mode, "stitch_v")
            self.assertEqual(merged.jpg_quality, 92)
            self.assertEqual(merged.ocr_order, ["paddleocr_v5_mobile", "paddleocr_v5_server", "windows_ocr"])

            # Local-only model_dir delta preserves repo defaults while overriding only model_dir
            mod.ocr_models["paddleocr_v5_mobile"].model_dir = r"C:\fake\ppocrv5_mobile"
            save_screenshot_config_delta(mod, repo, local)
            ltxt2 = local.read_text(encoding="utf-8")
            self.assertIn("[ocr.models.paddleocr_v5_mobile]", ltxt2)
            self.assertIn("ppocrv5_mobile", ltxt2)
            self.assertNotIn("[ocr.models.windows_ocr]", ltxt2)

            merged2 = load_screenshot_config_merged(repo, local)
            self.assertEqual(merged2.ocr_models["paddleocr_v5_mobile"].model_dir, r"C:\fake\ppocrv5_mobile")
            self.assertEqual(merged2.ocr_models["paddleocr_v5_mobile"].backend, "rapidocr_ppocrv5")
            usable, reason = check_ocr_model_usable(merged2.ocr_models["paddleocr_v5_mobile"])
            self.assertFalse(usable)
            self.assertTrue(reason)

    def test_opencv_smart_region_and_border_expand(self) -> None:
        # Synthetic UI screenshot: dark background with a distinct bordered panel & inner button
        img = Image.new("RGB", (400, 300), (24, 24, 28))
        draw = ImageDraw.Draw(img)
        draw.rectangle([40, 30, 340, 250], fill=(45, 48, 56), outline=(140, 160, 200), width=2)
        draw.rectangle([80, 90, 200, 140], fill=(70, 130, 210), outline=(220, 235, 255), width=2)

        regions = detect_cv_regions(img)
        self.assertTrue(regions)

        # Clicking inside the inner button should find the button first, expanded by +4px
        hit_btn = find_smart_region_at(140, 115, regions, 400, 300, expand_px=4, level_offset=0)
        self.assertIsNotNone(hit_btn)
        assert hit_btn is not None
        self.assertLessEqual(hit_btn[0], 80)
        self.assertGreaterEqual(hit_btn[2], 200)
        self.assertLess(hit_btn[2] - hit_btn[0], 160)

        # Stepping level_offset outward should find the enclosing panel
        hit_panel = find_smart_region_at(140, 115, regions, 400, 300, expand_px=4, level_offset=1)
        self.assertIsNotNone(hit_panel)
        assert hit_panel is not None
        self.assertGreater(hit_panel[2] - hit_panel[0], hit_btn[2] - hit_btn[0])

    def test_graceful_degradation_without_opencv(self) -> None:
        from unittest.mock import patch
        from imgui_bundle import ImVec2, imgui
        from imgui_kit import DARK_THEME
        from app.screenshot import capture as cap_mod
        from app.ui.screenshot_view import ScreenshotStudioView

        img = Image.new("RGB", (320, 240), (30, 30, 35))
        with patch.object(cap_mod, "cv2", None):
            self.assertFalse(cap_mod.is_opencv_available())
            self.assertEqual(cap_mod.detect_cv_regions(img), [])

            ctx = imgui.create_context()
            io = imgui.get_io()
            io.display_size = (1024, 720)
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            toasts: list[tuple[str, str]] = []
            try:
                cfg = ScreenshotConfig()
                root = cap_mod.RegionNode("screen_full", "全屏", "screen", (0, 0, 320, 240))
                session = cap_mod.CaptureSession(img, (0, 0, 320, 240), 320, 240, root, [])
                view = ScreenshotStudioView(
                    get_config=lambda: cfg,
                    on_config_changed=lambda: None,
                    on_open_full_ui=lambda: None,
                    on_dismiss=lambda: None,
                    toast=lambda m, t: toasts.append((m, t)),
                )
                view._pick_mode = "cv"
                view.load_session(session)
                self.assertEqual(view._pick_mode, "uia")
                view._ensure_texture = lambda: 1  # type: ignore[method-assign]

                def _frame() -> None:
                    io.delta_time = 1 / 60
                    imgui.new_frame()
                    imgui.set_next_window_size(ImVec2(960, 680))
                    imgui.begin("##test_nocv")
                    view.render(DARK_THEME, None)  # type: ignore[arg-type]
                    imgui.end()
                    imgui.end_frame()

                _frame()
                io.add_key_event(imgui.Key._2, True)
                _frame()
                io.add_key_event(imgui.Key._2, False)
                _frame()
                self.assertEqual(view._pick_mode, "uia")
                self.assertTrue(any("opencv-python" in m for m, _ in toasts))
            finally:
                imgui.destroy_context(ctx)
                Path("imgui.ini").unlink(missing_ok=True)

    def test_compose_regions_and_save(self) -> None:
        img = Image.new("RGB", (300, 200), (200, 210, 220))
        r1 = (10, 10, 110, 60)   # 100x50
        r2 = (150, 100, 270, 140)  # 120x40

        bbox = compose_selected_regions(img, [r1, r2], mode="bbox", bbox_mask_opacity=55)
        self.assertEqual(bbox.size, (260, 130))
        # Inside selected r1 -> original bright pixel preserved
        self.assertEqual(bbox.getpixel((5, 5)), (200, 210, 220))
        # Unselected gap area inside bbox -> dimmed by 55% mask
        self.assertLess(bbox.getpixel((200, 10))[0], 130)

        bbox_opaque = compose_selected_regions(img, [r1, r2], mode="bbox", bbox_mask_opacity=100)
        self.assertEqual(bbox_opaque.getpixel((200, 10)), (14, 16, 22))
        bbox_clear = compose_selected_regions(img, [r1, r2], mode="bbox", bbox_mask_opacity=0)
        self.assertEqual(bbox_clear.getpixel((200, 10)), (200, 210, 220))

        sv = compose_selected_regions(img, [r1, r2], mode="stitch_v", gap_px=10)
        self.assertEqual(sv.size, (120, 100))

        sh = compose_selected_regions(img, [r1, r2], mode="stitch_h", gap_px=10)
        self.assertEqual(sh.size, (230, 50))

        # 4 equal 80x60 rects -> pack should form a balanced 2x2 grid (~170x130), neither too wide nor too tall
        r4 = [(0, 0, 80, 60), (90, 0, 170, 60), (0, 70, 80, 130), (90, 70, 170, 130)]
        pk = compose_selected_regions(img, r4, mode="pack", gap_px=10)
        sv4 = compose_selected_regions(img, r4, mode="stitch_v", gap_px=10)
        sh4 = compose_selected_regions(img, r4, mode="stitch_h", gap_px=10)
        self.assertLess(pk.width, sh4.width)
        self.assertLess(pk.height, sv4.height)
        self.assertEqual(pk.size, (170, 130))

        with tempfile.TemporaryDirectory() as td:
            cfg = ScreenshotConfig(save_dir=td, filename_template="shot_{date}.png", image_format="png")
            p1 = save_screenshot_image(bbox, cfg)
            p2 = save_screenshot_image(bbox, cfg)
            self.assertTrue(p1.exists())
            self.assertTrue(p2.exists())
            self.assertNotEqual(p1, p2)

    def test_clean_ocr_text(self) -> None:
        self.assertEqual(
            clean_ocr_text("你 好 世 界 Hello World ， 测 试 。 \n第 二 行 ？ "),
            "你好世界 Hello World，测试。\n第二行？",
        )

    def test_reconstruct_ocr_paragraphs(self) -> None:
        def _box(x1: float, y1: float, x2: float, y2: float):
            return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]

        # Simulate inline code spans splitting one visual line + soft-wrapped Chinese bullet paragraph
        boxes = [
            _box(10, 10, 260, 28),   # Heading (short, ends with ：)
            _box(10, 36, 130, 54),   # Bullet 1 part 1 (same Y)
            _box(134, 36, 320, 54),  # Bullet 1 part 2 (inline code)
            _box(324, 36, 520, 54),  # Bullet 1 part 3 (reaches right margin, ends with （左)
            _box(24, 60, 410, 78),   # Soft-wrap continuation of Bullet 1
            _box(10, 86, 120, 104),  # Bullet 2 part 1
            _box(126, 86, 480, 104), # Bullet 2 part 2
        ]
        txts = [
            "已改为两段式O键OCR流程并提交：",
            "·第一次按O(或点",
            "OCR (O))：在",
            "screenshot_view.py中弹出结果（左",
            "侧显示原图，右侧显示识别文本）。",
            "·第二次按O：",
            "复制到剪贴板并关闭窗口。",
        ]
        out = reconstruct_ocr_paragraphs(boxes, txts)
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "已改为两段式O键OCR流程并提交：")
        self.assertIn("screenshot_view.py", lines[1])
        self.assertIn("（左侧显示原图，右侧显示识别文本）。", lines[1])
        self.assertEqual(lines[2], "·第二次按O：复制到剪贴板并关闭窗口。")

    def test_annotation_rasterizer_and_history(self) -> None:
        base = Image.new("RGB", (300, 200), (240, 240, 240))
        # Paint a contrasting stripe so mosaic changes pixels visibly
        d = ImageDraw.Draw(base)
        for x in range(180, 260, 4):
            d.line([(x, 20), (x, 80)], fill=(20, 40, 200), width=2)

        hist = AnnotationHistory()
        annos = [
            Annotation(kind="rect", color=ANNOTATION_COLORS[0][1], thickness=4, rect=(10, 10, 90, 70)),
            Annotation(kind="ellipse", color=ANNOTATION_COLORS[1][1], thickness=3, rect=(100, 10, 170, 70)),
            Annotation(kind="arrow", color=ANNOTATION_COLORS[2][1], thickness=4, rect=(20, 140, 120, 100)),
            Annotation(kind="pen", color=ANNOTATION_COLORS[3][1], thickness=4, points=[(130, 110), (160, 140), (200, 120)]),
            Annotation(kind="mosaic", rect=(180, 20, 260, 80), mosaic_size=12),
            Annotation(kind="text", color=ANNOTATION_COLORS[0][1], rect=(20, 155, 20, 155), text="测试批注", font_size=22),
        ]
        for a in annos:
            hist.push(a)
        self.assertEqual(len(hist.items), 6)
        self.assertTrue(hist.can_undo())
        self.assertFalse(hist.can_redo())

        out = render_annotations_pil(base, hist.items)
        self.assertEqual(out.size, base.size)
        self.assertNotEqual(out.tobytes(), base.tobytes())
        # Rect border pixel at (10, 10) should be red
        self.assertEqual(out.getpixel((10, 10)), (239, 68, 68))

        self.assertTrue(hist.undo())
        self.assertEqual(len(hist.items), 5)
        self.assertTrue(hist.can_redo())
        self.assertTrue(hist.redo())
        self.assertEqual(len(hist.items), 6)

        # Hit-testing (solid interior for rect/ellipse!), handle hit-testing, move, resize, and snapshot Undo/Redo
        self.assertEqual(hit_test_annotation(hist.items, 50, 40), 0)  # solid rect interior
        self.assertEqual(hit_test_annotation(hist.items, 135, 40), 1)  # solid ellipse interior
        self.assertEqual(hit_test_handle(hist.items[0], 90, 70), "se")
        self.assertEqual(hit_test_handle(hist.items[2], 120, 100), "end")

        hist.snapshot()
        move_annotation(hist.items[0], 15, 10, 300, 200)
        self.assertEqual(hist.items[0].rect, (25, 20, 105, 80))

        hist.snapshot()
        resize_annotation(hist.items[0], "se", 140, 100, 300, 200)
        self.assertEqual(hist.items[0].rect, (25, 20, 140, 100))

        # Undo resize -> back to moved rect; Undo move -> back to original rect
        self.assertTrue(hist.undo())
        self.assertEqual(hist.items[0].rect, (25, 20, 105, 80))
        self.assertTrue(hist.undo())
        self.assertEqual(hist.items[0].rect, (10, 10, 90, 70))
        # Redo move
        self.assertTrue(hist.redo())
        self.assertEqual(hist.items[0].rect, (25, 20, 105, 80))

        # Mosaic grid sampler returns non-empty pixel cells
        cells = sample_mosaic_grid(base, (180, 20, 260, 80), 12)
        self.assertGreater(len(cells), 10)

        # Delete & Undo delete
        self.assertTrue(hist.delete(0))
        self.assertEqual(len(hist.items), 5)
        self.assertTrue(hist.undo())
        self.assertEqual(len(hist.items), 6)

        hist.clear()
        self.assertEqual(len(hist.items), 0)
        self.assertTrue(hist.undo())
        self.assertEqual(len(hist.items), 6)

    def test_live_windows_ocr(self) -> None:
        from PIL import ImageFont

        font_path = Path("C:/Windows/Fonts/msyh.ttc")
        img = Image.new("RGB", (600, 180), "white")
        draw = ImageDraw.Draw(img)
        if font_path.exists():
            fnt = ImageFont.truetype(str(font_path), 40)
            draw.text((24, 30), "Hello KeyDeck 2026", fill="black", font=fnt)
            draw.text((24, 100), "截图离线文字识别测试", fill="black", font=fnt)
        else:
            draw.text((24, 60), "KeyDeck 2026", fill="black")

        ok, text, used_model = ocr_pil_image_detailed(img, cfg=ScreenshotConfig())
        self.assertTrue(ok, f"OCR failed: {text}")
        self.assertEqual(used_model, "windows_ocr")
        self.assertIn("KeyDeck", text)
        if font_path.exists():
            self.assertIn("截图", text)

    def test_headless_imgui_render_all_states(self) -> None:
        """Exercise every render branch of ScreenshotStudioView & ScreenshotSettingsTab in headless ImGui."""
        from imgui_bundle import ImVec2, imgui
        from imgui_kit import DARK_THEME
        from app.screenshot.capture import CaptureSession, RegionNode
        from app.ui.screenshot_view import ScreenshotStudioView
        from app.ui.tab_screenshot import ScreenshotSettingsTab

        ctx = imgui.create_context()
        io = imgui.get_io()
        io.display_size = (1280, 800)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        try:
            cfg = ScreenshotConfig(show_magnifier=True, multi_select_mode="bbox")
            img = Image.new("RGB", (640, 480), (30, 35, 45))
            root = RegionNode(
                id="screen_full",
                name="当前全屏 (640×480)",
                kind="screen",
                rect=(0, 0, 640, 480),
                children=[
                    RegionNode("w0", "TestWin", "window", (20, 20, 320, 260), process="test.exe"),
                    RegionNode("w1", "OtherWin", "window", (340, 40, 620, 440), process="other.exe"),
                ],
            )
            session = CaptureSession(img, (0, 0, 640, 480), 640, 480, root, [(50, 50, 200, 150)])

            view = ScreenshotStudioView(
                get_config=lambda: cfg,
                on_config_changed=lambda: None,
                on_open_full_ui=lambda: None,
                on_dismiss=lambda: None,
                toast=lambda _m, _t: None,
            )
            view.load_session(session)
            # Bypass GL texture upload in headless mode (no OpenGL context)
            view._ensure_texture = lambda: 1  # type: ignore[method-assign]
            view._ensure_preview_texture = lambda rects, c: (1, 200, 140) if len(rects) >= 2 else (0, 0, 0)  # type: ignore[method-assign]

            tab = ScreenshotSettingsTab(
                get_config=lambda: cfg,
                on_changed=lambda _m: None,
                on_start_capture=lambda: None,
                toast=lambda _m, _t: None,
            )

            def _run_frame() -> None:
                io.delta_time = 1 / 60
                imgui.new_frame()
                imgui.set_next_window_size(ImVec2(1200, 760))
                imgui.begin("##test_shot")
                view.render(DARK_THEME, None)  # type: ignore[arg-type]
                imgui.end()
                imgui.begin("##test_tab")
                tab.render(DARK_THEME)
                imgui.end()
                imgui.end_frame()

            # 1. Empty selection
            _run_frame()
            # 2. Single UIA selection (4-quad dim mask)
            view._toggle_select("w0", multi=False)
            _run_frame()
            # 3. Multi-select in bbox, stitch_v, and pack modes (numbered badges + live preview panel)
            view._toggle_select("w1", multi=True)
            _run_frame()
            cfg.multi_select_mode = "stitch_v"
            _run_frame()
            cfg.multi_select_mode = "pack"
            _run_frame()
            # 'P' hotkey cycles merge mode (pack -> bbox)
            io.add_key_event(imgui.Key.p, True)
            _run_frame()
            io.add_key_event(imgui.Key.p, False)
            _run_frame()
            self.assertEqual(cfg.multi_select_mode, "bbox")
            # 4. Active manual drag + pixel magnifier
            view._dragging_new = True
            view._drag_start_px = (100, 100)
            view._drag_cur_px = (240, 180)
            view._hover_tree_rect = (20, 20, 320, 260)
            _run_frame()
            # 5. Simulate real canvas click (down frame -> up frame) & multi-select & tree reveal
            view._selected_ids.clear()
            view._dragging_new = False
            nested_child = RegionNode("w0_c1", "InnerBtn", "uia", (40, 40, 120, 100), control_type="按钮")
            root.children[0].children.append(nested_child)
            # Mouse down records hovered UIA node; mouse up at same pos selects & reveals it in tree
            view._down_hover_node = nested_child
            view._drag_start_px = (0, 0)
            view._drag_cur_px = (0, 0)
            view._dragging_new = True
            io.add_mouse_button_event(0, True)
            _run_frame()
            io.add_mouse_button_event(0, False)
            _run_frame()
            self.assertEqual(view._selected_ids, ["w0_c1"])
            self.assertIn("w0", view._expand_ids)
            self.assertEqual(view._reveal_node_id, "w0_c1")
            # Next frame consumes expand & reveal cleanly in the left tree
            _run_frame()
            self.assertEqual(view._expand_ids, set())
            self.assertIsNone(view._reveal_node_id)

            # Multi-select mode adds second region without Ctrl
            view._multi_mode = True
            view._down_hover_node = root.children[1]
            view._drag_start_px = (0, 0)
            view._drag_cur_px = (0, 0)
            view._dragging_new = True
            io.add_mouse_button_event(0, True)
            _run_frame()
            io.add_mouse_button_event(0, False)
            _run_frame()
            self.assertEqual(view._selected_ids, ["w0_c1", "w1"])

            # Switch through all 3 modes via keys 1 / 2 / 3 + M/A/X toolbar shortcuts
            for key, expected in ((imgui.Key._2, "cv"), (imgui.Key._3, "manual"), (imgui.Key._1, "uia")):
                io.add_key_event(key, True)
                _run_frame()
                io.add_key_event(key, False)
                _run_frame()
                self.assertEqual(view._pick_mode, expected)

            prev_multi = view._multi_mode
            io.add_key_event(imgui.Key.m, True)
            _run_frame()
            io.add_key_event(imgui.Key.m, False)
            _run_frame()
            self.assertNotEqual(view._multi_mode, prev_multi)

            io.add_key_event(imgui.Key.a, True)
            _run_frame()
            io.add_key_event(imgui.Key.a, False)
            _run_frame()
            self.assertEqual(view._selected_ids, [root.id])

            io.add_key_event(imgui.Key.x, True)
            _run_frame()
            io.add_key_event(imgui.Key.x, False)
            _run_frame()
            self.assertEqual(view._selected_ids, [])

            # Verify OCR busy state & clicking OCR button does not break begin_disabled/end_disabled
            ocr_called = [0]
            view._action_ocr = lambda: ocr_called.__setitem__(0, ocr_called[0] + 1)  # type: ignore[method-assign]
            view._ocr_busy = True
            _run_frame()
            view._ocr_busy = False
            io.add_key_event(imgui.Key.o, True)
            _run_frame()
            io.add_key_event(imgui.Key.o, False)
            _run_frame()
            self.assertEqual(ocr_called[0], 1)

            # Simulate actual click on OCR button (force imgui.button to return True for ##sh_ocr)
            orig_button = imgui.button

            def _fake_ocr_click(label: str, *args, **kwargs) -> bool:
                if "##sh_ocr" in label:
                    return True
                return orig_button(label, *args, **kwargs)

            imgui.button = _fake_ocr_click  # type: ignore[assignment]
            try:
                _run_frame()
            finally:
                imgui.button = orig_button  # type: ignore[assignment]
            self.assertEqual(ocr_called[0], 2)

            # Exercise OCR result preview stage (first O -> show result, second O -> copy & close)
            dismiss_count = [0]
            view.on_dismiss = lambda: dismiss_count.__setitem__(0, dismiss_count[0] + 1)
            view._ensure_ocr_texture = lambda: 1  # type: ignore[method-assign]
            view._ocr_img = img
            view._ocr_result_open = True
            view._ocr_busy = True
            _run_frame()
            view._ocr_busy = False
            view._ocr_model = "paddleocr_v5_mobile"
            view._ocr_text = "测试 OCR 预览结果"
            _run_frame()
            # Pressing O a second time copies text & dismisses Screenshot Studio
            io.add_key_event(imgui.Key.o, True)
            _run_frame()
            io.add_key_event(imgui.Key.o, False)
            _run_frame()
            self.assertFalse(view._ocr_result_open)
            self.assertEqual(dismiss_count[0], 1)

            # Exercise Stage 2: Pure-Vector Annotation Editor powered by imgui-kit ImageAnnotationCanvas
            view.annotator._ensure_texture = lambda: 1  # type: ignore[method-assign]
            view._enter_edit_stage()
            self.assertEqual(view._stage, "edit")
            _run_frame()

            # Pre-populate all 6 vector annotation kinds so live vector rendering & handles are exercised
            view.annotator.history.push(Annotation(kind="rect", color=ANNOTATION_COLORS[0][1], thickness=4, rect=(20, 20, 100, 80)))
            view.annotator.history.push(Annotation(kind="ellipse", color=ANNOTATION_COLORS[1][1], thickness=3, rect=(110, 20, 180, 80)))
            view.annotator.history.push(Annotation(kind="arrow", color=ANNOTATION_COLORS[2][1], thickness=4, rect=(20, 120, 120, 90)))
            view.annotator.history.push(Annotation(kind="pen", color=ANNOTATION_COLORS[3][1], thickness=3, points=[(130, 110), (160, 130), (190, 115)]))
            view.annotator.history.push(Annotation(kind="mosaic", rect=(200, 20, 260, 80), mosaic_size=12))
            view.annotator.selected_idx = 0
            _run_frame()

            for key, tool_id in (
                (imgui.Key._0, "select"),
                (imgui.Key._2, "ellipse"),
                (imgui.Key._3, "arrow"),
                (imgui.Key._4, "pen"),
                (imgui.Key._5, "mosaic"),
                (imgui.Key._6, "text"),
                (imgui.Key._1, "rect"),
                (imgui.Key.v, "select"),
            ):
                io.add_key_event(key, True)
                _run_frame()
                io.add_key_event(key, False)
                _run_frame()
                self.assertEqual(view.annotator.tool, tool_id)

                # Render live drag preview for each drawing tool
                if tool_id not in ("text", "select"):
                    view.annotator._drag_mode = "draw"
                    view.annotator._start_px = (20, 20)
                    view.annotator._cur_px = (120, 90)
                    view.annotator._pen_pts = [(20, 20), (60, 50), (120, 90)]
                    _run_frame()
                    view.annotator._drag_mode = "none"

            # Render floating text input box & commit new text annotation
            view.annotator.tool = "text"
            view.annotator._text_pos_px = (40, 40)
            view.annotator._text_edit_idx = None
            view.annotator._text_buf = "批注测试"
            _run_frame()
            view.annotator._commit_text_annotation()
            self.assertEqual(len(view.annotator.history.items), 6)
            _run_frame()

            # Export composites all vector items onto base image cleanly
            exported = view._current_export_image()
            self.assertEqual(exported.size, view.annotator._base_img.size)

            # Keyboard micro-nudge (Right Arrow = +1px) & C hotkey color cycling on selected element
            view.annotator.selected_idx = 0
            orig_rect = view.annotator.history.items[0].rect
            orig_col = view.annotator.history.items[0].color
            io.add_key_event(imgui.Key.right_arrow, True)
            _run_frame()
            io.add_key_event(imgui.Key.right_arrow, False)
            _run_frame()
            self.assertEqual(view.annotator.history.items[0].rect[0], orig_rect[0] + 1)

            io.add_key_event(imgui.Key.c, True)
            _run_frame()
            io.add_key_event(imgui.Key.c, False)
            _run_frame()
            self.assertNotEqual(view.annotator.history.items[0].color, orig_col)

            # '[' / ']' thickness hotkeys on selected element
            orig_th = view.annotator.history.items[0].thickness
            io.add_key_event(imgui.Key.right_bracket, True)
            _run_frame()
            io.add_key_event(imgui.Key.right_bracket, False)
            _run_frame()
            self.assertEqual(view.annotator.history.items[0].thickness, orig_th + 1)

            # Esc first clears selection, second Esc leaves edit stage back to select
            view.annotator.selected_idx = 0
            io.add_key_event(imgui.Key.escape, True)
            _run_frame()
            io.add_key_event(imgui.Key.escape, False)
            _run_frame()
            self.assertIsNone(view.annotator.selected_idx)
            self.assertEqual(view._stage, "edit")

            io.add_key_event(imgui.Key.escape, True)
            _run_frame()
            io.add_key_event(imgui.Key.escape, False)
            _run_frame()
            self.assertEqual(view._stage, "select")

            cfg.image_format = "jpg"
            _run_frame()

            from imgui_kit import TabControl, TabItem
            from app.ui.nav_icons import measure_icon_tabs, render_icon_tabs

            tc = TabControl(
                "##t_nav",
                [TabItem(k, k) for k in ("remote", "tester", "enhancer", "hotstrings", "ime", "launcher", "clipboard", "screenshot", "toml", "devices")],
                active_key="screenshot",
            )
            io.delta_time = 1 / 60
            imgui.new_frame()
            imgui.begin("##test_nav")
            w_nav = measure_icon_tabs(tc)
            self.assertGreater(w_nav, 250.0)
            self.assertLess(w_nav, 480.0)
            render_icon_tabs(tc, DARK_THEME)
            imgui.end()
            imgui.end_frame()
        finally:
            imgui.destroy_context(ctx)
            Path("imgui.ini").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
