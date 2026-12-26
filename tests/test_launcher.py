"""Unit tests for KeyDeck Quick Launcher & merged Flow Commander."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.core.keymap import WindowInfo
from app.launcher.calculator import evaluate_expression
from app.launcher.config import (
    FavoriteItem,
    LauncherConfig,
    LauncherGroup,
    ScanDirSpec,
    WinSettingItem,
    load_favorites,
    load_launcher_config,
    load_win_settings,
    save_favorites,
    save_launcher_config,
    save_win_settings,
)
from app.launcher.provider import LauncherEngine


REPO_CONFIGS = Path(__file__).resolve().parent.parent / "configs"


class TestCalculator(unittest.TestCase):
    def test_basic_arithmetic(self) -> None:
        res = evaluate_expression("128 * 3.5")
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res[0], "448")

        res2 = evaluate_expression("(2 + 3) ** 2")
        self.assertIsNotNone(res2)
        assert res2 is not None
        self.assertEqual(res2[0], "25")

    def test_math_functions_and_bases(self) -> None:
        res = evaluate_expression("sqrt(144)")
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res[0], "12")

        res_hex = evaluate_expression("hex(255)")
        self.assertIsNotNone(res_hex)
        assert res_hex is not None
        self.assertEqual(res_hex[0], "0xff")

    def test_plain_words_and_unsafe_code_rejected(self) -> None:
        self.assertIsNone(evaluate_expression(""))
        self.assertIsNone(evaluate_expression("notepad"))
        self.assertIsNone(evaluate_expression("12345"))
        self.assertIsNone(evaluate_expression("__import__('os').system('echo hi')"))
        self.assertIsNone(evaluate_expression("().__class__"))


class TestLauncherTomlRoundTrip(unittest.TestCase):
    def test_launcher_config_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "launcher.toml"
            cfg = LauncherConfig(
                enabled=True,
                hotkey="f13",
                commander_prefix="cmd",
                mix_commander_without_prefix=True,
                auto_hide_on_blur=False,
                max_results=42,
                extensions=[".exe", ".lnk"],
                exclude_keywords=["uninstall"],
                scan_dirs=[ScanDirSpec(r"C:\Tools", 3, True)],
            )
            save_launcher_config(cfg, p)
            loaded = load_launcher_config(p)
            self.assertEqual(loaded.hotkey, "f13")
            self.assertEqual(loaded.commander_prefix, "cmd")
            self.assertTrue(loaded.mix_commander_without_prefix)
            self.assertFalse(loaded.auto_hide_on_blur)
            self.assertEqual(loaded.max_results, 42)
            self.assertEqual(len(loaded.scan_dirs), 1)
            self.assertEqual(loaded.scan_dirs[0].path, r"C:\Tools")

    def test_favorites_and_win_settings_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "favorites.toml"
            groups = [LauncherGroup("dev", "开发相关", "dev", "cyan")]
            items = [
                FavoriteItem("Open Workspace", r"C:\workspace", "dev", "工作目录", "ws code", True)
            ]
            save_favorites(groups, items, fp)
            lg, li = load_favorites(fp)
            self.assertEqual(len(lg), 1)
            self.assertEqual(lg[0].id, "dev")
            self.assertEqual(len(li), 1)
            self.assertEqual(li[0].name, "Open Workspace")

            wp = Path(tmp) / "win_settings.toml"
            ws = [WinSettingItem("蓝牙与设备", "ms-settings:bluetooth", "bt bluetooth", True)]
            save_win_settings(ws, wp)
            lws = load_win_settings(wp)
            self.assertEqual(len(lws), 1)
            self.assertEqual(lws[0].command, "ms-settings:bluetooth")


class TestProductionLauncherEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = LauncherEngine(REPO_CONFIGS)

    def test_repo_configs_loaded(self) -> None:
        self.assertGreaterEqual(len(self.engine.groups), 5)
        self.assertGreaterEqual(len(self.engine.win_settings), 25)
        self.assertGreater(self.engine.commander.rule_count, 0)
        self.assertGreater(self.engine.commander.command_count, 0)
        self.assertIsNone(self.engine.commander.last_error)

    def test_search_calculator(self) -> None:
        res = self.engine.search("128 * 3.5")
        self.assertTrue(res)
        self.assertEqual(res[0].kind, "calc")
        self.assertEqual(res[0].title, "448")

    def test_search_favorites_and_category_filter(self) -> None:
        eng = LauncherEngine(REPO_CONFIGS)
        eng.favorites = [
            FavoriteItem("pixi-demo", "pixi run lab", group="dev", subtitle="Dev Lab", keywords="python jupyter"),
            FavoriteItem("notepad-demo", "notepad.exe", group="tools", subtitle="Editor"),
        ]
        all_dev = eng.search("", category="dev")
        self.assertTrue(all_dev)
        self.assertTrue(all(r.group_id == "dev" for r in all_dev))

        matched = eng.search("pixi")
        self.assertTrue(any(r.kind == "favorite" for r in matched))

    def test_search_win_settings(self) -> None:
        res = self.engine.search("蓝牙")
        self.assertTrue(any(r.kind == "win_setting" for r in res))

    def test_search_merged_flowcommander(self) -> None:
        dc_win = WindowInfo(
            hwnd=12345,
            pid=100,
            title="Double Commander",
            process="doublecmd.exe",
            class_name="TTOTAL_CMD",
        )
        res = self.engine.search("c ", target_win=dc_win)
        self.assertGreaterEqual(len(res), 10)
        self.assertTrue(any(r.kind == "commander" for r in res))

        res_reload = self.engine.search("c reload", target_win=dc_win)
        self.assertTrue(res_reload)
        self.assertEqual(res_reload[0].kind, "commander_reload")

        rules = self.engine.commander.list_rules()
        self.assertGreaterEqual(len(rules), 3)


class TestLnkDescriptionAndSearch(unittest.TestCase):
    def test_read_lnk_description_unicode(self) -> None:
        import struct
        from app.launcher.scanner import _LNK_CLSID, read_lnk_description

        desc = "轻量级高性能代码编辑器"
        encoded = desc.encode("utf-16-le")
        # Header: 76 bytes, flags = HasIDList(1) | HasLinkInfo(2) | HasName(4) | IsUnicode(0x80)
        header = bytearray(76)
        struct.pack_into("<I", header, 0, 0x4C)
        header[4:20] = _LNK_CLSID
        struct.pack_into("<I", header, 0x14, 0x01 | 0x02 | 0x04 | 0x80)
        # IDList (2-byte size = 4, plus 4 dummy bytes)
        idlist = struct.pack("<H", 4) + b"\x00\x00\x00\x00"
        # LinkInfo (4-byte total size = 8, plus 4 dummy bytes)
        linkinfo = struct.pack("<I", 8) + b"\x00\x00\x00\x00"
        # StringData NAME_STRING (uint16 char count + utf-16-le bytes)
        name_str = struct.pack("<H", len(desc)) + encoded

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "MyApp.lnk"
            p.write_bytes(bytes(header) + idlist + linkinfo + name_str)
            self.assertEqual(read_lnk_description(p), desc)

            bad = Path(tmp) / "not_a_lnk.lnk"
            bad.write_bytes(b"hello world")
            self.assertEqual(read_lnk_description(bad), "")

    def test_search_matches_lnk_description(self) -> None:
        from app.launcher.scanner import ScannedProgram

        eng = LauncherEngine(REPO_CONFIGS)
        with eng.scanner._lock:
            eng.scanner._items = [
                ScannedProgram(
                    name="CodeRunner",
                    path=r"C:\StartMenu\CodeRunner.lnk",
                    ext=".lnk",
                    folder="Tools",
                    description="快速运行多语言代码片段",
                )
            ]
        res = eng.search("多语言代码", category="app")
        self.assertTrue(res)
        self.assertEqual(res[0].title, "CodeRunner")
        self.assertIn("快速运行多语言代码片段", res[0].subtitle)

    def test_flowlauncher_prefix_and_topmost(self) -> None:
        eng = LauncherEngine(REPO_CONFIGS)
        eng.favorites = [
            FavoriteItem("sample-tool", "notepad.exe", group="tools", subtitle="Sample"),
        ]
        dc_win = WindowInfo(
            hwnd=12345,
            pid=100,
            title="Double Commander",
            process="doublecmd.exe",
            class_name="TTOTAL_CMD",
        )
        # 1. Bare "c" (no space) must NOT lock into commander-only mode; returns mixed results
        bare_c = eng.search("c", target_win=dc_win)
        self.assertTrue(any(r.kind == "commander" for r in bare_c))
        self.assertTrue(any(r.kind != "commander" for r in bare_c))

        # 2. "c " / "s " / "p " / "f " (with space) lock into their respective big categories
        prefixed_c = eng.search("c ", target_win=dc_win)
        self.assertTrue(prefixed_c)
        self.assertTrue(all(r.kind in ("commander", "commander_reload") for r in prefixed_c))

        prefixed_s = eng.search("s 蓝牙", target_win=dc_win)
        self.assertTrue(prefixed_s)
        self.assertTrue(all(r.kind == "win_setting" for r in prefixed_s))

        prefixed_f = eng.search("f ", target_win=dc_win)
        self.assertTrue(prefixed_f)
        self.assertTrue(all(r.kind == "favorite" for r in prefixed_f))

        # 3. Topmost pinning ranks the pinned item #1 for that exact query
        self.assertGreaterEqual(len(bare_c), 2)
        target_item = bare_c[-1]
        with tempfile.TemporaryDirectory() as tmp:
            eng.topmost_path = Path(tmp) / "launcher_topmost.toml"
            eng.topmost = {}
            eng.set_topmost("c", target_item.id)
            pinned_res = eng.search("c", target_win=dc_win)
            self.assertEqual(pinned_res[0].id, target_item.id)
            self.assertTrue(pinned_res[0].is_topmost)

    def test_fuzzy_pinyin_and_bilingual_win_settings(self) -> None:
        eng = LauncherEngine(REPO_CONFIGS)
        for q in ("sb", "subiao", "shubiao", "mouse", "鼠标"):
            res = eng.search(f"s {q}")
            self.assertTrue(
                any("ms-settings:mousetouchpad" in r.subtitle for r in res),
                f"Expected mouse setting to match query {q!r}, got {[r.title for r in res[:5]]}",
            )

    def test_opener_rules_resolution(self) -> None:
        from app.launcher.config import OpenerRule
        from app.launcher.provider import resolve_opener_argv

        openers = [
            OpenerRule("dir_dc", "DC", ["dir"], r"C:\portable_apps\doublecmd\doublecmd.exe", "-C -T {path}", True),
            OpenerRule("text_ct", "CudaText", [".toml", ".conf"], r"C:\portable_apps\cudatext\cudatext.exe", "{path}", True),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            f_toml = tdir / "a.toml"
            f_conf = tdir / "b.conf"
            f_bat = tdir / "run.bat"
            f_toml.write_text("", encoding="utf-8")
            f_conf.write_text("", encoding="utf-8")
            f_bat.write_text("@echo off", encoding="utf-8")

            # Folder -> Double Commander
            argv_dir = resolve_opener_argv(str(tdir), openers)
            self.assertEqual(argv_dir, [r"C:\portable_apps\doublecmd\doublecmd.exe", "-C", "-T", str(tdir)])

            # .toml -> CudaText automatically
            argv_toml = resolve_opener_argv(str(f_toml), openers)
            self.assertEqual(argv_toml, [r"C:\portable_apps\cudatext\cudatext.exe", str(f_toml)])

            # Multi-file semicolon -> CudaText with both paths
            argv_multi = resolve_opener_argv(f"{f_toml}; {f_conf}", openers)
            self.assertEqual(argv_multi, [r"C:\portable_apps\cudatext\cudatext.exe", str(f_toml), str(f_conf)])

            # .bat auto -> None (executes normally, not opened in editor)
            self.assertIsNone(resolve_opener_argv(str(f_bat), openers))

            # .bat with explicit opener -> CudaText
            argv_bat_edit = resolve_opener_argv(str(f_bat), openers, explicit_opener="text_ct")
            self.assertEqual(argv_bat_edit, [r"C:\portable_apps\cudatext\cudatext.exe", str(f_bat)])

            # Explicit "system" bypasses openers
            self.assertIsNone(resolve_opener_argv(str(tdir), openers, explicit_opener="system"))


if __name__ == "__main__":
    unittest.main()
