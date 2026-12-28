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
        from app.launcher.pinyin_match import fuzzy_pinyin_score

        eng = LauncherEngine(REPO_CONFIGS)
        for q in ("sb", "subiao", "shubiao", "mouse", "鼠标"):
            res = eng.search(f"s {q}")
            self.assertTrue(
                any("ms-settings:mousetouchpad" in r.subtitle for r in res),
                f"Expected mouse setting to match query {q!r}, got {[r.title for r in res[:5]]}",
            )
        # Cross-syllable fuzzy pinyin: wange matches both 网格 (wan+ge) and 网额 (wang+e) with high scores
        sc_grid = fuzzy_pinyin_score("wange", "推送仪表盘: 智能网格排版")
        sc_quota = fuzzy_pinyin_score("wange", "推送仪表盘: 智能网额统计")
        self.assertGreaterEqual(sc_grid, 60)
        self.assertGreaterEqual(sc_quota, 60)
        self.assertGreaterEqual(fuzzy_pinyin_score("wange", "网格"), 85)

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

    def test_favorite_actions_and_drilldown_ui(self) -> None:
        from imgui_bundle import ImVec2, imgui
        from imgui_kit import DARK_THEME, FontManager
        from app.launcher.config import FavoriteAction, FavoriteItem, LauncherGroup, load_favorites, save_favorites
        from app.launcher.provider import LauncherResult
        from app.ui.launcher_view import LauncherOverlayView

        # 1. FavoriteAction TOML round-trip
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "favorites.toml"
            fav = FavoriteItem(
                name="MyProject",
                command=td,
                group="dev",
                actions=[
                    FavoriteAction("用 VS Code 打开", 'code "{target}"', keywords="vscode"),
                    FavoriteAction("带参数运行", 'python "{target}\\run.py" {args}', ask_args=True, args_hint="--debug"),
                ],
            )
            save_favorites([LauncherGroup("dev", "开发", "dev", "cyan")], [fav], p)
            _grps, loaded = load_favorites(p)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(len(loaded[0].actions), 2)
            self.assertTrue(loaded[0].actions[1].ask_args)
            self.assertEqual(loaded[0].actions[1].args_hint, "--debug")

            # 2. Context actions ordering: custom favorite actions FIRST, no redundant Run/Open
            eng = LauncherEngine(REPO_CONFIGS)
            fav_res = LauncherResult("fav:0", fav.name, fav.command, "dev", "开发", "dev", "cyan", "favorite", 100, fav)
            acts = eng.get_item_actions(fav_res)
            self.assertEqual(acts[0].title, "用 VS Code 打开")
            self.assertEqual(acts[1].title, "带参数运行")
            self.assertFalse(any(a.title.startswith("运行") or a.title == "打开" for a in acts))

            # 3. Direct args supported for sys_cmd / executable win_setting
            sys_res = LauncherResult("syscmd:ping", "ping.exe", r"C:\Windows\System32\ping.exe", "app", "系统命令", "app", "teal", "sys_cmd", 115, r"C:\Windows\System32\ping.exe")
            self.assertTrue(eng.supports_direct_args(sys_res)[0])
            sys_acts = eng.get_item_actions(sys_res)
            self.assertTrue(any(a.kind == "run_admin" for a in sys_acts))
            self.assertTrue(any(a.kind == "open_dir" for a in sys_acts))

            # 4. Headless ImGui drill-down (/ -> direct args, Esc -> list, Ctrl+Enter -> actions)
            ctx = imgui.create_context()
            io = imgui.get_io()
            io.display_size = (900, 700)
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            try:
                fonts = FontManager()
                fonts.register_ui_variant("launcher_input", delta_px=3.0)
                fonts.load_fonts()
                view = LauncherOverlayView(
                    launcher=eng,
                    on_open_full_ui=lambda: None,
                    on_dismiss=lambda _r: None,
                    toast=lambda _m, _t: None,
                )
                view.query = "notepad"

                def _frame() -> None:
                    io.delta_time = 1 / 60
                    imgui.new_frame()
                    imgui.set_next_window_size(ImVec2(760, 560))
                    imgui.begin("##test_ld")
                    view.render(DARK_THEME, fonts)
                    imgui.end()
                    imgui.end_frame()

                _frame()
                # Press '/' on notepad.exe -> directly enters 'args' mode!
                io.add_key_event(imgui.Key.slash, True)
                _frame()
                io.add_key_event(imgui.Key.slash, False)
                _frame()
                self.assertEqual(view._drill_mode, "args")

                # Press Esc -> returns to 'list' preserving query 'notepad'
                io.add_key_event(imgui.Key.escape, True)
                _frame()
                io.add_key_event(imgui.Key.escape, False)
                _frame()
                self.assertEqual(view._drill_mode, "list")
                self.assertEqual(view.query, "notepad")

                # Press Ctrl+Enter -> enters 'actions' menu!
                io.add_key_event(imgui.Key.mod_ctrl, True)
                io.add_key_event(imgui.Key.enter, True)
                _frame()
                io.add_key_event(imgui.Key.enter, False)
                io.add_key_event(imgui.Key.mod_ctrl, False)
                _frame()
                self.assertEqual(view._drill_mode, "actions")
                self.assertTrue(len(view._drill_actions) >= 3)
            finally:
                imgui.destroy_context(ctx)
                Path("imgui.ini").unlink(missing_ok=True)

    def test_recursive_folder_drilldown(self) -> None:
        from imgui_bundle import ImVec2, imgui
        from imgui_kit import DARK_THEME, FontManager
        from app.launcher.config import FavoriteItem
        from app.launcher.provider import LauncherResult
        from app.ui.launcher_view import LauncherOverlayView

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".git").mkdir()
            sub = root / "sub_alpha"
            sub.mkdir()
            (root / ".env").write_text("KEY=1", encoding="utf-8")
            (root / "readme.md").write_text("hi", encoding="utf-8")
            (sub / "deep.txt").write_text("hello", encoding="utf-8")
            (sub / "tool.exe").write_bytes(b"MZ")

            eng = LauncherEngine(REPO_CONFIGS)
            fav = FavoriteItem(name="RootDir", command=str(root), group="folder")
            eng.favorites = [fav]
            fav_res = LauncherResult("fav:root", fav.name, fav.command, "folder", "文件夹", "folder", "amber", "favorite", 100, fav)

            # 1. Folder actions include dot-prefixed entries, dirs before files, and no redundant open_dir
            acts = eng.get_item_actions(fav_res)
            self.assertFalse(any(a.kind == "open_dir" for a in acts))
            fs_entries = [a for a in acts if a.kind in ("fs_dir", "fs_file")]
            self.assertEqual([a.title for a in fs_entries], [".git", "sub_alpha", ".env", "readme.md"])
            self.assertEqual([a.kind for a in fs_entries], ["fs_dir", "fs_dir", "fs_file", "fs_file"])

            # 2. Recursive ImGui stack: RootDir -> / -> sub_alpha -> / -> tool.exe -> / (args) -> Esc x3
            ctx = imgui.create_context()
            io = imgui.get_io()
            io.display_size = (900, 700)
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            try:
                fonts = FontManager()
                fonts.register_ui_variant("launcher_input", delta_px=3.0)
                fonts.load_fonts()
                view = LauncherOverlayView(
                    launcher=eng,
                    on_open_full_ui=lambda: None,
                    on_dismiss=lambda _r: None,
                    toast=lambda _m, _t: None,
                )
                view.query = "RootDir"

                def _frame() -> None:
                    io.delta_time = 1 / 60
                    imgui.new_frame()
                    imgui.set_next_window_size(ImVec2(760, 560))
                    imgui.begin("##test_rec_folder")
                    view.render(DARK_THEME, fonts)
                    imgui.end()
                    imgui.end_frame()

                _frame()
                # Level 1: '/' on folder enters folder browser (actions + children)
                io.add_key_event(imgui.Key.slash, True)
                _frame()
                io.add_key_event(imgui.Key.slash, False)
                _frame()
                self.assertEqual(len(view._drill_stack), 1)
                self.assertEqual(view._drill_mode, "actions")

                # Filter to 'sub_alpha' and press '/' -> Level 2
                view._drill_stack[-1].filter_text = "sub_alpha"
                _frame()
                io.add_key_event(imgui.Key.slash, True)
                _frame()
                io.add_key_event(imgui.Key.slash, False)
                _frame()
                self.assertEqual(len(view._drill_stack), 2)
                self.assertEqual(view._drill_stack[-1].item.title, "sub_alpha")
                sub_names = [a.title for a in view._drill_actions if a.kind == "fs_file"]
                self.assertEqual(sub_names, ["deep.txt", "tool.exe"])

                # Filter to 'tool.exe' and press '/' -> Level 3 direct args mode!
                view._drill_stack[-1].filter_text = "tool.exe"
                _frame()
                io.add_key_event(imgui.Key.slash, True)
                _frame()
                io.add_key_event(imgui.Key.slash, False)
                _frame()
                self.assertEqual(len(view._drill_stack), 3)
                self.assertEqual(view._drill_mode, "args")
                self.assertIn("sub_alpha", view._format_breadcrumb())

                # Esc pops back to Level 2 -> Level 1 (filter preserved!) -> List
                for expected_depth in (2, 1, 0):
                    io.add_key_event(imgui.Key.escape, True)
                    _frame()
                    io.add_key_event(imgui.Key.escape, False)
                    _frame()
                    self.assertEqual(len(view._drill_stack), expected_depth)
                    if expected_depth == 1:
                        self.assertEqual(view._drill_stack[-1].filter_text, "sub_alpha")
                self.assertEqual(view._drill_mode, "list")
                self.assertEqual(view.query, "RootDir")
            finally:
                imgui.destroy_context(ctx)
                Path("imgui.ini").unlink(missing_ok=True)

    def test_external_commands_discovery_overrides_ipc_and_ui(self) -> None:
        import json
        import os
        import socket
        import threading
        from imgui_bundle import ImVec2, imgui
        from imgui_kit import DARK_THEME, FontManager
        from app.launcher.config import (
            ExternalCommandsOverrides,
            load_external_command_overrides,
            save_external_command_overrides,
        )
        from app.ui.launcher_view import LauncherOverlayView
        from app.ui.tab_launcher import LauncherSettingsTab

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg_dir = root / "registry"
            reg_dir.mkdir()
            ov_path = root / "external_commands.toml"

            # 1. Start a tiny loopback TCP server simulating an online imgui-kit app
            received: list[dict] = []
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(2)
            port = srv.getsockname()[1]

            def _serve_once() -> None:
                try:
                    conn, _ = srv.accept()
                    with conn:
                        data = conn.recv(4096).decode("utf-8").strip()
                        req = json.loads(data)
                        received.append(req)
                        resp = json.dumps({"ok": True, "message": f"ran {req['command_id']} focus={req['focus']} args={req['args']}"}) + "\n"
                        conn.sendall(resp.encode("utf-8"))
                finally:
                    srv.close()

            th = threading.Thread(target=_serve_once, daemon=True)
            th.start()

            manifest = {
                "schema_version": 1,
                "app_id": "ai_onnx_gui",
                "app_name": "AI ONNX Studio",
                "launch_argv": ["python", "main.py"],
                "cwd": str(root),
                "ipc": {"host": "127.0.0.1", "port": port, "pid": os.getpid(), "token": "tok123"},
                "commands": [
                    {
                        "id": "model.tts",
                        "title": "语音合成 · Kokoro TTS",
                        "category": "AI 模型",
                        "keywords": "tts speech 语音",
                        "ask_args": False,
                        "args_hint": "输入文本或留空读剪贴板",
                        "accepts_args": True,
                    },
                    {
                        "id": "model.ocr",
                        "title": "文字识别 · OCR",
                        "category": "AI 模型",
                        "keywords": "ocr",
                        "accepts_args": True,
                    },
                ],
            }
            (reg_dir / "ai_onnx_gui.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            # 2. Override persistence (only non-default entries written; reset deletes file)
            ov = ExternalCommandsOverrides()
            ov.set_command("ai_onnx_gui", "model.tts", focus=False)
            ov.set_command("ai_onnx_gui", "model.ocr", enabled=False)
            save_external_command_overrides(ov, ov_path)
            self.assertTrue(ov_path.exists())
            ov2 = load_external_command_overrides(ov_path)
            self.assertTrue(ov2.get_command("ai_onnx_gui", "model.tts").enabled)
            self.assertFalse(ov2.get_command("ai_onnx_gui", "model.tts").focus)
            self.assertFalse(ov2.get_command("ai_onnx_gui", "model.ocr").enabled)

            # 3. LauncherEngine discovery, 'a ' prefix search, disabled filter, and silent+args IPC
            eng = LauncherEngine(REPO_CONFIGS)
            eng.external_registry_dir = reg_dir
            eng.external_overrides_path = ov_path
            eng.external_overrides = ov2
            eng.refresh_external_apps()
            self.assertEqual(len(eng.external_apps), 1)
            self.assertTrue(eng.external_apps[0].is_online)

            res_a = eng.search("a ")
            self.assertEqual(len(res_a), 1)  # model.ocr is disabled
            self.assertEqual(res_a[0].kind, "external_cmd")
            self.assertEqual(res_a[0].title, "语音合成 · Kokoro TTS")
            self.assertIn("静默", res_a[0].subtitle)
            self.assertTrue(eng.supports_direct_args(res_a[0])[0])

            # Cross-field multi-token search (app_name + title/pinyin)
            res_multi = eng.search("ai kokoro tts")
            self.assertTrue(any(r.id == "ext:ai_onnx_gui:model.tts" for r in res_multi))
            res_multi_py = eng.search("ai yuyin")
            self.assertTrue(any(r.id == "ext:ai_onnx_gui:model.tts" for r in res_multi_py))
            res_miss = eng.search("ai kokoro nonexistentxyz")
            self.assertFalse(any(r.id == "ext:ai_onnx_gui:model.tts" for r in res_miss))

            done_ev = threading.Event()
            done_res: list[tuple[bool, str]] = []
            eng.execute_with_args(
                res_a[0],
                "hello world",
                on_done=lambda ok, msg: (done_res.append((ok, msg)), done_ev.set()),
            )
            self.assertTrue(done_ev.wait(3.0))
            self.assertTrue(done_res[0][0])
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0]["command_id"], "model.tts")
            self.assertEqual(received[0]["args"], "hello world")
            self.assertFalse(received[0]["focus"])
            self.assertEqual(received[0]["token"], "tok123")

            # 4. Headless ImGui render smoke test for external commands settings sub-tab
            ctx = imgui.create_context()
            io = imgui.get_io()
            io.display_size = (1000, 700)
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            try:
                fonts = FontManager()
                fonts.register_ui_variant("launcher_input", delta_px=3.0)
                fonts.load_fonts()
                tab = LauncherSettingsTab(
                    launcher=eng,
                    on_hotkey_changed=lambda: None,
                    on_open_launcher_now=lambda: None,
                    toast=lambda _m, _t: None,
                )
                tab.sub_tabs.select("ext")
                io.delta_time = 1 / 60
                imgui.new_frame()
                imgui.set_next_window_size(ImVec2(920, 620))
                imgui.begin("##test_ext_tab")
                tab.render(DARK_THEME)
                imgui.end()
                imgui.end_frame()
            finally:
                imgui.destroy_context(ctx)
                Path("imgui.ini").unlink(missing_ok=True)

    def test_external_arg_choices_clipboard_and_dynamic_playlist(self) -> None:
        import json
        import os
        import socket
        import threading
        from imgui_bundle import ImVec2, imgui
        from imgui_kit import DARK_THEME, FontManager
        from app.clipboard.store import HistoryEntry
        from app.ui.launcher_view import LauncherOverlayView

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg_dir = root / "registry"
            reg_dir.mkdir()

            # Simulate a live music player IPC server supporting op="choices" and op="execute"
            received_exec: list[dict] = []
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(4)
            port = srv.getsockname()[1]

            def _serve() -> None:
                try:
                    for _ in range(2):
                        conn, _ = srv.accept()
                        with conn:
                            raw = conn.recv(4096).decode("utf-8").strip()
                            req = json.loads(raw)
                            if req.get("op") == "choices":
                                resp = {
                                    "ok": True,
                                    "choices": [
                                        {"value": "D:\\Music\\yequ.flac", "title": "夜曲", "subtitle": "周杰伦", "badge": ".flac"},
                                        {"value": "D:\\Music\\qingtian.mp3", "title": "晴天", "subtitle": "周杰伦", "badge": ".mp3"},
                                    ],
                                }
                            else:
                                received_exec.append(req)
                                resp = {"ok": True, "message": f"playing {req.get('args')}"}
                            conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                finally:
                    srv.close()

            threading.Thread(target=_serve, daemon=True).start()

            manifest = {
                "schema_version": 1,
                "app_id": "demo_apps",
                "app_name": "Demo Suite",
                "launch_argv": ["python", "demo.py"],
                "cwd": str(root),
                "ipc": {"host": "127.0.0.1", "port": port, "pid": os.getpid(), "token": "tok_c"},
                "commands": [
                    {
                        "id": "ai.tts",
                        "title": "语音合成 TTS",
                        "category": "AI",
                        "accepts_args": True,
                        "args_source": "clipboard",
                        "allow_custom_args": True,
                    },
                    {
                        "id": "music.play",
                        "title": "切换播放歌曲",
                        "category": "音乐",
                        "accepts_args": True,
                        "args_source": "dynamic",
                        "allow_custom_args": False,
                    },
                ],
            }
            (reg_dir / "demo_apps.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            eng = LauncherEngine(REPO_CONFIGS)
            eng.external_registry_dir = reg_dir
            eng.clipboard_provider = lambda _n: [
                HistoryEntry(1, "text", "h1", "你好世界，这是测试语音文本", source_app="notepad.exe", pinned=True),
                HistoryEntry(2, "image", "h2", "[Image]", image_path=r"C:\tmp\shot.png", image_w=800, image_h=600),
                HistoryEntry(3, "files", "h3", "demo.wav", files=(r"C:\tmp\demo.wav",)),
            ]
            eng.refresh_external_apps()

            # 1. Clipboard choices for ai.tts
            app0 = eng.external_apps[0]
            tts_cmd = app0.find_command("ai.tts")
            assert tts_cmd is not None
            src_kind, clip_choices, allow_custom = eng.get_external_arg_choices(app0, tts_cmd)
            self.assertEqual(src_kind, "clipboard")
            self.assertTrue(allow_custom)
            self.assertEqual(len(clip_choices), 3)
            self.assertEqual(clip_choices[0].value, "你好世界，这是测试语音文本")
            self.assertEqual(clip_choices[1].value, r"C:\tmp\shot.png")
            self.assertEqual(clip_choices[2].value, r"C:\tmp\demo.wav")

            # 2. Headless ImGui '/' on music.play -> live dynamic playlist -> filter 'yequ' -> Enter!
            ctx = imgui.create_context()
            io = imgui.get_io()
            io.display_size = (900, 700)
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            try:
                fonts = FontManager()
                fonts.register_ui_variant("launcher_input", delta_px=3.0)
                fonts.load_fonts()
                done_ev = threading.Event()
                view = LauncherOverlayView(
                    launcher=eng,
                    on_open_full_ui=lambda: None,
                    on_dismiss=lambda _r: None,
                    toast=lambda _m, _t: done_ev.set() if "playing" in _m else None,
                )
                view.query = "a 切换播放歌曲"

                def _frame() -> None:
                    io.delta_time = 1 / 60
                    imgui.new_frame()
                    imgui.set_next_window_size(ImVec2(760, 560))
                    imgui.begin("##test_arg_choices")
                    view.render(DARK_THEME, fonts)
                    imgui.end()
                    imgui.end_frame()

                _frame()
                io.add_key_event(imgui.Key.slash, True)
                _frame()
                io.add_key_event(imgui.Key.slash, False)
                _frame()

                self.assertEqual(view._drill_mode, "args")
                self.assertEqual(view._drill_stack[-1].choices_source, "dynamic_live")
                self.assertEqual(len(view._drill_stack[-1].choices), 2)

                # Filter playlist with pinyin 'yequ' -> selects '夜曲' -> press Enter
                view._drill_stack[-1].args_text = "yequ"
                _frame()
                io.add_key_event(imgui.Key.enter, True)
                _frame()
                io.add_key_event(imgui.Key.enter, False)
                _frame()

                self.assertTrue(done_ev.wait(3.0))
                self.assertEqual(len(received_exec), 1)
                self.assertEqual(received_exec[0]["command_id"], "music.play")
                self.assertEqual(received_exec[0]["args"], "D:\\Music\\yequ.flac")

                # 3. Render clipboard image thumbnail + right-side larger preview panel
                class _FakeTex:
                    tex_id = 42
                    width = 640
                    height = 480

                    def destroy(self) -> None:
                        pass

                view.reset_for_open(None)
                view._img_thumb_cache[r"C:\tmp\shot.png"] = _FakeTex()  # type: ignore[assignment]
                view.query = "a 语音合成"
                _frame()
                io.add_key_event(imgui.Key.slash, True)
                _frame()
                io.add_key_event(imgui.Key.slash, False)
                _frame()
                self.assertEqual(view._drill_stack[-1].choices_source, "clipboard")
                # Move selection to the image entry (index 1) -> renders thumbnail + right preview pane
                view._drill_stack[-1].selected_idx = 1
                _frame()
                view.destroy()
            finally:
                imgui.destroy_context(ctx)
                Path("imgui.ini").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
