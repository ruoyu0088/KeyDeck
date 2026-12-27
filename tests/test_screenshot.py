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
from app.screenshot.ocr import clean_ocr_text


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

    def test_compose_regions_and_save(self) -> None:
        img = Image.new("RGB", (300, 200), (10, 20, 30))
        r1 = (10, 10, 110, 60)   # 100x50
        r2 = (150, 100, 270, 140)  # 120x40

        bbox = compose_selected_regions(img, [r1, r2], mode="bbox")
        self.assertEqual(bbox.size, (260, 130))

        sv = compose_selected_regions(img, [r1, r2], mode="stitch_v", gap_px=10)
        self.assertEqual(sv.size, (120, 100))

        sh = compose_selected_regions(img, [r1, r2], mode="stitch_h", gap_px=10)
        self.assertEqual(sh.size, (230, 50))

        with tempfile.TemporaryDirectory() as td:
            cfg = ScreenshotConfig(save_dir=td, filename_template="shot_{date}.png", image_format="png")
            p1 = save_screenshot_image(bbox, cfg)
            p2 = save_screenshot_image(bbox, cfg)
            self.assertTrue(p1.exists())
            self.assertTrue(p2.exists())
            self.assertNotEqual(p1, p2)

    def test_clean_ocr_text(self) -> None:
        self.assertEqual(clean_ocr_text("你 好 世 界 Hello World\n第 二 行"), "你好世界 Hello World\n第二行")


if __name__ == "__main__":
    unittest.main()
