"""Unit tests for the pure-Python key parsing and sticky-mode engine.

These tests do not touch the keyboard or install any hooks.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from keyboard_remapper import (  # noqa: E402
    Config,
    ConfigError,
    HookKey,
    KeyAction,
    RawKey,
    RemapEngine,
    parse_action,
    parse_key,
)

K1 = (
    r"\\?\HID#{00001124-0000-1000-8000-00805f9b34fb}"
    r"_VID&000205ac_PID&0255&Col01#8&2f4084ff&3&0000"
    r"#{884b96c3-56ef-11d1-bc8c-00a0c91405dd}"
)
K2 = (
    r"\\?\HID#VID_4842&PID_0001&MI_02&Col01#7&7b55c4f&0&0000"
    r"#{884b96c3-56ef-11d1-bc8c-00a0c91405dd}"
)


class FakeSender:
    def __init__(self) -> None:
        self.actions: list[KeyAction] = []

    def submit(self, action: KeyAction) -> None:
        self.actions.append(action)


def hook(vk: int, down: bool, injected: bool = False) -> HookKey:
    return HookKey(
        vk=vk,
        scan=0,
        flags=0x10 if injected else 0,
        down=down,
        extra=0,
    )


def raw(vk: int, down: bool, name: str) -> RawKey:
    return RawKey(vk=vk, scan=0, down=down, hdevice=1, name=name, extra=0)


class KeyParsingTests(unittest.TestCase):
    def test_digits_and_letters(self) -> None:
        self.assertEqual(parse_key("1"), 0x31)
        self.assertEqual(parse_key("a"), 0x41)
        self.assertEqual(parse_key("F14"), 0x7D)
        self.assertEqual(parse_key("num1"), 0x61)

    def test_ctrl_1(self) -> None:
        action = parse_action("ctrl+1")
        self.assertEqual(action.vk, 0x31)
        self.assertEqual(action.mods, (0xA2,))

    def test_win_h(self) -> None:
        action = parse_action("win+h")
        self.assertEqual(action.vk, 0x48)
        self.assertEqual(action.mods, (0x5B,))

    def test_plain_f14(self) -> None:
        action = parse_action("F14")
        self.assertEqual(action.vk, 0x7D)
        self.assertEqual(action.mods, ())

    def test_media_keys(self) -> None:
        self.assertEqual(parse_key("media_play_pause"), 0xB3)
        self.assertEqual(parse_key("volume_up"), 0xAF)
        self.assertEqual(parse_action("nexttrack").vk, 0xB0)
        self.assertEqual(parse_action("media_next").vk, 0xB0)

    def test_bad_modifier(self) -> None:
        with self.assertRaises(ConfigError):
            parse_action("hyper+1")


class ConfigTests(unittest.TestCase):
    def test_load(self) -> None:
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "remote_match": ["VID_4842&PID_0001"],
                        "mappings": {"1": "ctrl+1", "2": "F14"},
                    }
                ),
                encoding="utf-8",
            )
            cfg = Config.load(path)
        self.assertEqual(cfg.remote_match, ("VID_4842&PID_0001",))
        self.assertEqual(cfg.mappings[0x31].label, "ctrl+1")
        self.assertEqual(cfg.mappings[0x32].vk, 0x7D)


class StickyEngineTests(unittest.TestCase):
    def make_engine(self) -> tuple[RemapEngine, FakeSender]:
        cfg = Config(
            remote_match=("VID_4842&PID_0001",),
            mappings={0x31: parse_action("ctrl+1")},
            timeout=5.0,
            log_keys=False,
        )
        sender = FakeSender()
        return RemapEngine(cfg, sender), sender

    def test_first_remote_key_leaks_then_next_is_mapped(self) -> None:
        engine, sender = self.make_engine()

        # First K2 key is not yet known to be remote: it passes through.
        self.assertFalse(engine.on_key(hook(0x31, True)))
        engine.on_raw(raw(0x31, True, K2))

        # Next K2 1 is swallowed and queued.
        self.assertTrue(engine.on_key(hook(0x31, True)))
        self.assertEqual(len(sender.actions), 1)

        # Key repeat is swallowed but not sent twice.
        self.assertTrue(engine.on_key(hook(0x31, True)))
        self.assertEqual(len(sender.actions), 1)

        # Key-up passes so Raw Input can see the device.
        self.assertFalse(engine.on_key(hook(0x31, False)))
        engine.on_raw(raw(0x31, False, K2))

    def test_k1_key_returns_to_local_after_one_mistake(self) -> None:
        engine, sender = self.make_engine()

        engine.on_raw(raw(0x31, True, K2))
        self.assertTrue(engine.mode.is_remote())

        # K1 1 while remote: this one is wrongly remapped (expected).
        self.assertTrue(engine.on_key(hook(0x31, True)))
        self.assertEqual(len(sender.actions), 1)
        self.assertFalse(engine.on_key(hook(0x31, False)))

        # Its key-up is seen from K1, so the next K1 1 is local.
        engine.on_raw(raw(0x31, False, K1))
        self.assertFalse(engine.mode.is_remote())
        self.assertFalse(engine.on_key(hook(0x31, True)))
        self.assertEqual(len(sender.actions), 1)

    def test_unmapped_remote_key_passes(self) -> None:
        engine, sender = self.make_engine()
        engine.on_raw(raw(0x32, True, K2))
        self.assertTrue(engine.mode.is_remote())
        self.assertFalse(engine.on_key(hook(0x32, True)))
        self.assertEqual(sender.actions, [])

    def test_consumer_report_enters_remote_mode(self) -> None:
        engine, _ = self.make_engine()
        changed = engine.mode.note_consumer(K2, b"\x03\xcd\x00")
        self.assertEqual(changed, "remote")
        self.assertTrue(engine.mode.is_remote())

        # A release report (all zero payload) must not count.
        engine.mode.reset()
        self.assertIsNone(engine.mode.note_consumer(K2, b"\x03\x00\x00"))
        self.assertFalse(engine.mode.is_remote())

        # A report from K1 must not enter remote mode.
        self.assertIsNone(engine.mode.note_consumer(K1, b"\x03\xe9\x00"))

    def test_injected_media_vk_is_remapped_only_in_remote_mode(self) -> None:
        cfg = Config(
            remote_match=("VID_4842&PID_0001",),
            mappings={0xB3: parse_action("F14")},
            timeout=5.0,
            log_keys=False,
        )
        sender = FakeSender()
        engine = RemapEngine(cfg, sender)

        # Local: Windows' injected media VK passes through.
        self.assertFalse(engine.on_key(hook(0xB3, True, injected=True)))

        engine.mode.note_consumer(K2, b"\x03\xcd\x00")
        self.assertTrue(engine.on_key(hook(0xB3, True, injected=True)))
        self.assertEqual(sender.actions[0].vk, 0x7D)
        # Media key-up is swallowed too; no stray up reaches the application.
        self.assertTrue(engine.on_key(hook(0xB3, False, injected=True)))
        self.assertTrue(engine.mode.is_remote())

    def test_non_media_injected_key_is_ignored(self) -> None:
        engine, sender = self.make_engine()
        engine.mode.note_consumer(K2, b"\x03\xcd\x00")
        self.assertFalse(engine.on_key(hook(0x31, True, injected=True)))
        self.assertEqual(sender.actions, [])


if __name__ == "__main__":
    unittest.main()
