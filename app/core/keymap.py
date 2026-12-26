"""Key-name parsing, action models, and G20S PRO remote button catalog."""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

# ---------------------------------------------------------------------------
# Virtual-key constants & tables
# ---------------------------------------------------------------------------

LLKHF_INJECTED = 0x10
MEDIA_VKS = frozenset(range(0xAD, 0xB8))

VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_RWIN = 0x5C

MODIFIER_VKS = frozenset({
    0x10, 0x11, 0x12,
    VK_LCONTROL, VK_RCONTROL,
    VK_LSHIFT, VK_RSHIFT,
    VK_LMENU, VK_RMENU,
    VK_LWIN, VK_RWIN,
})

MODIFIERS: dict[str, int] = {
    "ctrl": VK_LCONTROL,
    "control": VK_LCONTROL,
    "lctrl": VK_LCONTROL,
    "rctrl": VK_RCONTROL,
    "shift": VK_LSHIFT,
    "lshift": VK_LSHIFT,
    "rshift": VK_RSHIFT,
    "alt": VK_LMENU,
    "lalt": VK_LMENU,
    "ralt": VK_RMENU,
    "win": VK_LWIN,
    "lwin": VK_LWIN,
    "rwin": VK_RWIN,
    "cmd": VK_LWIN,
}

MOD_VK_TO_NAME: dict[int, str] = {
    0x11: "ctrl",
    VK_LCONTROL: "ctrl",
    VK_RCONTROL: "rctrl",
    0x10: "shift",
    VK_LSHIFT: "shift",
    VK_RSHIFT: "rshift",
    0x12: "alt",
    VK_LMENU: "alt",
    VK_RMENU: "ralt",
    VK_LWIN: "win",
    VK_RWIN: "rwin",
}

KEY_NAMES: dict[str, int] = {
    "backspace": 0x08,
    "back": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": VK_LSHIFT,
    "ctrl": VK_LCONTROL,
    "control": VK_LCONTROL,
    "alt": VK_LMENU,
    "menu": VK_LMENU,
    "pause": 0x13,
    "capslock": 0x14,
    "caps": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "page_up": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "page_down": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": VK_LWIN,
    "lwin": VK_LWIN,
    "rwin": VK_RWIN,
    "apps": 0x5D,
    "appkey": 0x5D,
    "applications": 0x5D,
    "contextmenu": 0x5D,
    "sleep": 0x5F,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "scroll": 0x91,
    "multiply": 0x6A,
    "add": 0x6B,
    "separator": 0x6C,
    "subtract": 0x6D,
    "decimal": 0x6E,
    "divide": 0x6F,
    "backtick": 0xC0,
    "grave": 0xC0,
    "semicolon": 0xBA,
    "equals": 0xBB,
    "comma": 0xBC,
    "minus": 0xBD,
    "period": 0xBE,
    "slash": 0xBF,
    "lbracket": 0xDB,
    "backslash": 0xDC,
    "rbracket": 0xDD,
    "quote": 0xDE,
}
for _c in "abcdefghijklmnopqrstuvwxyz":
    KEY_NAMES[_c] = ord(_c.upper())
for _d in "0123456789":
    KEY_NAMES[_d] = ord(_d)
for _i in range(1, 25):
    KEY_NAMES[f"f{_i}"] = 0x70 + _i - 1
for _i in range(10):
    KEY_NAMES[f"num{_i}"] = 0x60 + _i
    KEY_NAMES[f"numpad{_i}"] = 0x60 + _i

KEY_NAMES.update({
    "+": 0x6B,
    "-": 0x6D,
    "*": 0x6A,
    "/": 0xBF,
    ".": 0xBE,
    ",": 0xBC,
    ";": 0xBA,
    "=": 0xBB,
    "[": 0xDB,
    "\\": 0xDC,
    "]": 0xDD,
    "'": 0xDE,
    "`": 0xC0,
    "volume_mute": 0xAD,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volumedown": 0xAE,
    "voldown": 0xAE,
    "volume_up": 0xAF,
    "volumeup": 0xAF,
    "volup": 0xAF,
    "media_next": 0xB0,
    "nexttrack": 0xB0,
    "media_prev": 0xB1,
    "prevtrack": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
    "playpause": 0xB3,
    "media_play": 0xB3,
    "play": 0xB3,
    "launch_mail": 0xB4,
    "launch_media": 0xB5,
    "launch_app1": 0xB6,
    "launch_app2": 0xB7,
    "browser_back": 0xA6,
    "browser_forward": 0xA7,
    "browser_refresh": 0xA8,
    "browser_stop": 0xA9,
    "browser_search": 0xAA,
    "browser_favorites": 0xAB,
    "browser_home": 0xAC,
})

VK_TO_NAME: dict[int, str] = {}
for _name, _vk in KEY_NAMES.items():
    VK_TO_NAME.setdefault(_vk, _name)
VK_TO_NAME[0x5D] = "appkey"
VK_TO_NAME[0xBF] = "slash"
VK_TO_NAME[0xBE] = "period"
VK_TO_NAME[0xBC] = "comma"
VK_TO_NAME[0xBD] = "minus"
VK_TO_NAME[0xBB] = "equals"

CONSUMER_NAMES: dict[str, int] = {
    "ok": 0x41,
    "menu_pick": 0x41,
    "menupick": 0x41,
    "select": 0x41,
    "voice": 0xCF,
    "voice_command": 0xCF,
    "voicecommand": 0xCF,
}


class ConfigError(ValueError):
    """Raised when a key, action, or configuration file is invalid."""


def key_name(vk: int) -> str:
    return VK_TO_NAME.get(vk, f"0x{vk:02X}")


def parse_key(token: str) -> int:
    t = token.strip().lower()
    if not t:
        raise ConfigError("按键名称不能为空")
    if t in KEY_NAMES:
        return KEY_NAMES[t]
    if t.startswith("0x"):
        try:
            value = int(t, 16)
        except ValueError as exc:
            raise ConfigError(f"无效的十六进制键码: {token!r}") from exc
        if 0 < value <= 0xFE:
            return value
        raise ConfigError(f"键码超出范围: {token!r}")
    if len(t) == 1:
        return ord(t.upper())
    raise ConfigError(f"未知按键名称: {token!r}")


def parse_consumer_key(token: str) -> int:
    t = token.strip().lower()
    if not t:
        raise ConfigError("Consumer 按键名称不能为空")
    if t in CONSUMER_NAMES:
        return CONSUMER_NAMES[t]
    try:
        value = int(t, 16) if t.startswith("0x") else int(t, 10)
    except ValueError as exc:
        raise ConfigError(f"未知 Consumer 按键: {token!r}") from exc
    if 0 < value <= 0xFFFF:
        return value
    raise ConfigError(f"Consumer usage 超出范围: {token!r}")


def consumer_usage(data: bytes) -> int:
    """Decode a one-usage consumer HID report (e.g. ``03 41 00`` -> ``0x41``)."""
    if len(data) >= 3:
        return data[1] | (data[2] << 8)
    if len(data) == 2:
        return data[0] | (data[1] << 8)
    if len(data) == 1:
        return data[0]
    return 0


def consumer_usage_name(usage: int) -> str:
    return {0x41: "ok", 0xCF: "voice"}.get(usage, f"0x{usage:04X}")


def format_combo(mods: list[int] | tuple[int, ...], vk: int) -> str:
    parts = [MOD_VK_TO_NAME.get(m, key_name(m)) for m in mods]
    parts.append(key_name(vk))
    return "+".join(parts)


# ---------------------------------------------------------------------------
# Action models & parser
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class KeyAction:
    vk: int
    mods: tuple[int, ...]
    label: str


@dataclass(frozen=True)
class NoAction:
    """Swallow the physical key and send nothing."""

    label: str = "none"


@dataclass(frozen=True)
class SelfAction:
    """Let the physical key through unchanged."""

    label: str = "self"


@dataclass(frozen=True)
class MacroAction:
    """Send multiple KeyActions sequentially."""

    steps: tuple[KeyAction, ...]
    label: str


@dataclass(frozen=True)
class AppAction:
    """Built-in KeyDeck action: restore window or launch an external program."""

    kind: Literal["show_window", "launch"]
    arg: str
    label: str


@dataclass(frozen=True)
class PythonAction:
    """Call a user Python function to decide what to send for this key-down."""

    func: Callable[..., Any]
    label: str


Action = KeyAction | NoAction | SelfAction | MacroAction | AppAction | PythonAction
ActionSpec = str | list[str]


def _load_python_action(
    spec: str,
    base_dir: Path | list[Path] | tuple[Path, ...] | None,
    reload_module: bool = False,
) -> PythonAction:
    if not spec:
        raise ConfigError("py: 动作需要 module.function")
    if ":" in spec:
        module_name, func_name = spec.rsplit(":", 1)
    elif "." in spec:
        module_name, func_name = spec.rsplit(".", 1)
    else:
        raise ConfigError(f"无效的 Python 动作 {spec!r}，请使用 py:module.function")
    module_name = module_name.strip()
    func_name = func_name.strip()
    if not module_name or not func_name:
        raise ConfigError(f"无效的 Python 动作 {spec!r}")

    if base_dir is not None:
        dirs = [base_dir] if isinstance(base_dir, (Path, str)) else list(base_dir)
        for d in reversed(dirs):
            base = str(d)
            if base not in sys.path:
                sys.path.insert(0, base)
    importlib.invalidate_caches()
    try:
        if reload_module and module_name in sys.modules:
            module = importlib.reload(sys.modules[module_name])
        else:
            module = importlib.import_module(module_name)
    except Exception as exc:
        raise ConfigError(
            f"无法导入 Python 处理器模块 {module_name!r}: {type(exc).__name__}: {exc}"
        ) from exc
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ConfigError(f"找不到可调用的 Python 处理器: {module_name}.{func_name}")
    return PythonAction(func=func, label=f"py:{module_name}.{func_name}")


def _parse_single_action_str(
    spec: str,
    base_dir: Path | None = None,
    allow_python: bool = True,
    reload_module: bool = False,
) -> KeyAction | NoAction | SelfAction | AppAction | PythonAction:
    raw = spec.strip()
    if not raw:
        raise ConfigError("动作不能为空")
    low = raw.lower()
    if low in {"none", "block", "nothing", "null"}:
        return NoAction()
    if low in {"self", "same", "pass", "passthrough"}:
        return SelfAction()
    if low in {"app:show_window", "show_window"}:
        return AppAction(kind="show_window", arg="", label="恢复 KeyDeck 窗口")
    if low.startswith("app:launch:"):
        cmdline = raw[len("app:launch:") :].strip()
        if not cmdline:
            raise ConfigError("启动程序动作需要填写命令路径")
        return AppAction(kind="launch", arg=cmdline, label=f"启动: {cmdline}")
    if low.startswith("py:"):
        if not allow_python:
            raise ConfigError("宏步骤或 Python 返回值中不允许嵌套 py: 动作")
        return _load_python_action(raw[3:].strip(), base_dir, reload_module=reload_module)
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ConfigError(f"无效动作: {spec!r}")
    mods: list[int] = []
    for p in parts[:-1]:
        vk = MODIFIERS.get(p.lower())
        if vk is None:
            raise ConfigError(f"未知修饰键 {p!r}（在 {spec!r} 中），请使用 ctrl/shift/alt/win")
        if vk not in mods:
            mods.append(vk)
    key = parse_key(parts[-1])
    if key in mods:
        raise ConfigError(f"动作 {spec!r} 中主按键与修饰键重复")
    return KeyAction(vk=key, mods=tuple(mods), label=raw)


def parse_action(
    spec: ActionSpec,
    base_dir: Path | None = None,
    *,
    allow_python: bool = True,
    reload_module: bool = False,
) -> Action:
    """Parse a string action or list-of-strings macro action."""
    if isinstance(spec, (list, tuple)):
        if not spec:
            return NoAction()
        steps: list[KeyAction] = []
        for item in spec:
            if not isinstance(item, str):
                raise ConfigError(f"宏步骤必须为字符串: {item!r}")
            act = _parse_single_action_str(
                item, base_dir=base_dir, allow_python=False
            )
            if not isinstance(act, KeyAction):
                raise ConfigError(f"宏序列仅支持快捷键步骤，不支持 {item!r}")
            steps.append(act)
        if len(steps) == 1:
            return steps[0]
        return MacroAction(
            steps=tuple(steps),
            label=" -> ".join(s.label for s in steps),
        )
    if not isinstance(spec, str):
        raise ConfigError(f"动作类型无效: {type(spec).__name__}")
    return _parse_single_action_str(
        spec,
        base_dir=base_dir,
        allow_python=allow_python,
        reload_module=reload_module,
    )


def describe_action_spec(spec: ActionSpec | None) -> tuple[str, str]:
    """Return (kind, human_label) for UI badges and tables.

    kind is one of: ``'inherit'``, ``'self'``, ``'none'``, ``'key'``, ``'macro'``, ``'python'``.
    """
    if spec is None:
        return ("inherit", "跟随全局默认")
    if isinstance(spec, list):
        if not spec:
            return ("none", "屏蔽 (无操作)")
        if len(spec) == 1:
            return describe_action_spec(spec[0])
        return ("macro", " → ".join(spec))
    raw = spec.strip()
    low = raw.lower()
    if low in {"", "none", "block", "nothing", "null"}:
        return ("none", "屏蔽 (无操作)")
    if low in {"self", "same", "pass", "passthrough"}:
        return ("self", "保持原样 (透传)")
    if low in {"app:show_window", "show_window"}:
        return ("show_window", "恢复 KeyDeck 窗口")
    if low.startswith("app:launch:"):
        cmd = raw[len("app:launch:") :].strip()
        return ("launch", f"启动: {cmd}")
    if low.startswith("py:"):
        return ("python", f"脚本: {raw[3:]}")
    return ("key", raw.upper() if len(raw) == 1 else raw)


# ---------------------------------------------------------------------------
# Event & context dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RawKey:
    vk: int
    scan: int
    down: bool
    hdevice: int
    name: str
    extra: int


@dataclass(frozen=True)
class HookKey:
    vk: int
    scan: int
    flags: int
    down: bool
    extra: int

    @property
    def injected(self) -> bool:
        return bool(self.flags & LLKHF_INJECTED)


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    pid: int
    process: str


@dataclass(frozen=True)
class KeyContext:
    vk: int
    name: str
    scan: int
    device: str
    remote: bool
    foreground: WindowInfo


# ---------------------------------------------------------------------------
# G20S PRO remote physical button catalog
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RemoteButtonDef:
    id: str
    display_name: str
    short_label: str
    kind: Literal["vk", "consumer", "hardware"]
    key_token: str          # canonical key in mappings / consumer_mappings, "" if hardware-only
    note: str = ""


G20S_BUTTONS: tuple[RemoteButtonDef, ...] = (
    RemoteButtonDef("power", "Power 电源键", "PWR", "hardware", "", "硬件红外学习/开关机键，不向 Windows 发送按键事件"),
    RemoteButtonDef("mute", "静音键 (Mute)", "MUTE", "vk", "volume_mute", "多媒体静音键 (VK 0xAD)"),
    RemoteButtonDef("pageup", "Pg+ 上一页", "Pg+", "vk", "pageup", "向上翻页键 (VK 0x21)"),
    RemoteButtonDef("mouse", "飞鼠开关键 (Mouse)", "AIR", "hardware", "", "硬件陀螺仪飞鼠开关，不向 Windows 发送按键事件"),
    RemoteButtonDef("pagedown", "Pg- 下一页", "Pg-", "vk", "pagedown", "向下翻页键 (VK 0x22)"),
    RemoteButtonDef("up", "方向键 上", "UP", "vk", "up", "方向上键 (VK 0x26)"),
    RemoteButtonDef("down", "方向键 下", "DN", "vk", "down", "方向下键 (VK 0x28)"),
    RemoteButtonDef("left", "方向键 左", "LT", "vk", "left", "方向左键 (VK 0x25)"),
    RemoteButtonDef("right", "方向键 右", "RT", "vk", "right", "方向右键 (VK 0x27)"),
    RemoteButtonDef("ok", "OK 确认键", "OK", "consumer", "ok", "Consumer HID 确认键 (Usage 0x41)"),
    RemoteButtonDef("browser_back", "Return 返回键", "BACK", "vk", "browser_back", "返回键 (VK 0xA6)"),
    RemoteButtonDef("browser_home", "Home 主页键", "HOME", "vk", "browser_home", "主页键 (VK 0xAC)"),
    RemoteButtonDef("volume_down", "音量减 (V-)", "V-", "vk", "volume_down", "多媒体音量减 (VK 0xAE)"),
    RemoteButtonDef("voice", "语音助手键 (MIC)", "MIC", "consumer", "voice", "Consumer HID 语音键 (Usage 0xCF)"),
    RemoteButtonDef("volume_up", "音量加 (V+)", "V+", "vk", "volume_up", "多媒体音量加 (VK 0xAF)"),
    RemoteButtonDef("media_prev", "上一曲", "PREV", "vk", "media_prev", "多媒体上一曲 (VK 0xB1)"),
    RemoteButtonDef("media_play_pause", "播放 / 暂停", "PLAY", "vk", "media_play_pause", "多媒体播放/暂停 (VK 0xB3)"),
    RemoteButtonDef("media_next", "下一曲", "NEXT", "vk", "media_next", "多媒体下一曲 (VK 0xB0)"),
    RemoteButtonDef("1", "数字键 1", "1", "vk", "1"),
    RemoteButtonDef("2", "数字键 2", "2", "vk", "2"),
    RemoteButtonDef("3", "数字键 3", "3", "vk", "3"),
    RemoteButtonDef("4", "数字键 4", "4", "vk", "4"),
    RemoteButtonDef("5", "数字键 5", "5", "vk", "5"),
    RemoteButtonDef("6", "数字键 6", "6", "vk", "6"),
    RemoteButtonDef("7", "数字键 7", "7", "vk", "7"),
    RemoteButtonDef("8", "数字键 8", "8", "vk", "8"),
    RemoteButtonDef("9", "数字键 9", "9", "vk", "9"),
    RemoteButtonDef("backspace", "DEL 退格键", "DEL", "vk", "backspace", "退格删除键 (VK 0x08)"),
    RemoteButtonDef("0", "数字键 0", "0", "vk", "0"),
    RemoteButtonDef("appkey", "Menu 菜单/背光键", "MENU", "vk", "appkey", "菜单键 (VK 0x5D)；长按 3 秒控制硬件背光"),
)

G20S_BY_ID: dict[str, RemoteButtonDef] = {b.id: b for b in G20S_BUTTONS}
G20S_BY_KEY: dict[str, RemoteButtonDef] = {b.key_token: b for b in G20S_BUTTONS if b.key_token}
