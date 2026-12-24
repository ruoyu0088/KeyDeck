"""TOML persistence for main-keyboard enhancements, hotstrings, and IME indicator."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .toml_config import _toml_key, _toml_val


@dataclass
class ImeConfig:
    enabled: bool = True
    poll_ms: int = 150
    offset_x: int = 20
    offset_y: int = 20
    font_size: int = 9
    font_name: str = "Anonymous Pro"
    color_cn_bg: str = "#C00000"
    color_cn_text: str = "#FFFF00"
    color_en_bg: str = "#0047AB"
    color_en_text: str = "#FFFFFF"
    color_jp_bg: str = "#FFFFFF"
    color_jp_text: str = "#C00000"
    transparency: int = 220
    show_on_english: bool = True
    hide_in_fullscreen: bool = True


@dataclass
class HotstringEntry:
    trigger: str
    replacement: str
    enabled: bool = True


DEFAULT_APP_RULES: dict[str, bool] = {
    "jupyterlab": True,
    "speedcrunch": True,
    "win_settings": True,
    "double_commander": True,
    "vscode": True,
    "chatgpt": True,
    "deepseek": True,
}


def default_hotstrings() -> list[HotstringEntry]:
    return [
        HotstringEntry(";c", 'pl.col(""){left}{left}'),
        HotstringEntry(";pl", "import polars as pl"),
        HotstringEntry(";np", "import numpy as np"),
        HotstringEntry(";hv", "import holoviews as hv\nfrom holoviews import opts\nhv.extension('bokeh', inline=False)"),
        HotstringEntry(";pd", "import pandas as pd"),
        HotstringEntry(";plcsv", 'pl.read_csv(f""){left 2}'),
        HotstringEntry(";pdcsv", 'pd.read_csv(f""){left 2}'),
        HotstringEntry(";b", "``````{left 3}{enter}"),
        HotstringEntry(";main", "if __name__ == '__main__':{enter}"),
        HotstringEntry(";path", "from pathlib import Path"),
        HotstringEntry(";plt", "from matplotlib import pyplot as plt"),
        HotstringEntry(";lab", "jupyter lab"),
        HotstringEntry(";px", "import plotly.express as px"),
        HotstringEntry(";df", "pl.DataFrame"),
    ]


@dataclass
class EnhancementsConfig:
    f13_layer_enabled: bool = True
    f13_tap_ms: int = 250
    numpad_enter_layer_enabled: bool = True
    j_macro_enabled: bool = True
    j_tap_ms: int = 300
    space_esc_enabled: bool = True
    japanese_layout_enabled: bool = False
    app_hotkeys_enabled: bool = True
    app_rules: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_APP_RULES))
    vscode_mbutton_enabled: bool = True
    hotstrings_enabled: bool = True
    hotstring_end_chars: str = "\t ;"
    hotstrings: list[HotstringEntry] = field(default_factory=default_hotstrings)
    ime: ImeConfig = field(default_factory=ImeConfig)


def _norm_hex(val: Any, default: str) -> str:
    s = str(val or default).strip()
    if not s.startswith("#"):
        s = "#" + s
    if len(s) != 7:
        return default
    return s.upper()


def serialize_enhancements_toml(cfg: EnhancementsConfig) -> str:
    lines: list[str] = [
        "# Keyboard Studio 主键盘增强、文本展开与输入法指示器配置 (TOML)",
        "",
        "[layers]",
        f"f13_layer_enabled = {_toml_val(bool(cfg.f13_layer_enabled))}",
        f"f13_tap_ms = {_toml_val(int(cfg.f13_tap_ms))}",
        f"numpad_enter_layer_enabled = {_toml_val(bool(cfg.numpad_enter_layer_enabled))}",
        f"j_macro_enabled = {_toml_val(bool(cfg.j_macro_enabled))}",
        f"j_tap_ms = {_toml_val(int(cfg.j_tap_ms))}",
        f"space_esc_enabled = {_toml_val(bool(cfg.space_esc_enabled))}",
        f"japanese_layout_enabled = {_toml_val(bool(cfg.japanese_layout_enabled))}",
        "",
        "[app_hotkeys]",
        f"enabled = {_toml_val(bool(cfg.app_hotkeys_enabled))}",
        f"vscode_mbutton_enabled = {_toml_val(bool(cfg.vscode_mbutton_enabled))}",
        "",
        "[app_hotkeys.rules]",
    ]
    for k, v in cfg.app_rules.items():
        lines.append(f"{_toml_key(k)} = {_toml_val(bool(v))}")

    ime = cfg.ime
    lines.extend([
        "",
        "[ime_indicator]",
        f"enabled = {_toml_val(bool(ime.enabled))}",
        f"poll_ms = {_toml_val(int(ime.poll_ms))}",
        f"offset_x = {_toml_val(int(ime.offset_x))}",
        f"offset_y = {_toml_val(int(ime.offset_y))}",
        f"font_size = {_toml_val(int(ime.font_size))}",
        f"font_name = {_toml_val(ime.font_name)}",
        f"color_cn_bg = {_toml_val(_norm_hex(ime.color_cn_bg, '#C00000'))}",
        f"color_cn_text = {_toml_val(_norm_hex(ime.color_cn_text, '#FFFF00'))}",
        f"color_en_bg = {_toml_val(_norm_hex(ime.color_en_bg, '#0047AB'))}",
        f"color_en_text = {_toml_val(_norm_hex(ime.color_en_text, '#FFFFFF'))}",
        f"color_jp_bg = {_toml_val(_norm_hex(ime.color_jp_bg, '#FFFFFF'))}",
        f"color_jp_text = {_toml_val(_norm_hex(ime.color_jp_text, '#C00000'))}",
        f"transparency = {_toml_val(int(ime.transparency))}",
        f"show_on_english = {_toml_val(bool(ime.show_on_english))}",
        f"hide_in_fullscreen = {_toml_val(bool(ime.hide_in_fullscreen))}",
        "",
        "[hotstrings]",
        f"enabled = {_toml_val(bool(cfg.hotstrings_enabled))}",
        f"end_chars = {_toml_val(cfg.hotstring_end_chars)}",
    ])

    for entry in cfg.hotstrings:
        lines.extend([
            "",
            "[[hotstrings.items]]",
            f"trigger = {_toml_val(entry.trigger)}",
            f"replacement = {_toml_val(entry.replacement)}",
            f"enabled = {_toml_val(bool(entry.enabled))}",
        ])
    lines.append("")
    return "\n".join(lines)


def load_enhancements_toml(path: Path) -> EnhancementsConfig:
    if not path.exists():
        cfg = EnhancementsConfig()
        save_enhancements_toml(cfg, path)
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return EnhancementsConfig()

    layers = data.get("layers", {})
    app_hk = data.get("app_hotkeys", {})
    raw_rules = app_hk.get("rules", {})
    rules = dict(DEFAULT_APP_RULES)
    if isinstance(raw_rules, dict):
        for k, v in raw_rules.items():
            rules[str(k)] = bool(v)

    ime_sec = data.get("ime_indicator", {})
    ime = ImeConfig(
        enabled=bool(ime_sec.get("enabled", True)),
        poll_ms=max(50, min(1000, int(ime_sec.get("poll_ms", 150)))),
        offset_x=int(ime_sec.get("offset_x", 20)),
        offset_y=int(ime_sec.get("offset_y", 20)),
        font_size=max(7, min(28, int(ime_sec.get("font_size", 9)))),
        font_name=str(ime_sec.get("font_name", "Anonymous Pro")),
        color_cn_bg=_norm_hex(ime_sec.get("color_cn_bg"), "#C00000"),
        color_cn_text=_norm_hex(ime_sec.get("color_cn_text"), "#FFFF00"),
        color_en_bg=_norm_hex(ime_sec.get("color_en_bg"), "#0047AB"),
        color_en_text=_norm_hex(ime_sec.get("color_en_text"), "#FFFFFF"),
        color_jp_bg=_norm_hex(ime_sec.get("color_jp_bg"), "#FFFFFF"),
        color_jp_text=_norm_hex(ime_sec.get("color_jp_text"), "#C00000"),
        transparency=max(40, min(255, int(ime_sec.get("transparency", 220)))),
        show_on_english=bool(ime_sec.get("show_on_english", True)),
        hide_in_fullscreen=bool(ime_sec.get("hide_in_fullscreen", True)),
    )

    hs_sec = data.get("hotstrings", {})
    raw_items = hs_sec.get("items")
    if isinstance(raw_items, list):
        items: list[HotstringEntry] = []
        for it in raw_items:
            if isinstance(it, dict) and str(it.get("trigger", "")).strip():
                items.append(
                    HotstringEntry(
                        trigger=str(it["trigger"]),
                        replacement=str(it.get("replacement", "")),
                        enabled=bool(it.get("enabled", True)),
                    )
                )
    else:
        items = default_hotstrings()

    return EnhancementsConfig(
        f13_layer_enabled=bool(layers.get("f13_layer_enabled", True)),
        f13_tap_ms=max(80, min(1000, int(layers.get("f13_tap_ms", 250)))),
        numpad_enter_layer_enabled=bool(layers.get("numpad_enter_layer_enabled", True)),
        j_macro_enabled=bool(layers.get("j_macro_enabled", True)),
        j_tap_ms=max(80, min(1000, int(layers.get("j_tap_ms", 300)))),
        space_esc_enabled=bool(layers.get("space_esc_enabled", True)),
        japanese_layout_enabled=bool(layers.get("japanese_layout_enabled", False)),
        app_hotkeys_enabled=bool(app_hk.get("enabled", True)),
        app_rules=rules,
        vscode_mbutton_enabled=bool(app_hk.get("vscode_mbutton_enabled", True)),
        hotstrings_enabled=bool(hs_sec.get("enabled", True)),
        hotstring_end_chars=str(hs_sec.get("end_chars", "\t ;")),
        hotstrings=items,
        ime=ime,
    )


def save_enhancements_toml(cfg: EnhancementsConfig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = serialize_enhancements_toml(cfg)
    tomllib.loads(text)
    path.write_text(text, encoding="utf-8")
