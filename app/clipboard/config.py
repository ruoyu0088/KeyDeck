"""TOML persistence for KeyDeck Clipboard Manager (clipboard.toml & clips.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..core.toml_config import _toml_val

META_FIELD_OPTIONS: tuple[tuple[str, str], ...] = (
    ("source", "来源 / 分组名"),
    ("title", "片段标题"),
    ("kind", "类型"),
    ("time", "时间"),
    ("chars", "文字数 / 规格"),
    ("lines", "多行行数"),
)
VALID_META_FIELDS: frozenset[str] = frozenset(k for k, _ in META_FIELD_OPTIONS)
DEFAULT_META_FIELDS: tuple[str, ...] = ("source", "title", "kind", "time", "chars", "lines")


@dataclass
class ClipboardStyleConfig:
    body_max_lines: int = 3
    body_wrap: bool = True
    body_font_size: int = 0  # 0 = follow base font size
    body_line_spacing: int = 2
    body_color: str = ""  # "" = follow theme.text, or "#RRGGBB"
    meta_font_size: int = 0  # 0 = auto (body - 3)
    meta_color: str = ""  # "" = follow theme.text_muted, or "#RRGGBB"
    meta_separator: str = " · "
    meta_fields: list[str] = field(default_factory=lambda: list(DEFAULT_META_FIELDS))
    clip_group_badge: bool = True
    tooltip_max_chars: int = 2000  # 0 = up to 20000 safety cap


@dataclass
class ClipGroup:
    id: str
    name: str
    icon: str = "tools"
    color: str = "accent"


@dataclass
class ClipItem:
    title: str
    content: str
    group: str = "common"
    keywords: str = ""
    enabled: bool = True


@dataclass
class ClipboardConfig:
    enabled: bool = True
    hotkey: str = ""  # optional standalone global hotkey; j+tab is bound in enhancements.toml
    dock: str = "right"  # "left" | "right"
    width: int = 440
    height_percent: int = 88  # 40..100 (% of active monitor work area)
    auto_hide_on_blur: bool = True
    max_history: int = 500
    merge_separator: str = "\n"
    font_size: int = 0  # 0 = follow KeyDeck global UI font size
    exclude_processes: list[str] = field(
        default_factory=lambda: ["keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe"]
    )
    style: ClipboardStyleConfig = field(default_factory=ClipboardStyleConfig)


def default_clip_groups() -> list[ClipGroup]:
    return [
        ClipGroup("common", "常用文本", "tools", "accent"),
        ClipGroup("code", "代码片段", "dev", "cyan"),
        ClipGroup("work", "工作模板", "config", "purple"),
    ]


def load_clipboard_config(path: Path) -> ClipboardConfig:
    if not path.exists():
        cfg = ClipboardConfig()
        save_clipboard_config(cfg, path)
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ClipboardConfig()

    sec = data.get("clipboard", {})
    dock = str(sec.get("dock", "right")).strip().lower()
    if dock not in ("left", "right"):
        dock = "right"
    raw_excl = sec.get("exclude_processes", [])
    excl = [str(x).strip().lower() for x in raw_excl if str(x).strip()] if isinstance(raw_excl, list) else []

    st_sec = sec.get("style", {}) if isinstance(sec.get("style"), dict) else {}
    raw_fields = st_sec.get("meta_fields")
    if isinstance(raw_fields, list):
        m_fields = [str(f).strip() for f in raw_fields if str(f).strip() in VALID_META_FIELDS]
    else:
        m_fields = list(DEFAULT_META_FIELDS)
    style = ClipboardStyleConfig(
        body_max_lines=max(1, min(8, int(st_sec.get("body_max_lines", 3)))),
        body_wrap=bool(st_sec.get("body_wrap", True)),
        body_font_size=max(0, min(28, int(st_sec.get("body_font_size", 0)))),
        body_line_spacing=max(0, min(12, int(st_sec.get("body_line_spacing", 2)))),
        body_color=str(st_sec.get("body_color", "")).strip(),
        meta_font_size=max(0, min(24, int(st_sec.get("meta_font_size", 0)))),
        meta_color=str(st_sec.get("meta_color", "")).strip(),
        meta_separator=str(st_sec.get("meta_separator", " · ")),
        meta_fields=m_fields,
        clip_group_badge=bool(st_sec.get("clip_group_badge", True)),
        tooltip_max_chars=max(0, min(20000, int(st_sec.get("tooltip_max_chars", 2000)))),
    )
    return ClipboardConfig(
        enabled=bool(sec.get("enabled", True)),
        hotkey=str(sec.get("hotkey", "")).strip(),
        dock=dock,
        width=max(320, min(900, int(sec.get("width", 440)))),
        height_percent=max(40, min(100, int(sec.get("height_percent", 88)))),
        auto_hide_on_blur=bool(sec.get("auto_hide_on_blur", True)),
        max_history=max(50, min(5000, int(sec.get("max_history", 500)))),
        merge_separator=str(sec.get("merge_separator", "\n")),
        font_size=max(0, min(28, int(sec.get("font_size", 0)))),
        exclude_processes=excl,
        style=style,
    )


def save_clipboard_config(cfg: ClipboardConfig, path: Path) -> None:
    st = cfg.style
    lines = [
        "# KeyDeck 剪贴板管理器设置 (TOML)",
        "",
        "[clipboard]",
        f"enabled = {_toml_val(bool(cfg.enabled))}",
        f"hotkey = {_toml_val(cfg.hotkey)}",
        f"dock = {_toml_val(cfg.dock)}",
        f"width = {_toml_val(int(cfg.width))}",
        f"height_percent = {_toml_val(int(cfg.height_percent))}",
        f"auto_hide_on_blur = {_toml_val(bool(cfg.auto_hide_on_blur))}",
        f"max_history = {_toml_val(int(cfg.max_history))}",
        f"merge_separator = {_toml_val(cfg.merge_separator)}",
        f"font_size = {_toml_val(int(cfg.font_size))}",
        f"exclude_processes = {_toml_val(list(cfg.exclude_processes))}",
        "",
        "[clipboard.style]",
        f"body_max_lines = {_toml_val(int(st.body_max_lines))}",
        f"body_wrap = {_toml_val(bool(st.body_wrap))}",
        f"body_font_size = {_toml_val(int(st.body_font_size))}",
        f"body_line_spacing = {_toml_val(int(st.body_line_spacing))}",
        f"body_color = {_toml_val(st.body_color)}",
        f"meta_font_size = {_toml_val(int(st.meta_font_size))}",
        f"meta_color = {_toml_val(st.meta_color)}",
        f"meta_separator = {_toml_val(st.meta_separator)}",
        f"meta_fields = {_toml_val(list(st.meta_fields))}",
        f"clip_group_badge = {_toml_val(bool(st.clip_group_badge))}",
        f"tooltip_max_chars = {_toml_val(int(st.tooltip_max_chars))}",
        "",
    ]
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def load_clips(path: Path) -> tuple[list[ClipGroup], list[ClipItem]]:
    if not path.exists():
        grps = default_clip_groups()
        save_clips(grps, [], path)
        return grps, []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default_clip_groups(), []

    raw_groups = data.get("groups")
    if isinstance(raw_groups, list) and raw_groups:
        groups = [
            ClipGroup(
                id=str(g.get("id", "common")).strip(),
                name=str(g.get("name", g.get("id", "未分组"))).strip(),
                icon=str(g.get("icon", "tools")).strip(),
                color=str(g.get("color", "accent")).strip(),
            )
            for g in raw_groups
            if isinstance(g, dict) and str(g.get("id", "")).strip()
        ]
    else:
        groups = default_clip_groups()

    items: list[ClipItem] = []
    for it in data.get("clips", []):
        if isinstance(it, dict) and (str(it.get("title", "")).strip() or str(it.get("content", ""))):
            items.append(
                ClipItem(
                    title=str(it.get("title", "")).strip() or "未命名片段",
                    content=str(it.get("content", "")),
                    group=str(it.get("group", "common")).strip() or "common",
                    keywords=str(it.get("keywords", "")).strip(),
                    enabled=bool(it.get("enabled", True)),
                )
            )
    return groups, items


def save_clips(groups: list[ClipGroup], items: list[ClipItem], path: Path) -> None:
    lines = ["# KeyDeck 剪贴板常用分组与固定片段 (TOML)"]
    for g in groups:
        lines.extend([
            "",
            "[[groups]]",
            f"id = {_toml_val(g.id)}",
            f"name = {_toml_val(g.name)}",
            f"icon = {_toml_val(g.icon)}",
            f"color = {_toml_val(g.color)}",
        ])
    for it in items:
        lines.extend([
            "",
            "[[clips]]",
            f"title = {_toml_val(it.title)}",
            f"group = {_toml_val(it.group)}",
            f"content = {_toml_val(it.content)}",
        ])
        if it.keywords:
            lines.append(f"keywords = {_toml_val(it.keywords)}")
        if not it.enabled:
            lines.append(f"enabled = {_toml_val(False)}")
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
