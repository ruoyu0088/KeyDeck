"""Unit tests for Keyboard Studio core modules (keymap, TOML config, remapper, debouncer)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.debouncer import DebouncerEngine  # noqa: E402
from app.core.keymap import (  # noqa: E402
    ConfigError,
    HookKey,
    KeyAction,
    MacroAction,
    NoAction,
    RawKey,
    SelfAction,
    WindowInfo,
    consumer_usage,
    parse_action,
    parse_key,
)
from app.core.remapper import CompiledProfile, RemapEngine  # noqa: E402
from app.core.toml_config import (  # noqa: E402
    AppConfig,
    create_default_profile,
    import_legacy_json,
    load_app_config,
    load_profile_toml,
    parse_profile_toml_text,
    save_app_config,
    save_profile_toml,
    serialize_profile_toml,
)

K1 = r"\\?\HID#VID_05AC&PID_0255&Col01#8&2f4084ff&3&0000"
K2 = r"\\?\HID#VID_4842&PID_0001&MI_02&Col01#7&7b55c4f&0&0000"
K2_CONSUMER = r"\\?\HID#VID_4842&PID_0001&MI_02&Col02#7&7b55c4f&0&0000"


class FakeSender:
    def __init__(self) -> None:
        self.actions: list[KeyAction] = []

    def submit(self, action: KeyAction) -> None:
        self.actions.append(action)


def hook(vk: int, down: bool, injected: bool = False) -> HookKey:
    return HookKey(vk=vk, scan=0, flags=0x10 if injected else 0, down=down, extra=0)


def raw(vk: int, down: bool, name: str) -> RawKey:
    return RawKey(vk=vk, scan=0, down=down, hdevice=1, name=name, extra=0)


class KeymapTests(unittest.TestCase):
    def test_parse_keys_and_actions(self) -> None:
        self.assertEqual(parse_key("1"), 0x31)
        self.assertEqual(parse_key("media_next"), 0xB0)
        self.assertIsInstance(parse_action("self"), SelfAction)
        self.assertIsInstance(parse_action("none"), NoAction)
        act = parse_action("ctrl+shift+3")
        self.assertIsInstance(act, KeyAction)
        assert isinstance(act, KeyAction)
        self.assertEqual(act.vk, 0x33)
        self.assertEqual(len(act.mods), 2)

    def test_parse_macro_action(self) -> None:
        macro = parse_action(["ctrl+/", "win+h"])
        self.assertIsInstance(macro, MacroAction)
        assert isinstance(macro, MacroAction)
        self.assertEqual(len(macro.steps), 2)
        self.assertEqual(macro.steps[0].vk, 0xBF)
        self.assertEqual(macro.steps[1].vk, ord("H"))

    def test_invalid_action_raises(self) -> None:
        with self.assertRaises(ConfigError):
            parse_action("hyper+1")
        with self.assertRaises(ConfigError):
            parse_action(["self", "win+h"])

    def test_consumer_usage_decode(self) -> None:
        self.assertEqual(consumer_usage(bytes([0x03, 0x41, 0x00])), 0x41)
        self.assertEqual(consumer_usage(bytes([0x03, 0xCF, 0x00])), 0xCF)


class TomlConfigTests(unittest.TestCase):
    def test_roundtrip_default_profile(self) -> None:
        prof = create_default_profile()
        text = serialize_profile_toml(prof)
        parsed = parse_profile_toml_text(text)
        self.assertEqual(parsed.name, prof.name)
        self.assertEqual(parsed.remote_match, prof.remote_match)
        self.assertEqual(parsed.consumer_mappings, prof.consumer_mappings)
        self.assertEqual(len(parsed.window_rules), len(prof.window_rules))
        self.assertEqual(parsed.window_rules[0].consumer_mappings["voice"], ["ctrl+/", "win+h"])

    def test_save_and_load_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p_path = Path(td) / "test.toml"
            a_path = Path(td) / "app.toml"
            prof = create_default_profile(p_path)
            save_profile_toml(prof, p_path)
            loaded = load_profile_toml(p_path)
            self.assertEqual(loaded.name, prof.name)

            cfg = AppConfig(active_profile="test.toml", remapper_enabled=False, debouncer_threshold_ms=65)
            save_app_config(cfg, a_path)
            loaded_cfg = load_app_config(a_path)
            self.assertEqual(loaded_cfg.active_profile, "test.toml")
            self.assertFalse(loaded_cfg.remapper_enabled)
            self.assertEqual(loaded_cfg.debouncer_threshold_ms, 65)

    def test_import_legacy_json(self) -> None:
        legacy_json = ROOT / "legacy" / "config.json"
        if legacy_json.exists():
            prof = import_legacy_json(legacy_json)
            self.assertIn("VID_4842&PID_0001", prof.remote_match)
            self.assertEqual(prof.mappings["1"], "ctrl+1")
            self.assertEqual(prof.consumer_mappings["ok"], "enter")


class RemapperWindowRuleTests(unittest.TestCase):
    def test_deepseek_window_rule_and_fallback(self) -> None:
        prof = create_default_profile()
        compiled = CompiledProfile.compile(prof)
        sender = FakeSender()
        fg_state = {"win": WindowInfo(1, "DeepSeek - Google Chrome", "Chrome_WidgetWin_1", 100, "chrome.exe")}
        engine = RemapEngine(compiled, sender, foreground_provider=lambda: fg_state["win"])

        # Enter remote mode via K2 key
        engine.on_raw(raw(0x24, True, K2))
        self.assertTrue(engine.mode.is_remote())

        # media_next in DeepSeek -> ctrl+enter
        swallowed = engine.on_key(hook(0xB0, True, injected=True))
        self.assertTrue(swallowed)
        self.assertEqual(len(sender.actions), 1)
        self.assertEqual(sender.actions[0].label, "ctrl+enter")
        self.assertTrue(engine.on_key(hook(0xB0, False, injected=True)))

        # voice consumer button in DeepSeek -> ["ctrl+/", "win+h"]
        sender.actions.clear()
        engine.on_consumer(K2_CONSUMER, bytes([0x03, 0xCF, 0x00]))
        engine.on_consumer(K2_CONSUMER, bytes([0x03, 0x00, 0x00]))
        self.assertEqual([a.label for a in sender.actions], ["ctrl+/", "win+h"])

        # Switch foreground to Notepad -> media_next is blocked (global none), voice -> win+h
        fg_state["win"] = WindowInfo(2, "Untitled - Notepad", "Notepad", 101, "notepad.exe")
        sender.actions.clear()
        self.assertTrue(engine.on_key(hook(0xB0, True, injected=True)))
        self.assertEqual(sender.actions, [])
        engine.on_consumer(K2_CONSUMER, bytes([0x03, 0xCF, 0x00]))
        self.assertEqual([a.label for a in sender.actions], ["win+h"])

        # Press key on K1 -> switches back to local
        engine.on_raw(raw(0x31, True, K1))
        self.assertFalse(engine.mode.is_remote())


class DebouncerMainKeyboardOnlyTests(unittest.TestCase):
    def test_chatter_suppressed_only_on_main_keyboard(self) -> None:
        hits: list[tuple[str, float, bool]] = []
        deb = DebouncerEngine(
            threshold_ms=50,
            suppress_enabled=True,
            on_chatter=lambda kid, lbl, dt, inc: hits.append((kid, dt, inc)),
        )

        # Remote mode: fast double press must NOT be intercepted or counted
        self.assertFalse(deb.on_hook_key(hook(0x41, True), is_remote=True, now=1.000))
        self.assertFalse(deb.on_hook_key(hook(0x41, False), is_remote=True, now=1.010))
        self.assertFalse(deb.on_hook_key(hook(0x41, True), is_remote=True, now=1.020))
        self.assertEqual(hits, [])
        self.assertEqual(deb.keys["a"].press_total, 0)

        # Local main keyboard: normal press + release + fast chatter (15ms < 50ms)
        self.assertFalse(deb.on_hook_key(hook(0x41, True), is_remote=False, now=2.000))
        self.assertFalse(deb.on_hook_key(hook(0x41, False), is_remote=False, now=2.040))
        self.assertTrue(deb.on_hook_key(hook(0x41, True), is_remote=False, now=2.055))
        self.assertTrue(deb.on_hook_key(hook(0x41, False), is_remote=False, now=2.070))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][0], "a")
        self.assertTrue(hits[0][2])
        self.assertEqual(deb.keys["a"].count, 1)
        self.assertEqual(deb.keys["a"].press_total, 1)
        self.assertAlmostEqual(deb.keys["a"].min_dt_ms or 0.0, 15.0, places=1)
        self.assertEqual(len(deb.snapshot_intervals()), 1)
        top = deb.snapshot_top_risk_keys()
        self.assertEqual(top[0][0], "A")
        self.assertEqual(top[0][1], 1)

    def test_unmapped_key_logged_once_per_press(self) -> None:
        unmapped: list[tuple[int, str]] = []
        deb = DebouncerEngine(
            on_unmapped_key=lambda evt, name: unmapped.append((evt.vk, name)),
        )
        # F13 (0x7C) is not on the 87-key TKL layout
        self.assertFalse(deb.on_hook_key(hook(0x7C, True), is_remote=False))
        # Repeat while held should not spam
        self.assertFalse(deb.on_hook_key(hook(0x7C, True), is_remote=False))
        self.assertFalse(deb.on_hook_key(hook(0x7C, False), is_remote=False))
        self.assertEqual(unmapped, [(0x7C, "f13")])
        self.assertIn("f13", deb.last_status)


if __name__ == "__main__":
    unittest.main()
