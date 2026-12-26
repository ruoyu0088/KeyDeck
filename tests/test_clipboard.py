"""Unit tests for KeyDeck Ditto-like Clipboard Manager."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.clipboard.config import (
    ClipGroup,
    ClipItem,
    ClipboardConfig,
    ClipboardStyleConfig,
    load_clipboard_config,
    load_clips,
    save_clipboard_config,
    save_clips,
)
from app.clipboard.engine import ClipboardEngine, extract_body_lines, format_relative_time
from app.clipboard.store import ClipboardStore
from app.clipboard.win32_clip import encode_rgba_to_png


class TestClipboardTomlAndStore(unittest.TestCase):
    def test_config_and_clips_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg_p = t / "clipboard.toml"
            cfg = ClipboardConfig(
                enabled=True,
                hotkey="alt+v",
                dock="left",
                width=520,
                height_percent=95,
                auto_hide_on_blur=False,
                max_history=300,
                merge_separator=" | ",
                font_size=16,
                exclude_processes=["keepass.exe"],
                style=ClipboardStyleConfig(
                    body_max_lines=4,
                    body_wrap=False,
                    body_font_size=15,
                    body_line_spacing=3,
                    body_color="#E5E7EB",
                    meta_font_size=11,
                    meta_color="#94A3B8",
                    meta_separator=" | ",
                    meta_fields=["source", "kind", "chars", "lines"],
                    clip_group_badge=True,
                    tooltip_max_chars=3000,
                ),
            )
            save_clipboard_config(cfg, cfg_p)
            loaded = load_clipboard_config(cfg_p)
            self.assertEqual(loaded.dock, "left")
            self.assertEqual(loaded.width, 520)
            self.assertEqual(loaded.height_percent, 95)
            self.assertEqual(loaded.merge_separator, " | ")
            self.assertEqual(loaded.exclude_processes, ["keepass.exe"])
            self.assertEqual(loaded.style.body_max_lines, 4)
            self.assertFalse(loaded.style.body_wrap)
            self.assertEqual(loaded.style.body_font_size, 15)
            self.assertEqual(loaded.style.body_color, "#E5E7EB")
            self.assertEqual(loaded.style.meta_color, "#94A3B8")
            self.assertEqual(loaded.style.meta_separator, " | ")
            self.assertEqual(loaded.style.meta_fields, ["source", "kind", "chars", "lines"])
            self.assertTrue(loaded.style.clip_group_badge)
            self.assertEqual(loaded.style.tooltip_max_chars, 3000)

            clips_p = t / "clips.toml"
            grps = [ClipGroup("sql", "SQL 模板", "dev", "cyan")]
            items = [ClipItem("查询用户", "SELECT * FROM users;\nLIMIT 10;", "sql", "select user", True)]
            save_clips(grps, items, clips_p)
            lg, li = load_clips(clips_p)
            self.assertEqual(len(lg), 1)
            self.assertEqual(lg[0].name, "SQL 模板")
            self.assertEqual(len(li), 1)
            self.assertIn("SELECT * FROM users;", li[0].content)

    def test_sqlite_store_text_rich_files_image_and_pin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ClipboardStore(Path(tmp) / "clipboard.db")
            try:
                id1 = store.add_text("hello world", source_app="notepad.exe")
                id2 = store.add_text("hello world", source_app="code.exe")  # dedup
                self.assertEqual(id1, id2)

                id_rich = store.add_text(
                    "Bold Text",
                    html_bytes=b"<b>Bold Text</b>",
                    rtf_bytes=b"{\\rtf1\\b Bold Text}",
                    source_app="chrome.exe",
                )
                self.assertGreater(id_rich, 0)

                id_files = store.add_files([r"C:\a.txt", r"C:\b.txt"], source_app="doublecmd.exe")
                self.assertGreater(id_files, 0)

                png = encode_rgba_to_png(b"\xff\x00\x00\xff" * 4, 2, 2)
                id_img = store.add_image(png, 2, 2, source_app="snippingtool.exe")
                self.assertGreater(id_img, 0)

                entries = store.list_recent(20)
                self.assertEqual(len(entries), 4)
                kinds = {e.kind for e in entries}
                self.assertEqual(kinds, {"text", "rich", "files", "image"})

                self.assertTrue(store.toggle_pin(id1))
                cleared = store.clear_unpinned()
                self.assertEqual(cleared, 3)
                self.assertEqual(store.count(), 1)
            finally:
                store.close()


class TestClipboardEngineSearch(unittest.TestCase):
    def test_unified_search_and_semicolon_groups(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg_dir = t / "configs"
            data_dir = t / "data"
            eng = ClipboardEngine(cfg_dir, data_dir)
            try:
                eng.groups = [
                    ClipGroup("common", "常用文本", "tools", "accent"),
                    ClipGroup("code", "代码片段", "dev", "cyan"),
                ]
                eng.clips = [
                    ClipItem("常用邮箱", "user@example.com", "common", "email"),
                    ClipItem("Polars 读取", "pl.read_csv('data.csv')", "code", "csv"),
                ]
                eng.save_clips()
                eng.store.add_text("最近复制的邮箱备份 test@example.com", source_app="chrome.exe")

                # 1. Unified search matches BOTH TOML clip and SQLite history (with pinyin!)
                res = eng.search("youxiang")
                sources = {r.source for r in res}
                self.assertIn("clip", sources)
                self.assertIn("history", sources)

                # 2. ";" prefix lists groups & supports pinyin filtering
                grps_all = eng.search(";")
                self.assertEqual(len(grps_all), 2)
                self.assertTrue(all(r.source == "group_dir" for r in grps_all))

                grps_dm = eng.search(";dm")
                self.assertEqual(len(grps_dm), 1)
                self.assertEqual(grps_dm[0].payload.id, "code")

                # 3. ";group keyword" jumps directly into that group's clips
                direct = eng.search(";code polars")
                self.assertEqual(len(direct), 1)
                self.assertEqual(direct[0].title, "Polars 读取")

                # 3b. Entering a group while filter_kind == "groups" (after Tab) MUST show its clips
                in_grp = eng.search("", filter_kind="groups", active_group_id="code")
                self.assertEqual(len(in_grp), 1)
                self.assertEqual(in_grp[0].title, "Polars 读取")

                # 4. Shift+Enter plain_text_for_item on files yields full paths joined by \n
                eng.store.add_files([r"C:\dir\one.txt", r"C:\dir\two.txt"], source_app="doublecmd.exe")
                file_items = eng.search("", filter_kind="files")
                self.assertEqual(len(file_items), 1)
                self.assertEqual(
                    eng.plain_text_for_item(file_items[0]),
                    "C:\\dir\\one.txt\nC:\\dir\\two.txt",
                )

                # 5. extract_body_lines skips leading blank lines & leading whitespace
                lines, total = extract_body_lines("\n\n   \n    first line\n        indented\n    third\n\n", max_lines=3)
                self.assertEqual(total, 3)
                self.assertEqual(lines, ["first line", "    indented", "third"])

                # 6. format_relative_time basic formatting
                self.assertEqual(format_relative_time(1000.0, now=1020.0), "刚刚")
                self.assertEqual(format_relative_time(1000.0, now=1300.0), "5分钟前")

                # 7. Unified ClipSearchResult metadata: group clips use group name as source_label
                all_items = eng.search("")
                clip_res = next(r for r in all_items if r.source == "clip" and r.clip_title == "常用邮箱")
                self.assertEqual(clip_res.source_label, "常用文本")
                self.assertEqual(clip_res.body_lines, ["user@example.com"])
                hist_res = next(r for r in all_items if r.source == "history" and r.kind == "text")
                self.assertEqual(hist_res.source_label, "chrome.exe")
            finally:
                eng.stop()


if __name__ == "__main__":
    unittest.main()
