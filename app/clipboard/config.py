"""TOML persistence for KeyDeck Clipboard Manager (clipboard.toml & clips.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config_store import deep_merge_dicts, merge_table_list, read_toml_dict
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
    source: str = field(default="local", compare=False)  # "repo" | "local" (not serialized)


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


def _parse_clipboard_config_dict(data: dict) -> ClipboardConfig:
    sec = data.get("clipboard", {})
    if not isinstance(sec, dict):
        sec = {}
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


def load_clipboard_config(path: Path) -> ClipboardConfig:
    if not path.exists():
        cfg = ClipboardConfig()
        save_clipboard_config(cfg, path)
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ClipboardConfig()
    return _parse_clipboard_config_dict(data)


def load_clipboard_config_merged(repo_path: Path | None, local_path: Path | None) -> ClipboardConfig:
    has_repo = repo_path is not None and repo_path.exists()
    has_local = local_path is not None and local_path.exists()
    if not has_repo and not has_local:
        target = local_path or repo_path
        cfg = ClipboardConfig()
        if target is not None:
            save_clipboard_config(cfg, target)
        return cfg
    base = read_toml_dict(repo_path) if has_repo and repo_path is not None else {}
    over = read_toml_dict(local_path) if has_local and local_path is not None else {}
    return _parse_clipboard_config_dict(deep_merge_dicts(base, over))


def save_clipboard_config_delta(cfg: ClipboardConfig, repo_path: Path | None, local_path: Path) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve() or not repo_path.exists():
        save_clipboard_config(cfg, local_path)
        return
    base = load_clipboard_config(repo_path)
    top_fields = [
        ("enabled", bool(cfg.enabled), bool(base.enabled)),
        ("hotkey", cfg.hotkey, base.hotkey),
        ("dock", cfg.dock, base.dock),
        ("width", int(cfg.width), int(base.width)),
        ("height_percent", int(cfg.height_percent), int(base.height_percent)),
        ("auto_hide_on_blur", bool(cfg.auto_hide_on_blur), bool(base.auto_hide_on_blur)),
        ("max_history", int(cfg.max_history), int(base.max_history)),
        ("merge_separator", cfg.merge_separator, base.merge_separator),
        ("font_size", int(cfg.font_size), int(base.font_size)),
        ("exclude_processes", list(cfg.exclude_processes), list(base.exclude_processes)),
    ]
    st, bst = cfg.style, base.style
    style_fields = [
        ("body_max_lines", int(st.body_max_lines), int(bst.body_max_lines)),
        ("body_wrap", bool(st.body_wrap), bool(bst.body_wrap)),
        ("body_font_size", int(st.body_font_size), int(bst.body_font_size)),
        ("body_line_spacing", int(st.body_line_spacing), int(bst.body_line_spacing)),
        ("body_color", st.body_color, bst.body_color),
        ("meta_font_size", int(st.meta_font_size), int(bst.meta_font_size)),
        ("meta_color", st.meta_color, bst.meta_color),
        ("meta_separator", st.meta_separator, bst.meta_separator),
        ("meta_fields", list(st.meta_fields), list(bst.meta_fields)),
        ("clip_group_badge", bool(st.clip_group_badge), bool(bst.clip_group_badge)),
        ("tooltip_max_chars", int(st.tooltip_max_chars), int(bst.tooltip_max_chars)),
    ]
    diff_top = [(k, v) for k, v, bv in top_fields if v != bv]
    diff_st = [(k, v) for k, v, bv in style_fields if v != bv]
    if not diff_top and not diff_st:
        local_path.unlink(missing_ok=True)
        return
    lines = ["# KeyDeck 剪贴板本地叠加设置（仅保存与 configs/clipboard.toml 的差异）"]
    if diff_top:
        lines.extend(["", "[clipboard]"])
        for k, v in diff_top:
            lines.append(f"{k} = {_toml_val(v)}")
    if diff_st:
        lines.extend(["", "[clipboard.style]"])
        for k, v in diff_st:
            lines.append(f"{k} = {_toml_val(v)}")
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_text(text, encoding="utf-8")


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


def _parse_clips_dict(data: dict, *, default_source: str = "repo") -> tuple[list[ClipGroup], list[ClipItem]]:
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
                    source=str(it.get("_source", default_source)),
                )
            )
    return groups, items


def load_clips(path: Path) -> tuple[list[ClipGroup], list[ClipItem]]:
    if not path.exists():
        grps = default_clip_groups()
        save_clips(grps, [], path)
        return grps, []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default_clip_groups(), []
    return _parse_clips_dict(data, default_source="repo")


def load_clips_merged(
    repo_path: Path | None,
    local_path: Path | None,
) -> tuple[list[ClipGroup], list[ClipItem]]:
    has_repo = repo_path is not None and repo_path.exists()
    has_local = local_path is not None and local_path.exists()
    if not has_repo and not has_local:
        grps = default_clip_groups()
        target = local_path or repo_path
        if target is not None:
            save_clips(grps, [], target)
        return grps, []
    base = read_toml_dict(repo_path) if has_repo and repo_path is not None else {}
    over = read_toml_dict(local_path) if has_local and local_path is not None else {}
    base_clips = [
        {**c, "_source": "repo"}
        for c in (base.get("clips", []) if isinstance(base.get("clips"), list) else [])
        if isinstance(c, dict)
    ]
    over_clips = [
        {**c, "_source": "local"}
        for c in (over.get("clips", []) if isinstance(over.get("clips"), list) else [])
        if isinstance(c, dict)
    ]
    merged = {
        "groups": merge_table_list(
            base.get("groups", []) if isinstance(base.get("groups"), list) else [],
            over.get("groups", []) if isinstance(over.get("groups"), list) else [],
            lambda g: str(g.get("id", "")).strip().lower() or None,
        ),
        "clips": merge_table_list(
            base_clips,
            over_clips,
            lambda it: (
                (str(it.get("group", "common")).strip().lower() or "common", str(it.get("title", "")).strip().lower())
                if str(it.get("title", "")).strip()
                else None
            ),
        ),
    }
    return _parse_clips_dict(merged)


def save_clips_delta(
    groups: list[ClipGroup],
    items: list[ClipItem],
    repo_path: Path | None,
    local_path: Path,
) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve():
        save_clips(groups, items, local_path)
        return

    base_groups, base_items = load_clips(repo_path) if repo_path.exists() else (default_clip_groups(), [])
    base_g_map = {g.id.lower(): g for g in base_groups}
    delta_groups = [g for g in groups if base_g_map.get(g.id.lower()) != g]

    def _key(it: ClipItem) -> tuple[str, str]:
        return (it.group.strip().lower() or "common", it.title.strip().lower())

    orig_repo_map = {_key(it): it for it in base_items}
    local_items = [it for it in items if it.source != "repo"]
    local_keys = {_key(it) for it in local_items}

    # Build the target repo item list: explicit "repo" items + untouched repo items that are only overridden locally
    repo_items_target: list[ClipItem] = []
    seen_repo_keys: set[tuple[str, str]] = set()
    for it in items:
        if it.source == "repo":
            k = _key(it)
            seen_repo_keys.add(k)
            repo_items_target.append(it)
    for bit in base_items:
        k = _key(bit)
        if k in local_keys and k not in seen_repo_keys:
            repo_items_target.append(bit)
            seen_repo_keys.add(k)

    if repo_items_target != base_items:
        save_clips(base_groups if base_groups else groups, repo_items_target, repo_path)

    if not delta_groups and not local_items:
        local_path.unlink(missing_ok=True)
        return
    save_clips(delta_groups, local_items, local_path)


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
