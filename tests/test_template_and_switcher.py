"""Unit tests for dynamic template variables and Launcher Window Switcher."""

from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from app.core.template_vars import expand_template_vars
from app.launcher.provider import LauncherEngine
from app.launcher.window_switcher import OpenWindowInfo, list_open_windows, read_astur_window_map

REPO_CONFIGS = Path(__file__).resolve().parent.parent / "configs"


class TestTemplateVars(unittest.TestCase):
    def test_date_time_weekday_clipboard_uuid_and_preserve_rich_tokens(self) -> None:
        fixed = dt.datetime(2026, 12, 27, 9, 5, 42)  # Sunday
        clip_calls = 0

        def _fake_clip() -> str:
            nonlocal clip_calls
            clip_calls += 1
            return "hello-clip"

        # 1. Lazy clipboard: should NOT be called if {clipboard} is absent
        res_no_clip = expand_template_vars(
            "# 会议纪要 {date} ({weekday} / {weekday_en}) {time:%H:%M}",
            now=fixed,
            clipboard_getter=_fake_clip,
        )
        self.assertEqual(res_no_clip, "# 会议纪要 2026-12-27 (周日 / Sun) 09:05")
        self.assertEqual(clip_calls, 0)

        # 2. Custom formats + {clipboard} + {datetime}
        res = expand_template_vars(
            "{date:%Y/%m/%d} {time} | {datetime} | ```{clipboard}```",
            now=fixed,
            clipboard_getter=_fake_clip,
        )
        self.assertEqual(res, "2026/12/27 09:05:42 | 2026-12-27 09:05 | ```hello-clip```")
        self.assertEqual(clip_calls, 1)

        # 3. Preserve hotstring cursor tokens and unknown placeholders
        rich = expand_template_vars(
            'print("{date} "){left 2}{enter}{unknown_var}',
            now=fixed,
            clipboard_getter=_fake_clip,
        )
        self.assertEqual(rich, 'print("2026-12-27 "){left 2}{enter}{unknown_var}')

        # 4. UUID4 format
        u = expand_template_vars("id={uuid}", now=fixed)
        self.assertRegex(u, r"^id=[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


class TestWindowSwitcher(unittest.TestCase):
    def test_window_prefix_and_fuzzy_pinyin_search(self) -> None:
        eng = LauncherEngine(REPO_CONFIGS)
        eng.open_windows = [
            OpenWindowInfo(101, 1001, "main.py - Visual Studio Code", "Code.exe", r"C:\Code.exe", False),
            OpenWindowInfo(102, 1002, "微信 - 文件传输助手", "WeChat.exe", r"C:\WeChat.exe", True),
            OpenWindowInfo(103, 1003, "Double Commander 1.2", "doublecmd.exe", r"C:\dc.exe", False),
        ]

        # 1. `w ` lists all open windows in Z-order
        all_w = eng.search("w ")
        self.assertEqual([r.kind for r in all_w], ["window", "window", "window"])
        self.assertEqual([r.payload.hwnd for r in all_w], [101, 102, 103])
        self.assertIn("最小化", all_w[1].subtitle)

        # 2. Pinyin search with `w weixin`
        wx = eng.search("w weixin")
        self.assertTrue(wx)
        self.assertEqual(wx[0].payload.hwnd, 102)

        # 3. Mixed search without prefix finds open window
        mixed = eng.search("文件传输")
        self.assertTrue(any(r.kind == "window" and r.payload.hwnd == 102 for r in mixed))

    def test_enum_windows_smoke(self) -> None:
        wins = list_open_windows()
        self.assertIsInstance(wins, list)

    def test_read_astur_window_map(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "window-state.lst"
            p.write_text(
                "67138 21356 0 0 0 0 0 0 0 0 Chrome_WidgetWin_1\n"
                "1705038 18808 0 2 0 0 0 0 0 0 TTOTAL_CMD\n",
                encoding="utf-8",
            )
            m = read_astur_window_map(p)
            self.assertEqual(m[67138], (21356, 1))
            self.assertEqual(m[1705038], (18808, 3))


if __name__ == "__main__":
    unittest.main()
