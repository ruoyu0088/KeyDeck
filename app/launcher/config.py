"""TOML persistence for KeyDeck Launcher (launcher.toml, favorites.toml, win_settings.toml, mru)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config_store import deep_merge_dicts, merge_table_list, read_toml_dict
from ..core.toml_config import _toml_key, _toml_val


@dataclass
class ScanDirSpec:
    path: str
    max_depth: int = 2
    enabled: bool = True


@dataclass
class OpenerRule:
    id: str
    name: str
    match: list[str] = field(default_factory=list)  # e.g. ["dir"] or [".toml", ".conf"]
    program: str = ""
    args: str = "{path}"
    enabled: bool = True
    source: str = field(default="local", compare=False)  # "repo" | "local" (not serialized)


@dataclass
class LauncherGroup:
    id: str
    name: str
    icon: str = "tools"
    color: str = "accent"


@dataclass
class FavoriteAction:
    """Custom sub-action under a FavoriteItem (``[[items.actions]]`` in favorites.toml)."""

    name: str
    command: str
    subtitle: str = ""
    keywords: str = ""
    ask_args: bool = False
    args_hint: str = ""
    admin: bool = False
    opener: str = ""


@dataclass
class FavoriteItem:
    name: str
    command: str
    group: str = "tools"
    subtitle: str = ""
    keywords: str = ""
    enabled: bool = True
    opener: str = ""  # "" = auto by type, "system" = force OS default, or OpenerRule.id
    ask_args: bool = False  # True -> pressing '/' enters direct argument input for this favorite
    args_hint: str = ""
    actions: list[FavoriteAction] = field(default_factory=list)
    source: str = field(default="local", compare=False)  # "repo" | "local" (not serialized)


@dataclass
class WinSettingItem:
    name: str
    command: str
    keywords: str = ""
    enabled: bool = True
    source: str = field(default="local", compare=False)  # "repo" | "local" (not serialized)


@dataclass
class ExternalCommandOverride:
    """Local per-command override stored in ``configs.local/external_commands.toml``."""

    enabled: bool = True
    focus: bool = True


@dataclass
class ExternalCommandsOverrides:
    """Local overrides for externally registered imgui-kit app commands."""

    apps: dict[str, bool] = field(default_factory=dict)  # app_id -> enabled (default True)
    commands: dict[str, ExternalCommandOverride] = field(default_factory=dict)  # "app_id:cmd_id" -> override

    def is_app_enabled(self, app_id: str) -> bool:
        return bool(self.apps.get(app_id, True))

    def get_command(self, app_id: str, cmd_id: str) -> ExternalCommandOverride:
        return self.commands.get(f"{app_id}:{cmd_id}", ExternalCommandOverride())

    def set_app_enabled(self, app_id: str, enabled: bool) -> None:
        if enabled:
            self.apps.pop(app_id, None)
        else:
            self.apps[app_id] = False

    def set_command(self, app_id: str, cmd_id: str, *, enabled: bool | None = None, focus: bool | None = None) -> None:
        key = f"{app_id}:{cmd_id}"
        cur = self.commands.get(key, ExternalCommandOverride())
        new_en = cur.enabled if enabled is None else bool(enabled)
        new_fo = cur.focus if focus is None else bool(focus)
        if new_en and new_fo:
            self.commands.pop(key, None)
        else:
            self.commands[key] = ExternalCommandOverride(enabled=new_en, focus=new_fo)

    def reset_app(self, app_id: str) -> None:
        self.apps.pop(app_id, None)
        prefix = f"{app_id}:"
        for k in [k for k in self.commands if k.startswith(prefix)]:
            self.commands.pop(k, None)


@dataclass
class LauncherConfig:
    enabled: bool = True
    hotkey: str = "pause"
    commander_prefix: str = "c"
    win_settings_prefix: str = "s"
    apps_prefix: str = "p"
    favorites_prefix: str = "f"
    windows_prefix: str = "w"
    external_prefix: str = "a"
    mix_commander_without_prefix: bool = True
    mix_windows_without_prefix: bool = True
    mix_external_without_prefix: bool = True
    clipboard_args_limit: int = 30
    auto_hide_on_blur: bool = True
    max_results: int = 30
    font_size: int = 0  # 0 = follow KeyDeck global UI font size; 12..28 = custom px
    width: int = 760
    height: int = 500
    extensions: list[str] = field(default_factory=lambda: [".exe", ".lnk", ".bat", ".cmd"])
    exclude_keywords: list[str] = field(
        default_factory=lambda: ["uninstall", "unins000", "setup", "installer", "update", "updater", "helper", "crash"]
    )
    scan_dirs: list[ScanDirSpec] = field(default_factory=list)
    openers: list[OpenerRule] = field(default_factory=list)


def default_groups() -> list[LauncherGroup]:
    return [
        LauncherGroup("folder", "常用文件夹", "folder", "amber"),
        LauncherGroup("config", "配置相关", "config", "purple"),
        LauncherGroup("dev", "开发相关", "dev", "cyan"),
        LauncherGroup("tools", "效率工具", "tools", "accent"),
        LauncherGroup("device", "硬件桌面", "device", "teal"),
    ]


def _parse_launcher_config_dict(data: dict) -> LauncherConfig:
    sec = data.get("launcher", {})
    if not isinstance(sec, dict):
        sec = {}
    raw_dirs = data.get("scan_dirs", [])
    dirs: list[ScanDirSpec] = []
    if isinstance(raw_dirs, list):
        for d in raw_dirs:
            if isinstance(d, dict) and str(d.get("path", "")).strip():
                dirs.append(
                    ScanDirSpec(
                        path=str(d["path"]).strip(),
                        max_depth=max(1, min(6, int(d.get("max_depth", 2)))),
                        enabled=bool(d.get("enabled", True)),
                    )
                )
    raw_openers = data.get("openers", [])
    openers: list[OpenerRule] = []
    if isinstance(raw_openers, list):
        for o in raw_openers:
            if isinstance(o, dict) and str(o.get("id", "")).strip() and str(o.get("program", "")).strip():
                raw_m = o.get("match", [])
                matches = [str(x).strip().lower() for x in raw_m if str(x).strip()] if isinstance(raw_m, list) else []
                openers.append(
                    OpenerRule(
                        id=str(o["id"]).strip(),
                        name=str(o.get("name", o["id"])).strip(),
                        match=matches,
                        program=str(o["program"]).strip(),
                        args=str(o.get("args", "{path}")).strip() or "{path}",
                        enabled=bool(o.get("enabled", True)),
                        source=str(o.get("_source", "repo")),
                    )
                )
    return LauncherConfig(
        enabled=bool(sec.get("enabled", True)),
        hotkey=str(sec.get("hotkey", "pause")).strip() or "pause",
        commander_prefix=str(sec.get("commander_prefix", "c")).strip() or "c",
        win_settings_prefix=str(sec.get("win_settings_prefix", "s")).strip() or "s",
        apps_prefix=str(sec.get("apps_prefix", "p")).strip() or "p",
        favorites_prefix=str(sec.get("favorites_prefix", "f")).strip() or "f",
        windows_prefix=str(sec.get("windows_prefix", "w")).strip() or "w",
        external_prefix=str(sec.get("external_prefix", "a")).strip() or "a",
        mix_commander_without_prefix=bool(sec.get("mix_commander_without_prefix", True)),
        mix_windows_without_prefix=bool(sec.get("mix_windows_without_prefix", True)),
        mix_external_without_prefix=bool(sec.get("mix_external_without_prefix", True)),
        clipboard_args_limit=max(5, min(200, int(sec.get("clipboard_args_limit", 30)))),
        auto_hide_on_blur=bool(sec.get("auto_hide_on_blur", True)),
        max_results=max(8, min(100, int(sec.get("max_results", 30)))),
        font_size=max(0, min(28, int(sec.get("font_size", 0)))),
        width=max(480, min(1400, int(sec.get("width", 760)))),
        height=max(320, min(1000, int(sec.get("height", 500)))),
        extensions=[str(x).lower() for x in sec.get("extensions", [".exe", ".lnk", ".bat", ".cmd"])],
        exclude_keywords=[str(x).lower() for x in sec.get("exclude_keywords", [])],
        scan_dirs=dirs,
        openers=openers,
    )


def load_launcher_config(path: Path) -> LauncherConfig:
    if not path.exists():
        cfg = LauncherConfig(
            scan_dirs=[
                ScanDirSpec(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs", 3, True),
                ScanDirSpec(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs", 3, True),
                ScanDirSpec(r"C:\portable_apps", 2, True),
            ]
        )
        save_launcher_config(cfg, path)
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return LauncherConfig()
    return _parse_launcher_config_dict(data)


def load_launcher_config_merged(repo_path: Path | None, local_path: Path | None) -> LauncherConfig:
    has_repo = repo_path is not None and repo_path.exists()
    has_local = local_path is not None and local_path.exists()
    if not has_repo and not has_local:
        target = local_path or repo_path
        if target is not None:
            return load_launcher_config(target)
        return LauncherConfig()
    base = read_toml_dict(repo_path) if has_repo and repo_path is not None else {}
    over = read_toml_dict(local_path) if has_local and local_path is not None else {}
    merged = {
        "launcher": deep_merge_dicts(
            base.get("launcher", {}) if isinstance(base.get("launcher"), dict) else {},
            over.get("launcher", {}) if isinstance(over.get("launcher"), dict) else {},
        ),
        "scan_dirs": merge_table_list(
            base.get("scan_dirs", []) if isinstance(base.get("scan_dirs"), list) else [],
            over.get("scan_dirs", []) if isinstance(over.get("scan_dirs"), list) else [],
            lambda d: str(d.get("path", "")).strip().lower() or None,
        ),
        "openers": merge_table_list(
            [
                {**o, "_source": "repo"}
                for o in (base.get("openers", []) if isinstance(base.get("openers"), list) else [])
                if isinstance(o, dict)
            ],
            [
                {**o, "_source": "local"}
                for o in (over.get("openers", []) if isinstance(over.get("openers"), list) else [])
                if isinstance(o, dict)
            ],
            lambda o: str(o.get("id", "")).strip().lower() or None,
        ),
    }
    return _parse_launcher_config_dict(merged)


def save_launcher_config_delta(cfg: LauncherConfig, repo_path: Path | None, local_path: Path) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve() or not repo_path.exists():
        save_launcher_config(cfg, local_path)
        return
    base = load_launcher_config(repo_path)
    scalar_fields = [
        ("enabled", bool(cfg.enabled), bool(base.enabled)),
        ("hotkey", cfg.hotkey, base.hotkey),
        ("commander_prefix", cfg.commander_prefix, base.commander_prefix),
        ("win_settings_prefix", cfg.win_settings_prefix, base.win_settings_prefix),
        ("apps_prefix", cfg.apps_prefix, base.apps_prefix),
        ("favorites_prefix", cfg.favorites_prefix, base.favorites_prefix),
        ("windows_prefix", cfg.windows_prefix, base.windows_prefix),
        ("external_prefix", cfg.external_prefix, base.external_prefix),
        ("mix_commander_without_prefix", bool(cfg.mix_commander_without_prefix), bool(base.mix_commander_without_prefix)),
        ("mix_windows_without_prefix", bool(cfg.mix_windows_without_prefix), bool(base.mix_windows_without_prefix)),
        ("mix_external_without_prefix", bool(cfg.mix_external_without_prefix), bool(base.mix_external_without_prefix)),
        ("clipboard_args_limit", int(cfg.clipboard_args_limit), int(base.clipboard_args_limit)),
        ("auto_hide_on_blur", bool(cfg.auto_hide_on_blur), bool(base.auto_hide_on_blur)),
        ("max_results", int(cfg.max_results), int(base.max_results)),
        ("font_size", int(cfg.font_size), int(base.font_size)),
        ("width", int(cfg.width), int(base.width)),
        ("height", int(cfg.height), int(base.height)),
        ("extensions", list(cfg.extensions), list(base.extensions)),
        ("exclude_keywords", list(cfg.exclude_keywords), list(base.exclude_keywords)),
    ]
    diff_scalars = [(k, v) for k, v, bv in scalar_fields if v != bv]

    base_dirs = {d.path.strip().lower(): d for d in base.scan_dirs}
    cur_dir_keys = set()
    delta_dirs: list[ScanDirSpec] = []
    for d in cfg.scan_dirs:
        k = d.path.strip().lower()
        cur_dir_keys.add(k)
        if base_dirs.get(k) != d:
            delta_dirs.append(d)
    for k, bd in base_dirs.items():
        if k not in cur_dir_keys and bd.enabled:
            delta_dirs.append(ScanDirSpec(path=bd.path, max_depth=bd.max_depth, enabled=False))

    local_openers = [o for o in cfg.openers if o.source != "repo"]
    local_op_keys = {o.id.strip().lower() for o in local_openers}
    repo_openers_target: list[OpenerRule] = []
    seen_op_keys: set[str] = set()
    for o in cfg.openers:
        if o.source == "repo":
            k = o.id.strip().lower()
            seen_op_keys.add(k)
            repo_openers_target.append(o)
    for bo in base.openers:
        k = bo.id.strip().lower()
        if k in local_op_keys and k not in seen_op_keys:
            repo_openers_target.append(bo)
            seen_op_keys.add(k)
    if repo_openers_target != base.openers:
        base.openers = repo_openers_target
        save_launcher_config(base, repo_path)
    delta_openers = local_openers

    if not diff_scalars and not delta_dirs and not delta_openers:
        local_path.unlink(missing_ok=True)
        return

    lines = ["# KeyDeck 启动器本地叠加设置（仅保存与 configs/launcher.toml 的差异）"]
    if diff_scalars:
        lines.extend(["", "[launcher]"])
        for k, v in diff_scalars:
            lines.append(f"{k} = {_toml_val(v)}")
    for d in delta_dirs:
        lines.extend([
            "",
            "[[scan_dirs]]",
            f"path = {_toml_val(d.path)}",
            f"max_depth = {_toml_val(int(d.max_depth))}",
            f"enabled = {_toml_val(bool(d.enabled))}",
        ])
    for o in delta_openers:
        lines.extend([
            "",
            "[[openers]]",
            f"id = {_toml_val(o.id)}",
            f"name = {_toml_val(o.name)}",
            f"match = {_toml_val(list(o.match))}",
            f"program = {_toml_val(o.program)}",
            f"args = {_toml_val(o.args)}",
            f"enabled = {_toml_val(bool(o.enabled))}",
        ])
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_text(text, encoding="utf-8")


def save_launcher_config(cfg: LauncherConfig, path: Path) -> None:
    lines = [
        "# KeyDeck 启动器设置 (TOML)",
        "",
        "[launcher]",
        f"enabled = {_toml_val(bool(cfg.enabled))}",
        f"hotkey = {_toml_val(cfg.hotkey)}",
        f"commander_prefix = {_toml_val(cfg.commander_prefix)}",
        f"win_settings_prefix = {_toml_val(cfg.win_settings_prefix)}",
        f"apps_prefix = {_toml_val(cfg.apps_prefix)}",
        f"favorites_prefix = {_toml_val(cfg.favorites_prefix)}",
        f"windows_prefix = {_toml_val(cfg.windows_prefix)}",
        f"external_prefix = {_toml_val(cfg.external_prefix)}",
        f"mix_commander_without_prefix = {_toml_val(bool(cfg.mix_commander_without_prefix))}",
        f"mix_windows_without_prefix = {_toml_val(bool(cfg.mix_windows_without_prefix))}",
        f"mix_external_without_prefix = {_toml_val(bool(cfg.mix_external_without_prefix))}",
        f"clipboard_args_limit = {_toml_val(int(cfg.clipboard_args_limit))}",
        f"auto_hide_on_blur = {_toml_val(bool(cfg.auto_hide_on_blur))}",
        f"max_results = {_toml_val(int(cfg.max_results))}",
        f"font_size = {_toml_val(int(cfg.font_size))}",
        f"width = {_toml_val(int(cfg.width))}",
        f"height = {_toml_val(int(cfg.height))}",
        f"extensions = {_toml_val(list(cfg.extensions))}",
        f"exclude_keywords = {_toml_val(list(cfg.exclude_keywords))}",
    ]
    for d in cfg.scan_dirs:
        lines.extend([
            "",
            "[[scan_dirs]]",
            f"path = {_toml_val(d.path)}",
            f"max_depth = {_toml_val(int(d.max_depth))}",
            f"enabled = {_toml_val(bool(d.enabled))}",
        ])
    for o in cfg.openers:
        lines.extend([
            "",
            "[[openers]]",
            f"id = {_toml_val(o.id)}",
            f"name = {_toml_val(o.name)}",
            f"match = {_toml_val(list(o.match))}",
            f"program = {_toml_val(o.program)}",
            f"args = {_toml_val(o.args)}",
            f"enabled = {_toml_val(bool(o.enabled))}",
        ])
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

def _parse_favorites_dict(data: dict, *, default_source: str = "repo") -> tuple[list[LauncherGroup], list[FavoriteItem]]:
    raw_groups = data.get("groups")
    if isinstance(raw_groups, list) and raw_groups:
        groups = [
            LauncherGroup(
                id=str(g.get("id", "tools")).strip(),
                name=str(g.get("name", g.get("id", "未分组"))).strip(),
                icon=str(g.get("icon", "tools")).strip(),
                color=str(g.get("color", "accent")).strip(),
            )
            for g in raw_groups
            if isinstance(g, dict) and str(g.get("id", "")).strip()
        ]
    else:
        groups = default_groups()

    items: list[FavoriteItem] = []
    for it in data.get("items", []):
        if isinstance(it, dict) and str(it.get("name", "")).strip():
            raw_actions = it.get("actions", [])
            parsed_actions: list[FavoriteAction] = []
            if isinstance(raw_actions, list):
                for act in raw_actions:
                    if isinstance(act, dict) and str(act.get("name", "")).strip() and str(act.get("command", "")).strip():
                        parsed_actions.append(
                            FavoriteAction(
                                name=str(act["name"]).strip(),
                                command=str(act["command"]).strip(),
                                subtitle=str(act.get("subtitle", "")).strip(),
                                keywords=str(act.get("keywords", "")).strip(),
                                ask_args=bool(act.get("ask_args", False)),
                                args_hint=str(act.get("args_hint", "")).strip(),
                                admin=bool(act.get("admin", False)),
                                opener=str(act.get("opener", "")).strip(),
                            )
                        )
            items.append(
                FavoriteItem(
                    name=str(it["name"]).strip(),
                    command=str(it.get("command", "")).strip(),
                    group=str(it.get("group", "tools")).strip() or "tools",
                    subtitle=str(it.get("subtitle", "")).strip(),
                    keywords=str(it.get("keywords", "")).strip(),
                    enabled=bool(it.get("enabled", True)),
                    opener=str(it.get("opener", "")).strip(),
                    ask_args=bool(it.get("ask_args", False)),
                    args_hint=str(it.get("args_hint", "")).strip(),
                    actions=parsed_actions,
                    source=str(it.get("_source", default_source)),
                )
            )
    return groups, items


def load_favorites(path: Path) -> tuple[list[LauncherGroup], list[FavoriteItem]]:
    if not path.exists():
        return default_groups(), []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default_groups(), []
    return _parse_favorites_dict(data, default_source="repo")


def load_favorites_merged(
    repo_path: Path | None,
    local_path: Path | None,
) -> tuple[list[LauncherGroup], list[FavoriteItem]]:
    base = read_toml_dict(repo_path) if repo_path is not None and repo_path.exists() else {}
    over = read_toml_dict(local_path) if local_path is not None and local_path.exists() else {}
    if not base and not over:
        return default_groups(), []
    base_items = [
        {**it, "_source": "repo"}
        for it in (base.get("items", []) if isinstance(base.get("items"), list) else [])
        if isinstance(it, dict)
    ]
    over_items = [
        {**it, "_source": "local"}
        for it in (over.get("items", []) if isinstance(over.get("items"), list) else [])
        if isinstance(it, dict)
    ]
    merged = {
        "groups": merge_table_list(
            base.get("groups", []) if isinstance(base.get("groups"), list) else [],
            over.get("groups", []) if isinstance(over.get("groups"), list) else [],
            lambda g: str(g.get("id", "")).strip().lower() or None,
        ),
        "items": merge_table_list(
            base_items,
            over_items,
            lambda it: (
                (str(it.get("group", "tools")).strip().lower() or "tools", str(it.get("name", "")).strip().lower())
                if str(it.get("name", "")).strip()
                else None
            ),
        ),
    }
    return _parse_favorites_dict(merged)


def save_favorites_delta(
    groups: list[LauncherGroup],
    items: list[FavoriteItem],
    repo_path: Path | None,
    local_path: Path,
) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve():
        save_favorites(groups, items, local_path)
        return
    base_groups, base_items = load_favorites(repo_path) if repo_path.exists() else (default_groups(), [])
    base_g_map = {g.id.lower(): g for g in base_groups}
    delta_groups = [g for g in groups if base_g_map.get(g.id.lower()) != g]

    def _key(it: FavoriteItem) -> tuple[str, str]:
        return (it.group.strip().lower() or "tools", it.name.strip().lower())

    local_items = [it for it in items if it.source != "repo"]
    local_keys = {_key(it) for it in local_items}

    repo_items_target: list[FavoriteItem] = []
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
        save_favorites(base_groups if base_groups else groups, repo_items_target, repo_path)

    if not delta_groups and not local_items:
        local_path.unlink(missing_ok=True)
        return
    save_favorites(delta_groups, local_items, local_path)


def save_favorites(groups: list[LauncherGroup], items: list[FavoriteItem], path: Path) -> None:
    lines = ["# KeyDeck 自定义启动项与分组配置 (TOML)"]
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
            "[[items]]",
            f"name = {_toml_val(it.name)}",
            f"subtitle = {_toml_val(it.subtitle)}",
            f"group = {_toml_val(it.group)}",
            f"command = {_toml_val(it.command)}",
            f"keywords = {_toml_val(it.keywords)}",
        ])
        if it.opener:
            lines.append(f"opener = {_toml_val(it.opener)}")
        if it.ask_args:
            lines.append("ask_args = true")
        if it.args_hint:
            lines.append(f"args_hint = {_toml_val(it.args_hint)}")
        lines.append(f"enabled = {_toml_val(bool(it.enabled))}")
        for act in it.actions:
            lines.extend([
                "",
                "  [[items.actions]]",
                f"  name = {_toml_val(act.name)}",
                f"  command = {_toml_val(act.command)}",
            ])
            if act.subtitle:
                lines.append(f"  subtitle = {_toml_val(act.subtitle)}")
            if act.keywords:
                lines.append(f"  keywords = {_toml_val(act.keywords)}")
            if act.ask_args:
                lines.append("  ask_args = true")
            if act.args_hint:
                lines.append(f"  args_hint = {_toml_val(act.args_hint)}")
            if act.admin:
                lines.append("  admin = true")
            if act.opener:
                lines.append(f"  opener = {_toml_val(act.opener)}")
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

def _parse_win_settings_dict(data: dict, *, default_source: str = "repo") -> list[WinSettingItem]:
    items: list[WinSettingItem] = []
    for it in data.get("items", []):
        if isinstance(it, dict) and str(it.get("name", "")).strip():
            items.append(
                WinSettingItem(
                    name=str(it["name"]).strip(),
                    command=str(it.get("command", "")).strip(),
                    keywords=str(it.get("keywords", "")).strip(),
                    enabled=bool(it.get("enabled", True)),
                    source=str(it.get("_source", default_source)),
                )
            )
    return items


def load_win_settings(path: Path) -> list[WinSettingItem]:
    if not path.exists():
        return []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    return _parse_win_settings_dict(data, default_source="repo")


def load_win_settings_merged(repo_path: Path | None, local_path: Path | None) -> list[WinSettingItem]:
    base = read_toml_dict(repo_path) if repo_path is not None and repo_path.exists() else {}
    over = read_toml_dict(local_path) if local_path is not None and local_path.exists() else {}
    if not base and not over:
        return []
    base_items = [
        {**it, "_source": "repo"}
        for it in (base.get("items", []) if isinstance(base.get("items"), list) else [])
        if isinstance(it, dict)
    ]
    over_items = [
        {**it, "_source": "local"}
        for it in (over.get("items", []) if isinstance(over.get("items"), list) else [])
        if isinstance(it, dict)
    ]
    merged = {
        "items": merge_table_list(
            base_items,
            over_items,
            lambda it: str(it.get("name", "")).strip().lower() or None,
        )
    }
    return _parse_win_settings_dict(merged)


def save_win_settings_delta(
    items: list[WinSettingItem],
    repo_path: Path | None,
    local_path: Path,
) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve():
        save_win_settings(items, local_path)
        return
    base_items = load_win_settings(repo_path) if repo_path.exists() else []
    local_items = [it for it in items if it.source != "repo"]
    local_keys = {it.name.strip().lower() for it in local_items}

    repo_items_target: list[WinSettingItem] = []
    seen_repo_keys: set[str] = set()
    for it in items:
        if it.source == "repo":
            k = it.name.strip().lower()
            seen_repo_keys.add(k)
            repo_items_target.append(it)
    for bit in base_items:
        k = bit.name.strip().lower()
        if k in local_keys and k not in seen_repo_keys:
            repo_items_target.append(bit)
            seen_repo_keys.add(k)

    if repo_items_target != base_items:
        save_win_settings(repo_items_target, repo_path)

    if not local_items:
        local_path.unlink(missing_ok=True)
        return
    save_win_settings(local_items, local_path)


def save_win_settings(items: list[WinSettingItem], path: Path) -> None:
    lines = ["# KeyDeck Windows 常用系统设置直达清单 (TOML)"]
    for it in items:
        lines.extend([
            "",
            "[[items]]",
            f"name = {_toml_val(it.name)}",
            f"command = {_toml_val(it.command)}",
            f"keywords = {_toml_val(it.keywords)}",
            f"enabled = {_toml_val(bool(it.enabled))}",
        ])
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

def load_mru(path: Path) -> dict[str, int]:
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        sec = data.get("counts", {})
        if isinstance(sec, dict):
            return {str(k): int(v) for k, v in sec.items()}
    except Exception:
        pass
    return {}


def save_mru(counts: dict[str, int], path: Path) -> None:
    lines = ["# KeyDeck 启动器使用频次记录", "", "[counts]"]
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:300]:
        lines.append(f"{_toml_key(k)} = {_toml_val(int(v))}")
    lines.append("")
    text = "\n".join(lines)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def load_topmost(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        sec = data.get("topmost", {})
        if isinstance(sec, dict):
            return {str(k).strip().lower(): str(v).strip() for k, v in sec.items() if str(k).strip() and str(v).strip()}
    except Exception:
        pass
    return {}


def load_topmost_merged(repo_path: Path | None, local_path: Path | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if repo_path is not None and repo_path.exists():
        out.update(load_topmost(repo_path))
    if local_path is not None and local_path.exists():
        out.update(load_topmost(local_path))
    return out


def save_topmost_delta(topmost: dict[str, str], repo_path: Path | None, local_path: Path) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve() or not repo_path.exists():
        save_topmost(topmost, local_path)
        return
    base = load_topmost(repo_path)
    delta = {k: v for k, v in topmost.items() if base.get(k) != v}
    if not delta:
        local_path.unlink(missing_ok=True)
        return
    save_topmost(delta, local_path)


def save_topmost(topmost: dict[str, str], path: Path) -> None:
    lines = [
        "# KeyDeck 启动器查询置顶规则 (Set as topmost for this query)",
        "# 格式：\"查询关键词\" = \"项目 ID\"（空查询用 \"*\" 表示）",
        "",
        "[topmost]",
    ]
    for q, item_id in sorted(topmost.items()):
        q_clean = str(q).strip().lower()
        id_clean = str(item_id).strip()
        if q_clean and id_clean:
            lines.append(f"{_toml_key(q_clean)} = {_toml_val(id_clean)}")
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def load_external_command_overrides(path: Path) -> ExternalCommandsOverrides:
    """Load local external-command overrides (enabled/focus) from ``external_commands.toml``."""
    out = ExternalCommandsOverrides()
    if not path.exists():
        return out
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return out
    raw_apps = data.get("apps", {})
    if isinstance(raw_apps, dict):
        for app_id, sec in raw_apps.items():
            if isinstance(sec, dict) and "enabled" in sec:
                if not bool(sec["enabled"]):
                    out.apps[str(app_id)] = False
    raw_cmds = data.get("commands", {})
    if isinstance(raw_cmds, dict):
        for key, sec in raw_cmds.items():
            if not isinstance(sec, dict):
                continue
            en = bool(sec.get("enabled", True))
            fo = bool(sec.get("focus", True))
            if not (en and fo):
                out.commands[str(key)] = ExternalCommandOverride(enabled=en, focus=fo)
    return out


def save_external_command_overrides(overrides: ExternalCommandsOverrides, path: Path) -> None:
    """Save only non-default overrides to ``configs.local/external_commands.toml``."""
    disabled_apps = sorted(k for k, v in overrides.apps.items() if not v)
    custom_cmds = sorted(
        (k, ov) for k, ov in overrides.commands.items() if not (ov.enabled and ov.focus)
    )
    if not disabled_apps and not custom_cmds:
        path.unlink(missing_ok=True)
        return

    lines = [
        "# KeyDeck 外部应用命令本地覆盖配置 (仅保存与默认 enabled=true, focus=true 不同的项)",
    ]
    for app_id in disabled_apps:
        lines.extend([
            "",
            f"[apps.{_toml_key(app_id)}]",
            "enabled = false",
        ])
    for key, ov in custom_cmds:
        lines.extend([
            "",
            f"[commands.{_toml_key(key)}]",
            f"enabled = {_toml_val(bool(ov.enabled))}",
            f"focus = {_toml_val(bool(ov.focus))}",
        ])
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
