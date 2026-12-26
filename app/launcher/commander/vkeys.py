"""Virtual-key tables shared by the config parser and the action engine.

Kept in its own module so ``command_config`` can recognise key names
without importing ``action_engine`` (which imports the config).
"""

from __future__ import annotations

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C

KEY_MAP: dict[str, int] = {}

for _c in range(ord("A"), ord("Z") + 1):
    KEY_MAP[chr(_c).lower()] = _c
for _d in range(10):
    KEY_MAP[str(_d)] = 0x30 + _d
for _i in range(1, 25):
    KEY_MAP[f"f{_i}"] = 0x6F + _i

KEY_MAP.update({
    # navigation / editing
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "ins": 0x2D,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91,
    "printscreen": 0x2C, "pause": 0x13,
    # punctuation
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    # left/right modifier variants
    "lshift": 0xA0, "rshift": 0xA1, "lctrl": 0xA2, "rctrl": 0xA3,
    "lalt": 0xA4, "ralt": 0xA5, "lwin": VK_LWIN, "rwin": VK_RWIN,
    # context menu / system
    "apps": 0x5D, "menu": 0x5D, "sleep": 0x5F,
    # media keys
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "media_next": 0xB0, "media_prev": 0xB1, "media_stop": 0xB2,
    "media_play_pause": 0xB3, "media_play": 0xB3,
    "launch_mail": 0xB4, "launch_media": 0xB5,
    # browser keys
    "browser_back": 0xA6, "browser_forward": 0xA7, "browser_refresh": 0xA8,
    "browser_stop": 0xA9, "browser_search": 0xAA,
    "browser_favorites": 0xAB, "browser_home": 0xAC,
    # numpad (needs NumLock on to produce a character)
    "numpad0": 0x60, "numpad1": 0x61, "numpad2": 0x62, "numpad3": 0x63,
    "numpad4": 0x64, "numpad5": 0x65, "numpad6": 0x66, "numpad7": 0x67,
    "numpad8": 0x68, "numpad9": 0x69,
    "numpad_multiply": 0x6A, "numpad_add": 0x6B, "numpad_subtract": 0x6D,
    "numpad_decimal": 0x6E, "numpad_divide": 0x6F,
})

MODIFIER_MAP: dict[str, int] = {
    "ctrl": VK_CONTROL, "control": VK_CONTROL,
    "alt": VK_MENU, "shift": VK_SHIFT,
    "win": VK_LWIN, "super": VK_LWIN, "windows": VK_LWIN,
}

_VK_NAMES = {v: k for k, v in KEY_MAP.items()}
_VK_NAMES.update({
    VK_CONTROL: "Ctrl", VK_SHIFT: "Shift", VK_MENU: "Alt",
    VK_LWIN: "Win", VK_RWIN: "Win",
})


def vk_name(vk: int) -> str:
    return _VK_NAMES.get(vk, f"VK_{vk:#x}")


def resolve_vk(name: str) -> int:
    """Return the VK code for a key name or a raw number ("0xB3" / "179")."""
    key = name.strip().lower()
    if key in KEY_MAP:
        return KEY_MAP[key]
    if key in MODIFIER_MAP:
        return MODIFIER_MAP[key]
    if len(key) == 1:
        return ord(key.upper())
    if key.startswith("0x"):
        return int(key, 16)
    if key.isdigit():
        return int(key)
    raise KeyError(name)
