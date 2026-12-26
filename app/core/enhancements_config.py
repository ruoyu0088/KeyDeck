"""Full TOML persistence for main-keyboard layers, app hotkeys, hotstrings, and IME indicator."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config_store import deep_merge_dicts, merge_table_list, read_toml_dict
from .toml_config import _toml_val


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
    source: str = field(default="local", compare=False)  # "repo" | "local" (not serialized)


@dataclass
class LayerBinding:
    """One configurable binding in F13, NumpadEnter, j-macro, or global layer."""

    layer: str              # "f13" | "numpad_enter" | "j" | "global"
    trigger: str            # e.g. "i", "1", "shift+k", "ctrl+space", ";"
    action_type: str        # "chord" | "macro" | "text" | "rich" | "layout" | "ime_toggle"
    action_value: str       # e.g. "up", "ctrl+shift+f12", "=", "(){left}", "0804", ""
    app_filter: str = ""    # optional substring match on process/title; prefix "!" means exclude
    enabled: bool = True
    note: str = ""
    source: str = field(default="local", compare=False)  # "repo" | "local" (not serialized)


@dataclass
class AppHotkeyBinding:
    """One configurable hotkey inside an AppHotkeyGroup."""

    trigger: str            # e.g. "f1", "ctrl+w", "rctrl+up", "media_play_pause", "mbutton"
    action_type: str        # "chord" | "macro" | "text" | "rich" | "vscode_search"
    action_value: str       # e.g. "ctrl+shift+c", "ctrl+/;sleep:100;win+h"
    enabled: bool = True
    note: str = ""


@dataclass
class AppHotkeyGroup:
    """Window/process-scoped hotkey group."""

    name: str
    enabled: bool = True
    processes: list[str] = field(default_factory=list)
    title_contains: list[str] = field(default_factory=list)
    class_name: str = ""
    bindings: list[AppHotkeyBinding] = field(default_factory=list)


def default_layer_bindings() -> list[LayerBinding]:
    items: list[LayerBinding] = []

    # F13 layer
    f13_nav = [
        ("i", "up", "上方向"), ("k", "down", "下方向"), ("j", "left", "左方向"), ("l", "right", "右方向"),
        ("u", "pageup", "上翻页"), ("o", "pagedown", "下翻页"), ("d", "home", "行首"), ("f", "end", "行尾"),
        ("a", "ctrl+shift+f12", "快捷命令"),
    ]
    for k, act, note in f13_nav:
        items.append(LayerBinding("f13", k, "chord", act, note=note))
    for k, act in [
        ("1", "f1"), ("2", "f2"), ("3", "f3"), ("4", "f4"), ("5", "f5"), ("6", "f6"),
        ("7", "f7"), ("8", "f8"), ("9", "f9"), ("0", "f10"), ("-", "f11"), ("=", "f12"),
    ]:
        items.append(LayerBinding("f13", k, "chord", act, note=f"功能键 {act.upper()}"))
    items.append(LayerBinding("f13", "space", "chord", "shift+f2", app_filter="double commander", note="重命名"))
    items.append(LayerBinding("f13", "s", "chord", "alt+f7", app_filter="double commander", note="搜索文件"))
    items.append(LayerBinding("f13", "space", "chord", "f1", app_filter="code.exe", note="命令面板"))

    # NumpadEnter layer
    for k, act, note in f13_nav:
        items.append(LayerBinding("numpad_enter", k, "chord", act, note=note))
    items.append(LayerBinding("numpad_enter", "space", "chord", "shift+f2", app_filter="double commander", note="重命名"))
    items.append(LayerBinding("numpad_enter", "s", "chord", "alt+f7", app_filter="double commander", note="搜索文件"))
    items.append(LayerBinding("numpad_enter", "space", "chord", "f1", app_filter="code.exe", note="命令面板"))

    # j-key dual-role macro layer
    items.extend([
        LayerBinding("j", "f", "chord", "right", note="右方向"),
        LayerBinding("j", "d", "chord", "down", note="下方向"),
        LayerBinding("j", "k", "chord", "backspace", note="退格"),
        LayerBinding("j", "shift+k", "chord", "ctrl+backspace", note="按词删除"),
        LayerBinding("j", "v", "text", "=", note="等号"),
        LayerBinding("j", "b", "text", "+", note="加号"),
        LayerBinding("j", "g", "text", "-", note="减号"),
        LayerBinding("j", "w", "text", "*", note="星号"),
        LayerBinding("j", "space", "text", "_", note="下划线"),
        LayerBinding("j", "r", "rich", "(){left}", note="小括号并居中"),
        LayerBinding("j", "t", "rich", "[]{left}", note="中括号并居中"),
        LayerBinding("j", "q", "rich", "{}{left}", note="大括号并居中"),
        LayerBinding("j", "backtick", "chord", "ctrl+alt+shift+lbracket", note="特殊组合"),
        LayerBinding("j", "1", "layout", "0804", note="切中文键盘"),
        LayerBinding("j", "2", "layout", "0409", note="切英文键盘"),
        LayerBinding("j", "3", "layout", "0411", note="切日文键盘"),
        LayerBinding("j", "semicolon", "ime_toggle", "", note="切中英/日文输入法"),
        LayerBinding("j", "esc", "text", "`", note="反引号"),
        LayerBinding("j", "f1", "chord", "ctrl+alt+f1", note="快捷 F1"),
        LayerBinding("j", "f2", "chord", "ctrl+alt+f2", note="快捷 F2"),
    ])

    # Global shortcuts
    items.extend([
        LayerBinding("global", "shift+esc", "text", "~", note="波浪号"),
        LayerBinding("global", "shift+space", "chord", "end", note="跳到行尾"),
        LayerBinding("global", "ctrl+space", "macro", "end;enter", app_filter="!double commander", note="行尾换行"),
    ])
    return items


def default_app_groups() -> list[AppHotkeyGroup]:
    return [
        AppHotkeyGroup(
            name="JupyterLab (Chrome)",
            enabled=True,
            title_contains=["JupyterLab - Google Chrome"],
            bindings=[
                AppHotkeyBinding("f1", "chord", "ctrl+shift+c", note="命令面板"),
                AppHotkeyBinding("ctrl+w", "chord", "alt+w", note="关闭标签"),
            ],
        ),
        AppHotkeyGroup(
            name="SpeedCrunch 计算器",
            enabled=True,
            processes=["speedcrunch.exe"],
            title_contains=["SpeedCrunch"],
            bindings=[AppHotkeyBinding("esc", "chord", "alt+f4", note="快速关闭")],
        ),
        AppHotkeyGroup(
            name="Windows 系统设置 (設定)",
            enabled=True,
            title_contains=["設定"],
            class_name="ApplicationFrameWindow",
            bindings=[AppHotkeyBinding("esc", "chord", "alt+f4", note="快速关闭")],
        ),
        AppHotkeyGroup(
            name="Double Commander",
            enabled=True,
            processes=["doublecmd.exe"],
            title_contains=["Double Commander"],
            bindings=[
                AppHotkeyBinding("rctrl+up", "chord", "add", note="选中+"),
                AppHotkeyBinding("rctrl+down", "chord", "subtract", note="取消选中-"),
                AppHotkeyBinding("rctrl+right", "chord", "multiply", note="反选*"),
                AppHotkeyBinding("rctrl+pagedown", "chord", "ctrl+subtract", note="全部取消"),
                AppHotkeyBinding("shift+rctrl+up", "chord", "shift+add", note="全选"),
                AppHotkeyBinding("shift+rctrl+down", "chord", "shift+subtract", note="全不选"),
                AppHotkeyBinding("ctrl+space", "chord", "shift+f2", note="批量重命名"),
            ],
        ),
        AppHotkeyGroup(
            name="VS Code",
            enabled=True,
            processes=["Code.exe"],
            bindings=[
                AppHotkeyBinding("mbutton", "vscode_search", "", note="中键双击选词并全局搜索"),
            ],
        ),
        AppHotkeyGroup(
            name="ChatGPT 浏览器页",
            enabled=True,
            title_contains=["ChatGPT"],
            bindings=[
                AppHotkeyBinding("media_play_pause", "chord", "ctrl+shift+m", note="开关麦克风"),
                AppHotkeyBinding("media_next", "chord", "ctrl+enter", note="发送"),
            ],
        ),
        AppHotkeyGroup(
            name="DeepSeek 浏览器页",
            enabled=True,
            title_contains=["DeepSeek -", "- DeepSeek"],
            bindings=[
                AppHotkeyBinding("media_play_pause", "macro", "ctrl+slash;sleep:100;win+h", note="聚焦并语音输入"),
                AppHotkeyBinding("media_next", "chord", "ctrl+enter", note="发送"),
                AppHotkeyBinding("media_prev", "macro", "shift+tab;shift+tab", note="切换焦点"),
            ],
        ),
    ]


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
    j_passthrough_letters: str = "acehilmnopsuxyz"
    space_esc_enabled: bool = True
    japanese_layout_enabled: bool = False
    app_hotkeys_enabled: bool = True
    hotstrings_enabled: bool = True
    hotstring_end_chars: str = "\t ;"
    layer_bindings: list[LayerBinding] = field(default_factory=default_layer_bindings)
    app_groups: list[AppHotkeyGroup] = field(default_factory=default_app_groups)
    hotstrings: list[HotstringEntry] = field(default_factory=default_hotstrings)
    ime: ImeConfig = field(default_factory=ImeConfig)


def _norm_hex(val: Any, default: str) -> str:
    s = str(val or default).strip()
    if not s.startswith("#"):
        s = "#" + s
    if len(s) != 7:
        return default
    return s.upper()


def describe_enhancer_hotkeys(cfg: EnhancementsConfig, action_type: str) -> str:
    """Return a concise human-readable summary of all enabled hotkeys bound to ``action_type``."""
    found: list[str] = []
    for b in cfg.layer_bindings:
        if not b.enabled or b.action_type != action_type:
            continue
        trig = b.trigger.strip()
        if not trig:
            continue
        lbl = trig if b.layer == "global" else f"{b.layer}+{trig}"
        if lbl not in found:
            found.append(lbl)
    for g in cfg.app_groups:
        if not g.enabled:
            continue
        for ab in g.bindings:
            if not ab.enabled or ab.action_type != action_type:
                continue
            trig = ab.trigger.strip()
            if trig:
                lbl = f"{trig} ({g.name})"
                if lbl not in found:
                    found.append(lbl)
    return " / ".join(found) if found else "未绑定"


def serialize_enhancements_toml(cfg: EnhancementsConfig) -> str:
    lines: list[str] = [
        "# Keyboard Studio 主键盘增强、文本展开与输入法指示器配置 (全可配 TOML)",
        "",
        "[layers]",
        f"f13_layer_enabled = {_toml_val(bool(cfg.f13_layer_enabled))}",
        f"f13_tap_ms = {_toml_val(int(cfg.f13_tap_ms))}",
        f"numpad_enter_layer_enabled = {_toml_val(bool(cfg.numpad_enter_layer_enabled))}",
        f"j_macro_enabled = {_toml_val(bool(cfg.j_macro_enabled))}",
        f"j_tap_ms = {_toml_val(int(cfg.j_tap_ms))}",
        f"j_passthrough_letters = {_toml_val(cfg.j_passthrough_letters)}",
        f"space_esc_enabled = {_toml_val(bool(cfg.space_esc_enabled))}",
        f"japanese_layout_enabled = {_toml_val(bool(cfg.japanese_layout_enabled))}",
        "",
        "[app_hotkeys]",
        f"enabled = {_toml_val(bool(cfg.app_hotkeys_enabled))}",
    ]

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

    for b in cfg.layer_bindings:
        lines.extend([
            "",
            "[[layer_bindings]]",
            f"layer = {_toml_val(b.layer)}",
            f"trigger = {_toml_val(b.trigger)}",
            f"action_type = {_toml_val(b.action_type)}",
            f"action_value = {_toml_val(b.action_value)}",
            f"app_filter = {_toml_val(b.app_filter)}",
            f"enabled = {_toml_val(bool(b.enabled))}",
            f"note = {_toml_val(b.note)}",
        ])

    for g in cfg.app_groups:
        lines.extend([
            "",
            "[[app_groups]]",
            f"name = {_toml_val(g.name)}",
            f"enabled = {_toml_val(bool(g.enabled))}",
            f"processes = {_toml_val(list(g.processes))}",
            f"title_contains = {_toml_val(list(g.title_contains))}",
            f"class_name = {_toml_val(g.class_name)}",
        ])
        for ab in g.bindings:
            lines.extend([
                "",
                "[[app_groups.bindings]]",
                f"trigger = {_toml_val(ab.trigger)}",
                f"action_type = {_toml_val(ab.action_type)}",
                f"action_value = {_toml_val(ab.action_value)}",
                f"enabled = {_toml_val(bool(ab.enabled))}",
                f"note = {_toml_val(ab.note)}",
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


def _parse_enhancements_dict(data: dict[str, Any]) -> EnhancementsConfig:
    layers = data.get("layers", {})
    if not isinstance(layers, dict):
        layers = {}
    app_hk = data.get("app_hotkeys", {})
    if not isinstance(app_hk, dict):
        app_hk = {}
    ime_sec = data.get("ime_indicator", {})
    if not isinstance(ime_sec, dict):
        ime_sec = {}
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

    raw_lb = data.get("layer_bindings")
    if isinstance(raw_lb, list):
        layer_bindings = [
            LayerBinding(
                layer=str(x.get("layer", "f13")),
                trigger=str(x.get("trigger", "")),
                action_type=str(x.get("action_type", "chord")),
                action_value=str(x.get("action_value", "")),
                app_filter=str(x.get("app_filter", "")),
                enabled=bool(x.get("enabled", True)),
                note=str(x.get("note", "")),
                source=str(x.get("_source", "repo")),
            )
            for x in raw_lb
            if isinstance(x, dict) and str(x.get("trigger", "")).strip()
        ]
    else:
        layer_bindings = default_layer_bindings()

    raw_ag = data.get("app_groups")
    if isinstance(raw_ag, list):
        app_groups: list[AppHotkeyGroup] = []
        for g in raw_ag:
            if not isinstance(g, dict):
                continue
            procs = g.get("processes", [])
            titles = g.get("title_contains", [])
            raw_b = g.get("bindings", [])
            bindings = [
                AppHotkeyBinding(
                    trigger=str(b.get("trigger", "")),
                    action_type=str(b.get("action_type", "chord")),
                    action_value=str(b.get("action_value", "")),
                    enabled=bool(b.get("enabled", True)),
                    note=str(b.get("note", "")),
                )
                for b in raw_b
                if isinstance(b, dict) and str(b.get("trigger", "")).strip()
            ]
            app_groups.append(
                AppHotkeyGroup(
                    name=str(g.get("name", "未命名软件")),
                    enabled=bool(g.get("enabled", True)),
                    processes=[str(p).strip() for p in procs if str(p).strip()],
                    title_contains=[str(t).strip() for t in titles if str(t).strip()],
                    class_name=str(g.get("class_name", "")).strip(),
                    bindings=bindings,
                )
            )
    else:
        app_groups = default_app_groups()

    hs_sec = data.get("hotstrings", {})
    if not isinstance(hs_sec, dict):
        hs_sec = {}
    raw_items = hs_sec.get("items")
    if isinstance(raw_items, list):
        hotstrings = [
            HotstringEntry(
                trigger=str(it["trigger"]),
                replacement=str(it.get("replacement", "")),
                enabled=bool(it.get("enabled", True)),
                source=str(it.get("_source", "repo")),
            )
            for it in raw_items
            if isinstance(it, dict) and str(it.get("trigger", "")).strip()
        ]
    else:
        hotstrings = default_hotstrings()

    return EnhancementsConfig(
        f13_layer_enabled=bool(layers.get("f13_layer_enabled", True)),
        f13_tap_ms=max(80, min(1000, int(layers.get("f13_tap_ms", 250)))),
        numpad_enter_layer_enabled=bool(layers.get("numpad_enter_layer_enabled", True)),
        j_macro_enabled=bool(layers.get("j_macro_enabled", True)),
        j_tap_ms=max(80, min(1000, int(layers.get("j_tap_ms", 300)))),
        j_passthrough_letters=str(layers.get("j_passthrough_letters", "acehilmnopsuxyz")),
        space_esc_enabled=bool(layers.get("space_esc_enabled", True)),
        japanese_layout_enabled=bool(layers.get("japanese_layout_enabled", False)),
        app_hotkeys_enabled=bool(app_hk.get("enabled", True)),
        hotstrings_enabled=bool(hs_sec.get("enabled", True)),
        hotstring_end_chars=str(hs_sec.get("end_chars", "\t ;")),
        layer_bindings=layer_bindings,
        app_groups=app_groups,
        hotstrings=hotstrings,
        ime=ime,
    )


def load_enhancements_toml(path: Path) -> EnhancementsConfig:
    if not path.exists():
        cfg = EnhancementsConfig()
        save_enhancements_toml(cfg, path)
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return EnhancementsConfig()
    return _parse_enhancements_dict(data)


def load_enhancements_merged(
    repo_path: Path | None,
    local_path: Path | None,
) -> EnhancementsConfig:
    has_repo = repo_path is not None and repo_path.exists()
    has_local = local_path is not None and local_path.exists()
    if not has_repo and not has_local:
        target = local_path or repo_path
        cfg = EnhancementsConfig()
        if target is not None:
            save_enhancements_toml(cfg, target)
        return cfg
    base = read_toml_dict(repo_path) if has_repo and repo_path is not None else {}
    over = read_toml_dict(local_path) if has_local and local_path is not None else {}

    merged: dict[str, Any] = {
        "layers": deep_merge_dicts(
            base.get("layers", {}) if isinstance(base.get("layers"), dict) else {},
            over.get("layers", {}) if isinstance(over.get("layers"), dict) else {},
        ),
        "app_hotkeys": deep_merge_dicts(
            base.get("app_hotkeys", {}) if isinstance(base.get("app_hotkeys"), dict) else {},
            over.get("app_hotkeys", {}) if isinstance(over.get("app_hotkeys"), dict) else {},
        ),
        "ime_indicator": deep_merge_dicts(
            base.get("ime_indicator", {}) if isinstance(base.get("ime_indicator"), dict) else {},
            over.get("ime_indicator", {}) if isinstance(over.get("ime_indicator"), dict) else {},
        ),
    }

    if isinstance(base.get("layer_bindings"), list) or isinstance(over.get("layer_bindings"), list):
        merged["layer_bindings"] = merge_table_list(
            [
                {**b, "_source": "repo"}
                for b in (base.get("layer_bindings", []) if isinstance(base.get("layer_bindings"), list) else [])
                if isinstance(b, dict)
            ],
            [
                {**b, "_source": "local"}
                for b in (over.get("layer_bindings", []) if isinstance(over.get("layer_bindings"), list) else [])
                if isinstance(b, dict)
            ],
            lambda b: (
                str(b.get("layer", "f13")).strip().lower(),
                str(b.get("trigger", "")).strip().lower(),
                str(b.get("app_filter", "")).strip().lower(),
            ) if str(b.get("trigger", "")).strip() else None,
        )

    if isinstance(base.get("app_groups"), list) or isinstance(over.get("app_groups"), list):
        merged["app_groups"] = merge_table_list(
            base.get("app_groups", []) if isinstance(base.get("app_groups"), list) else [],
            over.get("app_groups", []) if isinstance(over.get("app_groups"), list) else [],
            lambda g: str(g.get("name", "")).strip().lower() or None,
        )

    base_hs = base.get("hotstrings", {}) if isinstance(base.get("hotstrings"), dict) else {}
    over_hs = over.get("hotstrings", {}) if isinstance(over.get("hotstrings"), dict) else {}
    merged_hs = deep_merge_dicts(
        {k: v for k, v in base_hs.items() if k != "items"},
        {k: v for k, v in over_hs.items() if k != "items"},
    )
    if isinstance(base_hs.get("items"), list) or isinstance(over_hs.get("items"), list):
        merged_hs["items"] = merge_table_list(
            [
                {**it, "_source": "repo"}
                for it in (base_hs.get("items", []) if isinstance(base_hs.get("items"), list) else [])
                if isinstance(it, dict)
            ],
            [
                {**it, "_source": "local"}
                for it in (over_hs.get("items", []) if isinstance(over_hs.get("items"), list) else [])
                if isinstance(it, dict)
            ],
            lambda it: str(it.get("trigger", "")).strip() or None,
        )
    merged["hotstrings"] = merged_hs
    return _parse_enhancements_dict(merged)


def save_enhancements_delta(
    cfg: EnhancementsConfig,
    repo_path: Path | None,
    local_path: Path,
) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve() or not repo_path.exists():
        save_enhancements_toml(cfg, local_path)
        return
    base = load_enhancements_toml(repo_path)

    layer_diffs = [
        (k, v)
        for k, v, bv in [
            ("f13_layer_enabled", bool(cfg.f13_layer_enabled), bool(base.f13_layer_enabled)),
            ("f13_tap_ms", int(cfg.f13_tap_ms), int(base.f13_tap_ms)),
            ("numpad_enter_layer_enabled", bool(cfg.numpad_enter_layer_enabled), bool(base.numpad_enter_layer_enabled)),
            ("j_macro_enabled", bool(cfg.j_macro_enabled), bool(base.j_macro_enabled)),
            ("j_tap_ms", int(cfg.j_tap_ms), int(base.j_tap_ms)),
            ("j_passthrough_letters", cfg.j_passthrough_letters, base.j_passthrough_letters),
            ("space_esc_enabled", bool(cfg.space_esc_enabled), bool(base.space_esc_enabled)),
            ("japanese_layout_enabled", bool(cfg.japanese_layout_enabled), bool(base.japanese_layout_enabled)),
        ]
        if v != bv
    ]
    app_hk_diff = bool(cfg.app_hotkeys_enabled) != bool(base.app_hotkeys_enabled)

    ime, bime = cfg.ime, base.ime
    ime_diffs = [
        (k, v)
        for k, v, bv in [
            ("enabled", bool(ime.enabled), bool(bime.enabled)),
            ("poll_ms", int(ime.poll_ms), int(bime.poll_ms)),
            ("offset_x", int(ime.offset_x), int(bime.offset_x)),
            ("offset_y", int(ime.offset_y), int(bime.offset_y)),
            ("font_size", int(ime.font_size), int(bime.font_size)),
            ("font_name", ime.font_name, bime.font_name),
            ("color_cn_bg", _norm_hex(ime.color_cn_bg, "#C00000"), _norm_hex(bime.color_cn_bg, "#C00000")),
            ("color_cn_text", _norm_hex(ime.color_cn_text, "#FFFF00"), _norm_hex(bime.color_cn_text, "#FFFF00")),
            ("color_en_bg", _norm_hex(ime.color_en_bg, "#0047AB"), _norm_hex(bime.color_en_bg, "#0047AB")),
            ("color_en_text", _norm_hex(ime.color_en_text, "#FFFFFF"), _norm_hex(bime.color_en_text, "#FFFFFF")),
            ("color_jp_bg", _norm_hex(ime.color_jp_bg, "#FFFFFF"), _norm_hex(bime.color_jp_bg, "#FFFFFF")),
            ("color_jp_text", _norm_hex(ime.color_jp_text, "#C00000"), _norm_hex(bime.color_jp_text, "#C00000")),
            ("transparency", int(ime.transparency), int(bime.transparency)),
            ("show_on_english", bool(ime.show_on_english), bool(bime.show_on_english)),
            ("hide_in_fullscreen", bool(ime.hide_in_fullscreen), bool(bime.hide_in_fullscreen)),
        ]
        if v != bv
    ]

    hs_diffs = [
        (k, v)
        for k, v, bv in [
            ("enabled", bool(cfg.hotstrings_enabled), bool(base.hotstrings_enabled)),
            ("end_chars", cfg.hotstring_end_chars, base.hotstring_end_chars),
        ]
        if v != bv
    ]

    def _lb_key(b: LayerBinding) -> tuple[str, str, str]:
        return (b.layer.strip().lower(), b.trigger.strip().lower(), b.app_filter.strip().lower())

    local_lb = [b for b in cfg.layer_bindings if b.source != "repo"]
    local_lb_keys = {_lb_key(b) for b in local_lb}
    repo_lb_target: list[LayerBinding] = []
    seen_lb_keys: set[tuple[str, str, str]] = set()
    for b in cfg.layer_bindings:
        if b.source == "repo":
            k = _lb_key(b)
            seen_lb_keys.add(k)
            repo_lb_target.append(b)
    for bb in base.layer_bindings:
        k = _lb_key(bb)
        if k in local_lb_keys and k not in seen_lb_keys:
            repo_lb_target.append(bb)
            seen_lb_keys.add(k)
    delta_lb = local_lb

    base_ag = {g.name.strip().lower(): g for g in base.app_groups}
    cur_ag_keys = set()
    delta_ag: list[AppHotkeyGroup] = []
    for g in cfg.app_groups:
        k = g.name.strip().lower()
        cur_ag_keys.add(k)
        if base_ag.get(k) != g:
            delta_ag.append(g)
    for k, bg in base_ag.items():
        if k not in cur_ag_keys and bg.enabled:
            delta_ag.append(
                AppHotkeyGroup(
                    name=bg.name,
                    enabled=False,
                    processes=list(bg.processes),
                    title_contains=list(bg.title_contains),
                    class_name=bg.class_name,
                    bindings=list(bg.bindings),
                )
            )

    local_hs = [e for e in cfg.hotstrings if e.source != "repo"]
    local_hs_keys = {e.trigger.strip() for e in local_hs}
    repo_hs_target: list[HotstringEntry] = []
    seen_hs_keys: set[str] = set()
    for e in cfg.hotstrings:
        if e.source == "repo":
            k = e.trigger.strip()
            seen_hs_keys.add(k)
            repo_hs_target.append(e)
    for be in base.hotstrings:
        k = be.trigger.strip()
        if k in local_hs_keys and k not in seen_hs_keys:
            repo_hs_target.append(be)
            seen_hs_keys.add(k)
    delta_hs_items = local_hs

    if repo_lb_target != base.layer_bindings or repo_hs_target != base.hotstrings:
        base.layer_bindings = repo_lb_target
        base.hotstrings = repo_hs_target
        save_enhancements_toml(base, repo_path)

    if (
        not layer_diffs
        and not app_hk_diff
        and not ime_diffs
        and not hs_diffs
        and not delta_lb
        and not delta_ag
        and not delta_hs_items
    ):
        local_path.unlink(missing_ok=True)
        return

    lines: list[str] = ["# KeyDeck 主键盘增强本地叠加配置（仅保存与 configs/enhancements.toml 的差异）"]
    if layer_diffs:
        lines.extend(["", "[layers]"])
        for k, v in layer_diffs:
            lines.append(f"{k} = {_toml_val(v)}")
    if app_hk_diff:
        lines.extend(["", "[app_hotkeys]", f"enabled = {_toml_val(bool(cfg.app_hotkeys_enabled))}"])
    if ime_diffs:
        lines.extend(["", "[ime_indicator]"])
        for k, v in ime_diffs:
            lines.append(f"{k} = {_toml_val(v)}")
    if hs_diffs:
        lines.extend(["", "[hotstrings]"])
        for k, v in hs_diffs:
            lines.append(f"{k} = {_toml_val(v)}")
    for b in delta_lb:
        lines.extend([
            "",
            "[[layer_bindings]]",
            f"layer = {_toml_val(b.layer)}",
            f"trigger = {_toml_val(b.trigger)}",
            f"action_type = {_toml_val(b.action_type)}",
            f"action_value = {_toml_val(b.action_value)}",
            f"app_filter = {_toml_val(b.app_filter)}",
            f"enabled = {_toml_val(bool(b.enabled))}",
            f"note = {_toml_val(b.note)}",
        ])
    for g in delta_ag:
        lines.extend([
            "",
            "[[app_groups]]",
            f"name = {_toml_val(g.name)}",
            f"enabled = {_toml_val(bool(g.enabled))}",
            f"processes = {_toml_val(list(g.processes))}",
            f"title_contains = {_toml_val(list(g.title_contains))}",
            f"class_name = {_toml_val(g.class_name)}",
        ])
        for ab in g.bindings:
            lines.extend([
                "",
                "[[app_groups.bindings]]",
                f"trigger = {_toml_val(ab.trigger)}",
                f"action_type = {_toml_val(ab.action_type)}",
                f"action_value = {_toml_val(ab.action_value)}",
                f"enabled = {_toml_val(bool(ab.enabled))}",
                f"note = {_toml_val(ab.note)}",
            ])
    for entry in delta_hs_items:
        lines.extend([
            "",
            "[[hotstrings.items]]",
            f"trigger = {_toml_val(entry.trigger)}",
            f"replacement = {_toml_val(entry.replacement)}",
            f"enabled = {_toml_val(bool(entry.enabled))}",
        ])
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_text(text, encoding="utf-8")


def save_enhancements_toml(cfg: EnhancementsConfig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = serialize_enhancements_toml(cfg)
    tomllib.loads(text)
    path.write_text(text, encoding="utf-8")
