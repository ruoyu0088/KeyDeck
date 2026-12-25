"""Unit tests for main-keyboard enhancements, hotstrings, and enhancements TOML config."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.enhancements_config import (  # noqa: E402
    EnhancementsConfig,
    load_enhancements_toml,
    save_enhancements_toml,
)
from app.core.keymap import HookKey, KeyAction, WindowInfo  # noqa: E402
from app.core.main_kb_enhancer import LLKHF_EXTENDED, MainKeyboardEnhancer  # noqa: E402


class RecordingSender:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    def submit(self, action: KeyAction) -> None:
        self.events.append(("chord", action.label))

    def submit_text(self, text: str) -> None:
        self.events.append(("text", text))

    def submit_rich(self, template: str) -> None:
        self.events.append(("rich", template))

    def submit_backspaces(self, count: int) -> None:
        self.events.append(("bs", count))

    def submit_scancode(self, scan: int, mods: tuple[int, ...] = ()) -> None:
        self.events.append(("scan", scan, mods))

    def submit_sleep_ms(self, ms: int) -> None:
        self.events.append(("sleep", ms))

    def submit_mouse_dblclick(self) -> None:
        self.events.append(("dblclick",))

    def submit_fn(self, fn) -> None:
        fn()
        self.events.append(("fn",))

    def submit_launch(self, cmdline: str) -> None:
        self.events.append(("launch", cmdline))


def hk(vk: int, down: bool, *, ext: bool = False, scan: int = 0) -> HookKey:
    return HookKey(vk=vk, scan=scan, flags=LLKHF_EXTENDED if ext else 0, down=down, extra=0)


class EnhancementsConfigTests(unittest.TestCase):
    def test_toml_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "enhancements.toml"
            cfg = EnhancementsConfig()
            self.assertFalse(cfg.japanese_layout_enabled)  # Default OFF
            cfg.j_macro_enabled = False
            cfg.ime.transparency = 180
            save_enhancements_toml(cfg, p)
            loaded = load_enhancements_toml(p)
            self.assertFalse(loaded.j_macro_enabled)
            self.assertFalse(loaded.japanese_layout_enabled)
            self.assertEqual(loaded.ime.transparency, 180)
            self.assertEqual(len(loaded.hotstrings), len(cfg.hotstrings))


class MainKeyboardEnhancerTests(unittest.TestCase):
    def _make(self, fg: WindowInfo | None = None):
        cfg = EnhancementsConfig()
        sender = RecordingSender()
        held: set[int] = set()
        toggled = {"ime": 0, "layouts": []}
        win_box = {"fg": fg or WindowInfo(1, "Editor", "Win", 1, "notepad.exe")}
        enh = MainKeyboardEnhancer(
            cfg,
            sender,
            foreground_provider=lambda: win_box["fg"],
            vk_down_provider=lambda vk: vk in held,
            layout_getter=lambda: 0x0409,
            layout_switcher=lambda lid: toggled["layouts"].append(lid) or True,
            on_toggle_ime_indicator=lambda: toggled.__setitem__("ime", toggled["ime"] + 1),
        )
        return cfg, sender, held, toggled, win_box, enh

    def test_f13_layer_and_short_tap(self) -> None:
        _, sender, _, toggled, _, enh = self._make()
        # F13 + i -> up
        self.assertTrue(enh.on_hook_key(hk(0x7C, True), is_remote=False, now=1.0))
        self.assertTrue(enh.on_hook_key(hk(ord("I"), True), is_remote=False, now=1.05))
        self.assertTrue(enh.on_hook_key(hk(ord("I"), False), is_remote=False, now=1.08))
        self.assertTrue(enh.on_hook_key(hk(0x7C, False), is_remote=False, now=1.10))
        self.assertEqual(sender.events, [("chord", "up")])
        self.assertEqual(toggled["ime"], 0)

        # Standalone F13 short tap -> toggle IME
        self.assertTrue(enh.on_hook_key(hk(0x7C, True), is_remote=False, now=2.0))
        self.assertTrue(enh.on_hook_key(hk(0x7C, False), is_remote=False, now=2.1))
        self.assertEqual(toggled["ime"], 1)

    def test_j_tap_and_hold_macros(self) -> None:
        _, sender, _, toggled, _, enh = self._make()
        # Tap j -> emits VK 'j' (works with Chinese/Japanese IME)
        self.assertTrue(enh.on_hook_key(hk(ord("J"), True), is_remote=False, now=1.0))
        self.assertTrue(enh.on_hook_key(hk(ord("J"), False), is_remote=False, now=1.08))
        self.assertEqual(sender.events, [("chord", "j")])

        # Hold j + r -> (){left}, j + 1 -> layout 0804, j + a -> VK 'j' then VK 'a'
        sender.events.clear()
        enh.on_hook_key(hk(ord("J"), True), is_remote=False, now=2.0)
        enh.on_hook_key(hk(ord("R"), True), is_remote=False, now=2.05)
        enh.on_hook_key(hk(ord("1"), True), is_remote=False, now=2.08)
        enh.on_hook_key(hk(ord("A"), True), is_remote=False, now=2.10)
        enh.on_hook_key(hk(ord("J"), False), is_remote=False, now=2.15)
        self.assertIn(("rich", "(){left}"), sender.events)
        self.assertIn(("chord", "j"), sender.events)
        self.assertIn(("chord", "a"), sender.events)
        self.assertEqual(toggled["layouts"], ["0804"])

    def test_hotstrings_expansion(self) -> None:
        _, sender, _, _, _, enh = self._make()
        # Type ";pl" + Space
        for vk in (0xBA, ord("P"), ord("L")):
            self.assertFalse(enh.on_hook_key(hk(vk, True), is_remote=False))
            self.assertFalse(enh.on_hook_key(hk(vk, False), is_remote=False))
        self.assertTrue(enh.on_hook_key(hk(0x20, True), is_remote=False))
        self.assertEqual(sender.events, [("bs", 3), ("rich", "import polars as pl")])

    def test_vscode_mbutton_and_japanese_layout_toggle(self) -> None:
        vs_fg = WindowInfo(1, "app.py - VS Code", "Win", 1, "Code.exe")
        np_fg = WindowInfo(2, "notes.txt", "Win", 2, "notepad.exe")
        cfg, sender, held, _, win_box, enh = self._make(vs_fg)
        self.assertTrue(enh.needs_mouse_hook(vs_fg))
        self.assertFalse(enh.needs_mouse_hook(np_fg))
        self.assertTrue(enh.on_mouse_mbutton(True))
        self.assertEqual(sender.events, [("dblclick",), ("chord", "ctrl+shift+f"), ("chord", "enter")])

        # Japanese layout OFF by default: Shift+2 passes through
        sender.events.clear()
        held.add(0xA0)
        self.assertFalse(enh.on_hook_key(hk(ord("2"), True), is_remote=False))

        # Turn ON Japanese layout: Shift+2 -> '@'
        cfg.japanese_layout_enabled = True
        self.assertTrue(enh.on_hook_key(hk(ord("2"), True), is_remote=False))
        self.assertEqual(sender.events, [("text", "@")])

    def test_chord_sequence_releases_unwanted_held_modifiers(self) -> None:
        from app.core.win32_input import _build_chord_sequence

        # Simulate Shift+Space -> End while LShift (0xA0) is physically held
        seq = _build_chord_sequence(KeyAction(0x23, (), "end"), is_down_fn=lambda vk: vk == 0xA0)
        self.assertEqual(
            seq,
            [(0xA0, True), (0x23, False), (0x23, True), (0xA0, False)],
        )

        # Simulate Ctrl+Space -> Enter while LCtrl (0xA2) is physically held
        seq2 = _build_chord_sequence(KeyAction(0x0D, (), "enter"), is_down_fn=lambda vk: vk == 0xA2)
        self.assertEqual(
            seq2,
            [(0xA2, True), (0x0D, False), (0x0D, True), (0xA2, False)],
        )

    def test_show_window_and_launch_actions(self) -> None:
        from app.core.enhancements_config import LayerBinding
        from app.core.keymap import AppAction, parse_action

        # Remote / keymap syntax
        a1 = parse_action("app:show_window")
        self.assertIsInstance(a1, AppAction)
        assert isinstance(a1, AppAction)
        self.assertEqual(a1.kind, "show_window")

        a2 = parse_action('app:launch:"C:\\Tools\\app.exe" --mode fast')
        self.assertIsInstance(a2, AppAction)
        assert isinstance(a2, AppAction)
        self.assertEqual(a2.kind, "launch")
        self.assertEqual(a2.arg, '"C:\\Tools\\app.exe" --mode fast')

        # Main-keyboard enhancer layer bindings
        cfg, sender, held, _, _, enh = self._make()
        shown = [0]
        enh.on_show_window = lambda: shown.__setitem__(0, shown[0] + 1)
        cfg.layer_bindings.append(LayerBinding("f13", "w", "show_window", ""))
        cfg.layer_bindings.append(LayerBinding("f13", "e", "launch", "notepad.exe test.txt"))
        enh.update_config(cfg)

        enh.on_hook_key(hk(0x7C, True), is_remote=False)
        self.assertTrue(enh.on_hook_key(hk(ord("W"), True), is_remote=False))
        self.assertTrue(enh.on_hook_key(hk(ord("E"), True), is_remote=False))
        enh.on_hook_key(hk(0x7C, False), is_remote=False)

        self.assertEqual(shown[0], 1)
        self.assertIn(("launch", "notepad.exe test.txt"), sender.events)


if __name__ == "__main__":
    unittest.main()
