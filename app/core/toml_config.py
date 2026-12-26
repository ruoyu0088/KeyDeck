"""TOML configuration persistence (stdlib tomllib read + zero-dep clean TOML writer)
and legacy JSON migration."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config_store import deep_merge_dicts, merge_table_list, read_toml_dict
from .keymap import (
    ActionSpec,
    ConfigError,
    consumer_usage_name,
    key_name,
    parse_action,
    parse_consumer_key,
    parse_key,
)


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class WindowRule:
    name: str
    enabled: bool = True
    processes: list[str] = field(default_factory=list)
    title_contains: list[str] = field(default_factory=list)
    mappings: dict[str, ActionSpec] = field(default_factory=dict)
    consumer_mappings: dict[str, ActionSpec] = field(default_factory=dict)


@dataclass
class RemapperProfile:
    name: str = "默认方案"
    remote_match: list[str] = field(default_factory=lambda: ["VID_4842&PID_0001"])
    mode_timeout_sec: float = 5.0
    default_action: str = "self"
    media_action: str = "none"
    suppress_unmapped: bool = False
    ignore_repeat: bool = True
    log_keys: bool = True
    mappings: dict[str, ActionSpec] = field(default_factory=dict)
    consumer_mappings: dict[str, ActionSpec] = field(default_factory=dict)
    window_rules: list[WindowRule] = field(default_factory=list)
    path: Path | None = None

    def get_action(self, kind: str, key_token: str, rule_index: int | None = None) -> ActionSpec | None:
        if rule_index is None:
            src = self.consumer_mappings if kind == "consumer" else self.mappings
            return src.get(key_token)
        if 0 <= rule_index < len(self.window_rules):
            rule = self.window_rules[rule_index]
            src = rule.consumer_mappings if kind == "consumer" else rule.mappings
            return src.get(key_token)
        return None

    def set_action(
        self,
        kind: str,
        key_token: str,
        spec: ActionSpec | None,
        rule_index: int | None = None,
    ) -> None:
        if rule_index is None:
            dst = self.consumer_mappings if kind == "consumer" else self.mappings
        elif 0 <= rule_index < len(self.window_rules):
            rule = self.window_rules[rule_index]
            dst = rule.consumer_mappings if kind == "consumer" else rule.mappings
        else:
            return
        if spec is None:
            dst.pop(key_token, None)
        else:
            dst[key_token] = spec


@dataclass
class AppConfig:
    active_profile: str = "default.toml"
    remapper_enabled: bool = True
    debouncer_enabled: bool = True
    debouncer_threshold_ms: int = 50
    verbose_log: bool = False


# ---------------------------------------------------------------------------
# Minimal, deterministic TOML serializer
# ---------------------------------------------------------------------------

def _toml_str(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\b", "\\b")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\f", "\\f")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'


def _toml_key(key: str) -> str:
    if key and all(ch.isalnum() or ch in ("_", "-") for ch in key):
        return key
    return _toml_str(key)


def _toml_val(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        text = f"{val:.3f}".rstrip("0").rstrip(".")
        return text if "." in text else f"{text}.0"
    if isinstance(val, str):
        return _toml_str(val)
    if isinstance(val, (list, tuple)):
        return "[" + ", ".join(_toml_val(x) for x in val) + "]"
    raise TypeError(f"Unsupported TOML value: {val!r}")


def serialize_profile_toml(profile: RemapperProfile) -> str:
    lines: list[str] = [
        "# Keyboard Studio 遥控器映射方案 (TOML)",
        "",
        "[profile]",
        f"name = {_toml_val(profile.name)}",
        "",
        "[remapper]",
        f"remote_match = {_toml_val(profile.remote_match)}",
        f"mode_timeout_sec = {_toml_val(float(profile.mode_timeout_sec))}",
        f"default_action = {_toml_val(profile.default_action)}",
        f"media_action = {_toml_val(profile.media_action)}",
        f"suppress_unmapped = {_toml_val(bool(profile.suppress_unmapped))}",
        f"ignore_repeat = {_toml_val(bool(profile.ignore_repeat))}",
        f"log_keys = {_toml_val(bool(profile.log_keys))}",
        "",
        "[mappings]",
    ]
    for k, v in profile.mappings.items():
        lines.append(f"{_toml_key(k)} = {_toml_val(v)}")

    lines.append("")
    lines.append("[consumer_mappings]")
    for k, v in profile.consumer_mappings.items():
        lines.append(f"{_toml_key(k)} = {_toml_val(v)}")

    for rule in profile.window_rules:
        lines.append("")
        lines.append("[[window_rules]]")
        lines.append(f"name = {_toml_val(rule.name)}")
        lines.append(f"enabled = {_toml_val(bool(rule.enabled))}")
        lines.append(f"processes = {_toml_val(list(rule.processes))}")
        lines.append(f"title_contains = {_toml_val(list(rule.title_contains))}")
        if rule.mappings:
            lines.append("")
            lines.append("[window_rules.mappings]")
            for k, v in rule.mappings.items():
                lines.append(f"{_toml_key(k)} = {_toml_val(v)}")
        if rule.consumer_mappings:
            lines.append("")
            lines.append("[window_rules.consumer_mappings]")
            for k, v in rule.consumer_mappings.items():
                lines.append(f"{_toml_key(k)} = {_toml_val(v)}")

    lines.append("")
    return "\n".join(lines)


def serialize_app_config_toml(cfg: AppConfig) -> str:
    lines = [
        "# Keyboard Studio 应用全局设置 (TOML)",
        "",
        "[app]",
        f"active_profile = {_toml_val(cfg.active_profile)}",
        f"remapper_enabled = {_toml_val(bool(cfg.remapper_enabled))}",
        f"verbose_log = {_toml_val(bool(cfg.verbose_log))}",
        "",
        "[debouncer]",
        f"enabled = {_toml_val(bool(cfg.debouncer_enabled))}",
        f"threshold_ms = {_toml_val(int(cfg.debouncer_threshold_ms))}",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Validation & loading
# ---------------------------------------------------------------------------

def _normalize_action_spec(value: Any, ctx: str) -> ActionSpec:
    if isinstance(value, str):
        v = value.strip()
        if not v:
            raise ConfigError(f"{ctx}: 动作不能为空")
        return v
    if isinstance(value, list):
        items: list[str] = []
        for x in value:
            if not isinstance(x, str) or not x.strip():
                raise ConfigError(f"{ctx}: 宏列表元素必须是非空字符串")
            items.append(x.strip())
        if not items:
            return "none"
        return items
    raise ConfigError(f"{ctx}: 动作必须为字符串或字符串列表")


def _parse_mapping_dict(raw: Any, kind: str, base_dir: Path | None) -> dict[str, ActionSpec]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{kind} 必须为键值表")
    out: dict[str, ActionSpec] = {}
    for src, target in raw.items():
        spec = _normalize_action_spec(target, f"{kind}.{src}")
        if kind == "consumer_mappings":
            usage = parse_consumer_key(str(src))
            canon = consumer_usage_name(usage)
        else:
            vk = parse_key(str(src))
            canon = key_name(vk)
        # Validate action syntax eagerly (do not fail if python module missing during pure parse unless base_dir given)
        parse_action(spec, base_dir=base_dir)
        out[canon] = spec
    return out


def parse_profile_dict(
    data: dict[str, Any],
    *,
    base_dir: Path | None = None,
    default_name: str = "未命名方案",
    path: Path | None = None,
) -> RemapperProfile:
    if not isinstance(data, dict):
        raise ConfigError("配置根节点必须是表/对象")

    prof_sec = data.get("profile", {})
    if not isinstance(prof_sec, dict):
        prof_sec = {}
    name = str(prof_sec.get("name") or default_name).strip() or default_name

    rem_sec = data.get("remapper", data)
    if not isinstance(rem_sec, dict):
        raise ConfigError("[remapper] 必须是表")

    remote_raw = rem_sec.get("remote_match", rem_sec.get("remote", ["VID_4842&PID_0001"]))
    if isinstance(remote_raw, str):
        remote_raw = [remote_raw]
    if not isinstance(remote_raw, list):
        raise ConfigError("remote_match 必须是字符串列表")
    remote_match = [str(x).strip() for x in remote_raw if str(x).strip()]

    try:
        timeout = float(rem_sec.get("mode_timeout_sec", 5.0))
    except (TypeError, ValueError) as exc:
        raise ConfigError("mode_timeout_sec 必须是数字") from exc
    if timeout < 0:
        raise ConfigError("mode_timeout_sec 不能小于 0")

    default_action = str(rem_sec.get("default_action") or "self").strip()
    media_action = str(rem_sec.get("media_action") or "none").strip()
    parse_action(default_action, base_dir=base_dir)
    parse_action(media_action, base_dir=base_dir)

    mappings = _parse_mapping_dict(data.get("mappings"), "mappings", base_dir)
    consumer_mappings = _parse_mapping_dict(
        data.get("consumer_mappings"), "consumer_mappings", base_dir
    )

    rules: list[WindowRule] = []
    raw_rules = data.get("window_rules", [])
    if raw_rules is None:
        raw_rules = []
    if not isinstance(raw_rules, list):
        raise ConfigError("window_rules 必须是数组")
    for idx, item in enumerate(raw_rules):
        if not isinstance(item, dict):
            raise ConfigError(f"window_rules[{idx}] 必须是表")
        r_name = str(item.get("name") or f"规则 {idx + 1}").strip()
        r_enabled = bool(item.get("enabled", True))
        procs = item.get("processes", [])
        if isinstance(procs, str):
            procs = [procs]
        titles = item.get("title_contains", [])
        if isinstance(titles, str):
            titles = [titles]
        r_maps = _parse_mapping_dict(item.get("mappings"), "mappings", base_dir)
        r_cons = _parse_mapping_dict(
            item.get("consumer_mappings"), "consumer_mappings", base_dir
        )
        rules.append(
            WindowRule(
                name=r_name,
                enabled=r_enabled,
                processes=[str(p).strip() for p in procs if str(p).strip()],
                title_contains=[str(t).strip() for t in titles if str(t).strip()],
                mappings=r_maps,
                consumer_mappings=r_cons,
            )
        )

    return RemapperProfile(
        name=name,
        remote_match=remote_match,
        mode_timeout_sec=timeout,
        default_action=default_action,
        media_action=media_action,
        suppress_unmapped=bool(rem_sec.get("suppress_unmapped", False)),
        ignore_repeat=bool(rem_sec.get("ignore_repeat", True)),
        log_keys=bool(rem_sec.get("log_keys", True)),
        mappings=mappings,
        consumer_mappings=consumer_mappings,
        window_rules=rules,
        path=path,
    )


def parse_profile_toml_text(
    text: str,
    *,
    base_dir: Path | None = None,
    default_name: str = "未命名方案",
    path: Path | None = None,
) -> RemapperProfile:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"TOML 语法错误: {exc}") from exc
    return parse_profile_dict(data, base_dir=base_dir, default_name=default_name, path=path)


def load_profile_toml(path: Path, *, base_dir: Path | list[Path] | None = None) -> RemapperProfile:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件 {path}: {exc}") from exc
    return parse_profile_toml_text(
        text,
        base_dir=base_dir if base_dir is not None else path.parent,
        default_name=path.stem,
        path=path,
    )


def load_profile_merged(
    repo_path: Path | None,
    local_path: Path | None,
    *,
    base_dir: Path | list[Path] | None = None,
) -> RemapperProfile:
    """Load and merge ``repo_path`` and ``local_path`` (local wins per key/rule)."""
    has_repo = repo_path is not None and repo_path.exists()
    has_local = local_path is not None and local_path.exists()
    if not has_repo and not has_local:
        raise ConfigError(f"找不到遥控器配置文件: {local_path or repo_path}")
    if has_repo and not has_local and repo_path is not None:
        return load_profile_toml(repo_path, base_dir=base_dir)
    if has_local and not has_repo and local_path is not None:
        return load_profile_toml(local_path, base_dir=base_dir)

    assert repo_path is not None and local_path is not None
    base = read_toml_dict(repo_path)
    over = read_toml_dict(local_path)
    merged = deep_merge_dicts(
        {k: v for k, v in base.items() if k != "window_rules"},
        {k: v for k, v in over.items() if k != "window_rules"},
    )
    merged["window_rules"] = merge_table_list(
        base.get("window_rules", []) if isinstance(base.get("window_rules"), list) else [],
        over.get("window_rules", []) if isinstance(over.get("window_rules"), list) else [],
        lambda r: str(r.get("name", "")).strip().lower() or None,
    )
    return parse_profile_dict(
        merged,
        base_dir=base_dir if base_dir is not None else local_path.parent,
        default_name=local_path.stem,
        path=local_path,
    )


def save_profile_toml(profile: RemapperProfile, path: Path | None = None) -> Path:
    target = path or profile.path
    if target is None:
        raise ConfigError("未指定配置文件保存路径")
    target.parent.mkdir(parents=True, exist_ok=True)
    text = serialize_profile_toml(profile)
    # Round-trip sanity check before writing
    tomllib.loads(text)
    target.write_text(text, encoding="utf-8")
    profile.path = target
    return target


def import_legacy_json(path: Path) -> RemapperProfile:
    """Load an old ``config*.json`` file and convert it to a ``RemapperProfile``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"无法导入旧 JSON 配置 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("JSON 根节点必须是对象")
    return parse_profile_dict(
        data,
        base_dir=path.parent,
        default_name=path.stem,
        path=None,
    )


def load_app_config(path: Path) -> AppConfig:
    if not path.exists():
        return AppConfig()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return AppConfig()
    app_sec = data.get("app", {})
    deb_sec = data.get("debouncer", {})
    return AppConfig(
        active_profile=str(app_sec.get("active_profile", "default.toml")),
        remapper_enabled=bool(app_sec.get("remapper_enabled", True)),
        debouncer_enabled=bool(deb_sec.get("enabled", True)),
        debouncer_threshold_ms=max(1, min(500, int(deb_sec.get("threshold_ms", 50)))),
        verbose_log=bool(app_sec.get("verbose_log", False)),
    )


def save_app_config(cfg: AppConfig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(serialize_app_config_toml(cfg), encoding="utf-8")


def create_default_profile(path: Path | None = None) -> RemapperProfile:
    """Create the out-of-the-box G20S PRO profile (migrated from legacy configs)."""
    return RemapperProfile(
        name="G20S 默认方案",
        remote_match=["VID_4842&PID_0001"],
        mode_timeout_sec=5.0,
        default_action="self",
        media_action="none",
        suppress_unmapped=False,
        ignore_repeat=True,
        log_keys=True,
        mappings={
            "volume_mute": "none",
            "volume_down": "none",
            "volume_up": "none",
            "media_prev": "none",
            "media_play_pause": "none",
            "media_next": "none",
        },
        consumer_mappings={
            "ok": "enter",
            "voice": "win+h",
        },
        window_rules=[
            WindowRule(
                name="DeepSeek 语音聊天",
                enabled=True,
                processes=["chrome.exe", "msedge.exe", "brave.exe"],
                title_contains=["DeepSeek -", "- DeepSeek"],
                mappings={
                    "media_next": "ctrl+enter",
                    "media_play_pause": "ctrl+alt+p",
                },
                consumer_mappings={
                    "voice": ["ctrl+/", "win+h"],
                },
            ),
            WindowRule(
                name="记事本快捷键",
                enabled=False,
                processes=["notepad.exe"],
                title_contains=[],
                mappings={
                    "1": "ctrl+1",
                    "2": "ctrl+2",
                    "3": "ctrl+3",
                    "4": "ctrl+4",
                    "5": "ctrl+5",
                },
                consumer_mappings={},
            ),
        ],
        path=path,
    )
