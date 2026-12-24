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
    KeyContext,
    NoAction,
    PythonAction,
    RawKey,
    RemapEngine,
    SelfAction,
    WindowInfo,
    coerce_handler_result,
    consumer_usage,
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


class PythonHandlerTests(unittest.TestCase):
    def make_engine(
        self,
        func,
        window: WindowInfo | None = None,
    ) -> tuple[RemapEngine, FakeSender]:
        cfg = Config(
            remote_match=("VID_4842&PID_0001",),
            mappings={0x31: PythonAction(func=func, label="test")},
            timeout=5.0,
            log_keys=False,
        )
        sender = FakeSender()
        engine = RemapEngine(
            cfg,
            sender,
            foreground_provider=lambda: window
            or WindowInfo(1, "Terminal", "ConsoleWindowClass", 1, "cmd.exe"),
        )
        engine.mode.note_consumer(K2, b"\x03\xcd\x00")
        return engine, sender

    def test_none_and_self_actions(self) -> None:
        self.assertIsInstance(parse_action("none"), NoAction)
        self.assertIsInstance(parse_action("self"), SelfAction)
        self.assertIsInstance(parse_action("block"), NoAction)
        self.assertIsInstance(parse_action("pass"), SelfAction)

    def test_appkey_and_page_aliases(self) -> None:
        self.assertEqual(parse_key("AppKey"), 0x5D)
        self.assertEqual(parse_key("apps"), 0x5D)
        self.assertEqual(parse_key("PageUp"), 0x21)
        self.assertEqual(parse_key("page_up"), 0x21)
        self.assertEqual(parse_key("Browser_Home"), 0xAC)

    def test_default_and_media_fallbacks(self) -> None:
        cfg = Config(
            remote_match=("VID_4842&PID_0001",),
            mappings={0x31: parse_action("self")},
            default_action=parse_action("F14"),
            media_action=parse_action("none"),
        )
        self.assertIsInstance(cfg.action_for(0x32), KeyAction)
        self.assertEqual(cfg.action_for(0x32).vk, 0x7D)
        self.assertIsInstance(cfg.action_for(0xAD), NoAction)

    def test_handler_uses_foreground_window(self) -> None:
        def handler(ctx: KeyContext) -> str:
            if "notepad" in ctx.foreground.title.casefold():
                return "ctrl+1"
            return "self"

        engine, sender = self.make_engine(
            handler,
            WindowInfo(7, "Untitled - Notepad", "Notepad", 42, "notepad.exe"),
        )
        self.assertTrue(engine.on_key(hook(0x31, True)))
        self.assertEqual(len(sender.actions), 1)
        self.assertEqual(sender.actions[0].label, "ctrl+1")
        self.assertFalse(engine.on_key(hook(0x31, False)))

    def test_handler_self_passes_through(self) -> None:
        engine, sender = self.make_engine(lambda ctx: "self")
        self.assertFalse(engine.on_key(hook(0x31, True)))
        self.assertEqual(sender.actions, [])
        self.assertFalse(engine.on_key(hook(0x31, False)))

    def test_handler_none_blocks_without_sending(self) -> None:
        engine, sender = self.make_engine(lambda ctx: None)
        self.assertTrue(engine.on_key(hook(0x31, True)))
        self.assertEqual(sender.actions, [])
        self.assertIn(0x31, engine.blocked_down)

    def test_handler_returns_sequence(self) -> None:
        engine, sender = self.make_engine(lambda ctx: ["ctrl+c", "alt+tab"])
        self.assertTrue(engine.on_key(hook(0x31, True)))
        self.assertEqual([a.label for a in sender.actions], ["ctrl+c", "alt+tab"])

    def test_handler_failure_fails_open(self) -> None:
        def broken(ctx: KeyContext) -> str:
            raise RuntimeError("boom")

        engine, sender = self.make_engine(broken)
        self.assertFalse(engine.on_key(hook(0x31, True)))
        self.assertEqual(sender.actions, [])
        self.assertNotIn(0x31, engine.blocked_down)

    def test_coerce_handler_result(self) -> None:
        self.assertEqual(coerce_handler_result(None), [])
        self.assertEqual(coerce_handler_result(""), [])
        self.assertIsInstance(coerce_handler_result("self")[0], SelfAction)
        self.assertEqual(
            [a.label for a in coerce_handler_result(["F14", "none"])],
            ["F14", "none"],
        )
        with self.assertRaises(ConfigError):
            coerce_handler_result(123)
        with self.assertRaises(ConfigError):
            coerce_handler_result("py:handlers.smart")

    def test_allkeys_config_loads(self) -> None:
        project = Path(__file__).resolve().parents[1]
        cfg = Config.load(project / "config.allkeys.json")
        self.assertIsInstance(cfg.mappings[0x31], SelfAction)
        self.assertIsInstance(cfg.default_action, SelfAction)
        self.assertIsInstance(cfg.action_for(0x41), SelfAction)
        self.assertIsInstance(cfg.media_action, NoAction)
        self.assertIsInstance(cfg.action_for(0xAE), NoAction)

        py_cfg = Config.load(project / "config.python.json")
        self.assertIsInstance(py_cfg.default_action, PythonAction)
        self.assertIsInstance(py_cfg.action_for(0x41), PythonAction)

    def test_deepseek_media_handler(self) -> None:
        project = Path(__file__).resolve().parents[1]
        cfg = Config.load(project / "config.allkeys.json")
        next_action = cfg.action_for(0xB0)
        volume_action = cfg.action_for(0xAF)
        self.assertIsInstance(next_action, PythonAction)
        self.assertIsInstance(volume_action, PythonAction)

        def ctx(name: str, vk: int, process: str, title: str) -> KeyContext:
            return KeyContext(
                vk=vk,
                name=name,
                scan=0,
                device=K2,
                remote=True,
                foreground=WindowInfo(1, title, "Chrome_WidgetWin_1", 7, process),
            )

        # Both accepted title forms, all three supported browsers.
        self.assertEqual(
            next_action.func(  # type: ignore[union-attr]
                ctx("media_next", 0xB0, "chrome.exe", "DeepSeek - Google Chrome")
            ),
            "ctrl+enter",
        )
        self.assertEqual(
            volume_action.func(  # type: ignore[union-attr]
                ctx("volume_up", 0xAF, "msedge.exe", "Chat - DeepSeek")
            ),
            "ctrl+alt+p",
        )
        self.assertEqual(
            next_action.func(  # type: ignore[union-attr]
                ctx("media_next", 0xB0, "brave.exe", "DeepSeek - Brave")
            ),
            "ctrl+enter",
        )

        # Wrong browser, wrong title, and wrong media key must all stay silent.
        self.assertEqual(
            next_action.func(  # type: ignore[union-attr]
                ctx("media_next", 0xB0, "firefox.exe", "DeepSeek - Firefox")
            ),
            "none",
        )
        self.assertEqual(
            volume_action.func(  # type: ignore[union-attr]
                ctx("volume_up", 0xAF, "chrome.exe", "DeepSeek")
            ),
            "none",
        )
        self.assertEqual(
            volume_action.func(  # type: ignore[union-attr]
                ctx("media_prev", 0xB1, "chrome.exe", "DeepSeek - Google Chrome")
            ),
            "none",
        )

    def test_consumer_ok_mapping(self) -> None:
        project = Path(__file__).resolve().parents[1]
        cfg = Config.load(project / "config.allkeys.json")
        action = cfg.action_for_consumer(0x41)
        self.assertIsInstance(action, KeyAction)
        self.assertEqual(action.label, "enter")  # type: ignore[union-attr]

        sender = FakeSender()
        engine = RemapEngine(
            cfg,
            sender,  # type: ignore[arg-type]
            foreground_provider=lambda: WindowInfo(
                1, "DeepSeek - Google Chrome", "Chrome_WidgetWin_1", 7, "chrome.exe"
            ),
        )
        self.assertEqual(consumer_usage(bytes.fromhex("03 41 00")), 0x41)
        self.assertEqual(consumer_usage(bytes.fromhex("03 00 00")), 0)

        # K1 also has consumer collections; the same usage must not fire from it.
        engine.on_consumer(K1, bytes.fromhex("03 41 00"))
        self.assertEqual(sender.actions, [])

        # One OK press: one Enter.  A repeated held report must not auto-repeat;
        # the all-zero release report re-arms the button.
        engine.on_consumer(K2, bytes.fromhex("03 41 00"))
        self.assertEqual([a.label for a in sender.actions], ["enter"])
        engine.on_consumer(K2, bytes.fromhex("03 41 00"))
        self.assertEqual([a.label for a in sender.actions], ["enter"])
        engine.on_consumer(K2, bytes.fromhex("03 00 00"))
        engine.on_consumer(K2, bytes.fromhex("03 41 00"))
        self.assertEqual([a.label for a in sender.actions], ["enter", "enter"])

    def test_consumer_voice_mapping(self) -> None:
        project = Path(__file__).resolve().parents[1]
        for name in ("config.json", "config.python.json", "config.allkeys.json"):
            cfg = Config.load(project / name)
            action = cfg.action_for_consumer(0xCF)
            self.assertIsInstance(action, KeyAction)
            self.assertEqual(action.label, "win+h")  # type: ignore[union-attr]

        cfg = Config.load(project / "config.allkeys.json")
        sender = FakeSender()
        engine = RemapEngine(cfg, sender)  # type: ignore[arg-type]
        self.assertEqual(consumer_usage(bytes.fromhex("03 cf 00")), 0xCF)

        # A K1 consumer report with the same usage must not fire.
        engine.on_consumer(K1, bytes.fromhex("03 cf 00"))
        self.assertEqual(sender.actions, [])

        # One Voice press sends one Win+H; repeat/held and release behave like OK.
        engine.on_consumer(K2, bytes.fromhex("03 cf 00"))
        self.assertEqual([a.label for a in sender.actions], ["win+h"])
        engine.on_consumer(K2, bytes.fromhex("03 cf 00"))
        self.assertEqual([a.label for a in sender.actions], ["win+h"])
        engine.on_consumer(K2, bytes.fromhex("03 00 00"))
        engine.on_consumer(K2, bytes.fromhex("03 cf 00"))
        self.assertEqual([a.label for a in sender.actions], ["win+h", "win+h"])

    def test_actual_smart_handler(self) -> None:
        project = Path(__file__).resolve().parents[1]
        cfg = Config.load(project / "config.python.json")
        action = cfg.mappings[0x31]
        self.assertIsInstance(action, PythonAction)
        ctx = KeyContext(
            vk=0x31,
            name="1",
            scan=0,
            device=K2,
            remote=True,
            foreground=WindowInfo(
                7, "Untitled - Notepad", "Notepad", 42, "notepad.exe"
            ),
        )
        self.assertEqual(action.func(ctx), "ctrl+1")  # type: ignore[union-attr]
        ctx_other = KeyContext(
            vk=0x31,
            name="1",
            scan=0,
            device=K2,
            remote=True,
            foreground=WindowInfo(
                8, "Terminal", "ConsoleWindowClass", 43, "cmd.exe"
            ),
        )
        self.assertEqual(action.func(ctx_other), "self")  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()
