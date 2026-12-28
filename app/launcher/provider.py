"""Unified KeyDeck Launcher engine (Calculator + Commander + Favorites + Win Settings + Scanned Apps)."""

from __future__ import annotations

import ctypes
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from imgui_kit import (
    CommandArgChoice,
    RegisteredApp,
    RegisteredCommand,
    command_registry_dir,
    discover_registered_apps,
    invoke_registered_command,
    query_registered_command_choices,
)

from ..core.config_store import ConfigStore
from ..core.keymap import WindowInfo
from ..core.template_vars import expand_template_vars
from .calculator import evaluate_expression
from .commander.action_engine import execute_action
from .commander.command_config import Command, CommandConfig
from .commander.matcher import MIN_SCORE
from .pinyin_match import fuzzy_pinyin_score
from .config import (
    ExternalCommandOverride,
    ExternalCommandsOverrides,
    FavoriteAction,
    FavoriteItem,
    LauncherConfig,
    LauncherGroup,
    OpenerRule,
    WinSettingItem,
    load_external_command_overrides,
    load_favorites_merged,
    load_launcher_config_merged,
    load_mru,
    load_topmost_merged,
    load_win_settings_merged,
    save_external_command_overrides,
    save_favorites_delta,
    save_launcher_config_delta,
    save_mru,
    save_topmost,
    save_topmost_delta,
    save_win_settings_delta,
)
from .scanner import ProgramScanner
from .window_switcher import OpenWindowInfo, activate_switched_window, list_open_windows


@dataclass
class LauncherResult:
    id: str
    title: str
    subtitle: str
    group_id: str
    group_label: str
    icon_key: str
    color_key: str
    kind: str  # "calc" | "commander" | "commander_reload" | "favorite" | "win_setting" | "app" | "sys_cmd" | "window"
    score: int
    payload: Any
    is_topmost: bool = False
    use_count: int = 0


@dataclass
class LauncherAction:
    """Single context action shown in a Launcher item's secondary action menu (Ctrl+Enter or /)."""

    id: str
    title: str
    subtitle: str
    icon_key: str
    color_key: str
    kind: str  # "run_args" | "run_admin" | "open_dir" | "browse_dir" | "open_terminal" | "copy_text" | "toggle_topmost" | "fav_action" | "close_window" | "fs_dir" | "fs_file"
    payload: Any = None
    ask_args: bool = False
    args_hint: str = ""
    keywords: str = ""
    badge: str = ""


_DIRECT_EXEC_EXTS = {".exe", ".com", ".lnk", ".bat", ".cmd", ".ahk", ".msc", ".cpl", ".url"}


def _split_target_paths(raw_cmd: str) -> list[str]:
    """Extract one or more filesystem paths from *raw_cmd* (semicolon-separated for multi-file)."""
    expanded = os.path.expandvars(raw_cmd).strip()
    if not expanded:
        return []
    if ";" in expanded:
        parts = [p.strip().strip('"') for p in expanded.split(";") if p.strip()]
        if parts and all(os.path.exists(p) for p in parts):
            return parts
    single = expanded.strip('"')
    if os.path.exists(single):
        return [single]
    return []


def resolve_opener_argv(
    command: str,
    openers: list[OpenerRule],
    *,
    explicit_opener: str = "",
) -> list[str] | None:
    """Resolve an OpenerRule into a subprocess argv list, or None to use normal launch."""
    exp = explicit_opener.strip()
    if exp.lower() == "system":
        return None
    if not openers:
        return None

    targets = _split_target_paths(command)
    if not targets:
        return None

    chosen: OpenerRule | None = None
    if exp and exp.lower() != "auto":
        for o in openers:
            if o.id == exp and o.program.strip():
                chosen = o
                break
    else:
        first = targets[0]
        if os.path.isdir(first):
            for o in openers:
                if o.enabled and o.program.strip() and "dir" in [m.lower() for m in o.match]:
                    chosen = o
                    break
        elif os.path.isfile(first):
            ext = Path(first).suffix.lower()
            if ext and ext not in _DIRECT_EXEC_EXTS:
                for o in openers:
                    if o.enabled and o.program.strip() and ext in [m.lower() for m in o.match]:
                        chosen = o
                        break

    if chosen is None:
        return None

    prog = os.path.expandvars(chosen.program).strip().strip('"')
    if not prog:
        return None

    args_tmpl = chosen.args.strip() or "{path}"
    try:
        tokens = shlex.split(args_tmpl, posix=False)
    except ValueError:
        tokens = args_tmpl.split()

    argv: list[str] = [prog]
    replaced = False
    for tok in tokens:
        clean_tok = tok.strip('"')
        if clean_tok == "{path}":
            argv.extend(targets)
            replaced = True
        elif "{path}" in clean_tok:
            for t in targets:
                argv.append(clean_tok.replace("{path}", t))
            replaced = True
        else:
            argv.append(clean_tok)
    if not replaced:
        argv.extend(targets)
    return argv


def _launch_command_detached(
    command: str,
    *,
    openers: list[OpenerRule] | None = None,
    explicit_opener: str = "",
) -> tuple[bool, str]:
    cmd = os.path.expandvars(command).strip()
    if not cmd:
        return False, "命令为空"

    # 1. Custom opener rules (e.g. folders -> Double Commander, .toml/.conf -> CudaText)
    if openers:
        argv = resolve_opener_argv(cmd, openers, explicit_opener=explicit_opener)
        if argv is not None:
            prog = argv[0]
            cwd = str(Path(prog).parent) if os.path.isfile(prog) else None
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if Path(prog).suffix.lower() in (".exe", ".com"):
                flags |= getattr(subprocess, "DETACHED_PROCESS", 0)
            try:
                subprocess.Popen(argv, cwd=cwd, creationflags=flags, close_fds=True)
                return True, f"已用 {Path(prog).stem} 打开: {Path(argv[-1]).name or argv[-1]}"
            except Exception as exc:
                return False, f"打开失败: {exc}"

    # Direct folder / ms-settings: / .msc / .cpl / .lnk / .ahk -> shell startfile
    if (
        cmd.lower().startswith("ms-settings:")
        or os.path.isdir(cmd)
        or (os.path.isfile(cmd) and Path(cmd).suffix.lower() in (".lnk", ".ahk", ".msc", ".cpl", ".url"))
    ):
        try:
            os.startfile(cmd)  # type: ignore[attr-defined]
            return True, f"已打开: {cmd}"
        except Exception as exc:
            return False, f"打开失败: {exc}"

    # Direct .bat / .cmd file -> run in its parent working directory
    if os.path.isfile(cmd) and Path(cmd).suffix.lower() in (".bat", ".cmd"):
        try:
            subprocess.Popen(
                ["cmd.exe", "/c", cmd],
                cwd=str(Path(cmd).parent),
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                close_fds=True,
            )
            return True, f"已启动脚本: {Path(cmd).name}"
        except Exception as exc:
            return False, f"启动失败: {exc}"

    # General command line (e.g. `pixi run ...`, `exe arg1 arg2`, `py script.py`)
    cwd: str | None = None
    first_tok = cmd.split('"')[1] if cmd.startswith('"') and cmd.count('"') >= 2 else cmd.split()[0]
    if os.path.isfile(first_tok):
        cwd = str(Path(first_tok).parent)

    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if Path(first_tok).suffix.lower() in (".exe", ".com"):
        flags |= getattr(subprocess, "DETACHED_PROCESS", 0)
    try:
        subprocess.Popen(cmd, cwd=cwd, creationflags=flags, close_fds=True)
        return True, f"已启动: {cmd}"
    except OSError:
        try:
            os.startfile(cmd)  # type: ignore[attr-defined]
            return True, f"已打开: {cmd}"
        except Exception as exc:
            return False, f"启动失败: {exc}"


class LauncherEngine:
    """Central data, search, and execution coordinator for KeyDeck Launcher."""

    def __init__(
        self,
        configs_dir: Path,
        *,
        config_store: ConfigStore | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
        on_mutated: Callable[[], None] | None = None,
    ) -> None:
        self.config_store = config_store or ConfigStore.single_dir(configs_dir)
        self.configs_dir = self.config_store.user_dir
        self.on_log = on_log
        self.on_mutated = on_mutated

        self.launcher_path = self.config_store.read_path("launcher.toml")
        self.favorites_path = self.config_store.read_path("favorites.toml")
        self.win_settings_path = self.config_store.read_path("win_settings.toml")
        self.mru_path = self.config_store.write_path("launcher_mru.toml")
        self.topmost_path = self.config_store.write_path("launcher_topmost.toml")
        self.commander_path = self.config_store.read_path("commander/commands.toml")

        self.config: LauncherConfig = load_launcher_config_merged(
            *self.config_store.read_pair("launcher.toml")
        )
        self.groups, self.favorites = load_favorites_merged(
            *self.config_store.read_pair("favorites.toml")
        )
        self.win_settings: list[WinSettingItem] = load_win_settings_merged(
            *self.config_store.read_pair("win_settings.toml")
        )
        self.mru: dict[str, int] = load_mru(self.config_store.read_path("launcher_mru.toml"))
        self.topmost: dict[str, str] = load_topmost_merged(
            *self.config_store.read_pair("launcher_topmost.toml")
        )

        self.commander = CommandConfig(self.commander_path, config_store=self.config_store)
        self.open_windows: list[OpenWindowInfo] = []
        self._which_cache: dict[str, str] = {}
        self.external_registry_dir: Path | str | None = None
        self.clipboard_provider: Callable[[int], list[Any]] | None = None
        self.external_overrides_path = self.config_store.write_path("external_commands.toml")
        self.external_overrides: ExternalCommandsOverrides = load_external_command_overrides(
            self.external_overrides_path
        )
        self.external_apps: list[RegisteredApp] = []
        self.refresh_external_apps()
        self.scanner = ProgramScanner()
        self.scanner.start_scan(self.config, on_done=self._on_scan_done)

    def refresh_external_apps(self, *, check_online: bool = True) -> list[RegisteredApp]:
        """Discover externally registered imgui-kit apps & commands from the command registry."""
        try:
            apps = discover_registered_apps(self.external_registry_dir, check_online=check_online)
            self.external_apps = [a for a in apps if a.app_id != "KeyDeck.DesktopApp"]
        except Exception:
            self.external_apps = []
        return self.external_apps

    def get_external_registry_dir(self) -> Path:
        return command_registry_dir(self.external_registry_dir)

    def save_external_overrides(self) -> None:
        save_external_command_overrides(self.external_overrides, self.external_overrides_path)
        self._notify_mutated()

    def should_focus_external(self, app_id: str, cmd_id: str) -> bool:
        return self.external_overrides.get_command(app_id, cmd_id).focus

    def get_external_arg_choices(
        self,
        app: RegisteredApp,
        cmd: RegisteredCommand,
    ) -> tuple[str, list[CommandArgChoice], bool]:
        """Resolve ``/`` argument choices for an external app command.

        Returns ``(source_kind, choices, allow_custom_args)`` where ``source_kind`` is one of:
        ``"clipboard"``, ``"dynamic_live"``, ``"dynamic_cache"``, ``"static"``, or ``""``.
        """
        src = str(getattr(cmd, "args_source", "") or "").strip().lower()
        allow_custom = bool(getattr(cmd, "allow_custom_args", True))

        if src.startswith("clipboard"):
            allowed_kinds: set[str] | None = None
            if ":" in src:
                parts = {p.strip() for p in src.split(":", 1)[1].split(",") if p.strip()}
                if parts:
                    allowed_kinds = set()
                    if "text" in parts:
                        allowed_kinds.update(("text", "rich"))
                    if "image" in parts:
                        allowed_kinds.add("image")
                    if "file" in parts or "files" in parts:
                        allowed_kinds.add("files")
            limit = max(5, int(getattr(self.config, "clipboard_args_limit", 30) or 30))
            entries = self.clipboard_provider(limit) if self.clipboard_provider is not None else []
            out: list[CommandArgChoice] = []
            for e in entries:
                ek = str(getattr(e, "kind", "text"))
                if allowed_kinds is not None and ek not in allowed_kinds:
                    continue
                pinned = bool(getattr(e, "pinned", False))
                src_app = str(getattr(e, "source_app", "") or "")
                if ek in ("text", "rich"):
                    raw_txt = str(getattr(e, "text", "") or "")
                    if not raw_txt:
                        continue
                    one_line = " ".join(raw_txt.split())
                    title = one_line[:96] + ("…" if len(one_line) > 96 else "")
                    sub = f"{src_app} · {len(raw_txt)} 字符" if src_app else f"{len(raw_txt)} 字符"
                    out.append(
                        CommandArgChoice(
                            value=raw_txt,
                            title=title,
                            subtitle=sub,
                            keywords=f"{src_app} text 文本",
                            badge="置顶·文本" if pinned else "文本",
                        )
                    )
                elif ek == "image":
                    img_p = str(getattr(e, "image_path", "") or "")
                    if not img_p:
                        continue
                    w = int(getattr(e, "image_w", 0) or 0)
                    h = int(getattr(e, "image_h", 0) or 0)
                    dim = f"{w}×{h}" if (w and h) else "图片"
                    out.append(
                        CommandArgChoice(
                            value=img_p,
                            title=Path(img_p).name,
                            subtitle=f"{dim} · {src_app + ' · ' if src_app else ''}{img_p}",
                            keywords=f"{src_app} image png 图片 截图",
                            badge="置顶·图片" if pinned else "图片",
                        )
                    )
                elif ek == "files":
                    files = tuple(getattr(e, "files", ()) or ())
                    if not files:
                        continue
                    val = files[0] if len(files) == 1 else ";".join(files)
                    first_name = Path(files[0]).name or files[0]
                    title = first_name if len(files) == 1 else f"{first_name} 等 {len(files)} 个文件"
                    out.append(
                        CommandArgChoice(
                            value=val,
                            title=title,
                            subtitle=files[0],
                            keywords=f"{src_app} file 文件 {' '.join(Path(f).name for f in files[:5])}",
                            badge="置顶·文件" if pinned else "文件",
                        )
                    )
            return "clipboard", out, allow_custom

        if src == "dynamic":
            fresh_app = app
            try:
                for cand in discover_registered_apps(self.external_registry_dir, check_online=True):
                    if cand.app_id == app.app_id:
                        fresh_app = cand
                        break
            except Exception:
                pass
            is_live, choices = query_registered_command_choices(
                fresh_app, cmd.id, query="", limit=200, timeout=1.0
            )
            return ("dynamic_live" if is_live else "dynamic_cache"), list(choices), allow_custom

        static_choices = list(getattr(cmd, "arg_choices", ()) or ())
        if src == "static" or static_choices:
            return "static", static_choices, allow_custom

        return "", [], True

    def filter_arg_choices(
        self,
        choices: list[CommandArgChoice],
        filter_q: str,
        *,
        limit: int = 200,
    ) -> list[CommandArgChoice]:
        fq = filter_q.strip()
        if not fq:
            return list(choices[:limit])
        scored: list[tuple[int, int, CommandArgChoice]] = []
        for idx, ch in enumerate(choices):
            sc = self._score_fields(fq, ch.title, ch.keywords, ch.subtitle, ch.value)
            if sc >= MIN_SCORE:
                scored.append((sc, -idx, ch))
        scored.sort(key=lambda t: (-t[0], -t[1]))
        return [c for _, _, c in scored[:limit]]

    def invoke_external_command(
        self,
        app: RegisteredApp,
        cmd: RegisteredCommand,
        *,
        args: str = "",
        focus: bool | None = None,
        on_done: Callable[[bool, str], None] | None = None,
    ) -> None:
        """Invoke an external app command via hot IPC or cold-start fallback."""
        eff_focus = self.should_focus_external(app.app_id, cmd.id) if focus is None else bool(focus)
        expanded_args = expand_template_vars(args.strip()) if args.strip() else ""

        def _run_ext() -> None:
            # Refresh latest port/pid right before invoking in case app restarted
            fresh_app = app
            try:
                for cand in discover_registered_apps(self.external_registry_dir, check_online=True):
                    if cand.app_id == app.app_id:
                        fresh_app = cand
                        break
            except Exception:
                pass
            ok, msg = invoke_registered_command(
                fresh_app,
                cmd.id,
                args=expanded_args,
                caller="keydeck.launcher",
                focus=eff_focus,
            )
            self._log("ok" if ok else "err", "EXTCMD", f"[{app.app_name}] {cmd.title}: {msg}")
            if on_done is not None:
                on_done(ok, msg or (f"已执行: {app.app_name} · {cmd.title}" if ok else f"执行失败: {cmd.title}"))

        threading.Thread(target=_run_ext, name="launcher-ext-cmd", daemon=True).start()

    def refresh_windows(self, *, exclude_pid: int = 0) -> None:
        """Refresh the snapshot of currently open top-level windows."""
        try:
            self.open_windows = list_open_windows(exclude_pid=exclude_pid)
        except Exception:
            self.open_windows = []

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    def _on_scan_done(self, count: int) -> None:
        self._log("ok", "LAUNCH", f"目录程序索引完成，共发现 {count} 个可启动项")

    def group_map(self) -> dict[str, LauncherGroup]:
        return {g.id: g for g in self.groups}

    def _notify_mutated(self) -> None:
        if self.on_mutated is not None:
            self.on_mutated()

    def save_config(self) -> None:
        dst = self.config_store.write_path("launcher.toml")
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("launcher.toml")
        save_launcher_config_delta(self.config, repo, dst)
        self.launcher_path = self.config_store.read_path("launcher.toml")
        self._notify_mutated()

    def save_favorites(self) -> None:
        dst = self.config_store.write_path("favorites.toml")
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("favorites.toml")
        save_favorites_delta(self.groups, self.favorites, repo, dst)
        self.favorites_path = self.config_store.read_path("favorites.toml")
        self._notify_mutated()

    def save_win_settings(self) -> None:
        dst = self.config_store.write_path("win_settings.toml")
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("win_settings.toml")
        save_win_settings_delta(self.win_settings, repo, dst)
        self.win_settings_path = self.config_store.read_path("win_settings.toml")
        self._notify_mutated()

    def refresh_programs(self) -> None:
        self.scanner.start_scan(self.config, on_done=self._on_scan_done)

    def reload_all(self) -> str:
        self.launcher_path = self.config_store.read_path("launcher.toml")
        self.favorites_path = self.config_store.read_path("favorites.toml")
        self.win_settings_path = self.config_store.read_path("win_settings.toml")
        self.commander_path = self.config_store.read_path("commander/commands.toml")
        self.config = load_launcher_config_merged(*self.config_store.read_pair("launcher.toml"))
        self.groups, self.favorites = load_favorites_merged(*self.config_store.read_pair("favorites.toml"))
        self.win_settings = load_win_settings_merged(*self.config_store.read_pair("win_settings.toml"))
        self.topmost = load_topmost_merged(*self.config_store.read_pair("launcher_topmost.toml"))
        self.external_overrides = load_external_command_overrides(self.external_overrides_path)
        self.refresh_external_apps()
        self.commander.force_reload()
        self.commander_path = self.commander.path
        self.refresh_programs()
        self._notify_mutated()
        if self.commander.last_error:
            return f"Commander 配置有误: {self.commander.last_error}"
        return (
            f"已重载: {len(self.favorites)} 启动项 · {len(self.win_settings)} 系统设置 · "
            f"{self.commander.rule_count} 条 Commander 规则 ({self.commander.command_count} 命令)"
        )

    @staticmethod
    def normalize_topmost_key(raw_query: str) -> str:
        q = raw_query.strip().lower()
        return q if q else "*"

    def save_topmost(self) -> None:
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("launcher_topmost.toml")
        if self.topmost_path.resolve() == self.config_store.write_path("launcher_topmost.toml").resolve():
            save_topmost_delta(self.topmost, repo, self.topmost_path)
        else:
            save_topmost(self.topmost, self.topmost_path)
        self._notify_mutated()

    def set_topmost(self, raw_query: str, item_id: str) -> None:
        key = self.normalize_topmost_key(raw_query)
        self.topmost[key] = item_id
        self.save_topmost()

    def clear_topmost(self, raw_query: str) -> None:
        key = self.normalize_topmost_key(raw_query)
        if key in self.topmost:
            del self.topmost[key]
            self.save_topmost()

    def is_topmost_for(self, raw_query: str, item_id: str) -> bool:
        key = self.normalize_topmost_key(raw_query)
        return self.topmost.get(key) == item_id

    def reset_mru(self) -> None:
        self.mru.clear()
        try:
            save_mru(self.mru, self.mru_path)
        except Exception:
            pass

    def _mru_bonus(self, item_id: str) -> int:
        cnt = self.mru.get(item_id, 0)
        return min(80, cnt * 8)

    def record_use(self, item_id: str) -> None:
        self.mru[item_id] = self.mru.get(item_id, 0) + 1
        try:
            save_mru(self.mru, self.mru_path)
        except Exception:
            pass

    def _score_single_token(self, token: str, fields: tuple[str, ...]) -> int:
        best = 0
        for idx, text in enumerate(fields):
            if not text:
                continue
            s = fuzzy_pinyin_score(token, text)
            if idx > 0 and s > 0:
                s = max(MIN_SCORE, int(s * 0.88))
            if s > best:
                best = s
        return best

    def _score_fields(self, query: str, *fields: str) -> int:
        best = self._score_single_token(query, fields)
        tokens = query.split()
        if len(tokens) > 1:
            total = 0
            all_ok = True
            for tok in tokens:
                ts = self._score_single_token(tok, fields)
                if ts < MIN_SCORE:
                    all_ok = False
                    break
                total += ts
            if all_ok:
                multi_sc = max(MIN_SCORE, int((total / len(tokens)) * 0.96))
                if multi_sc > best:
                    best = multi_sc
        return best

    def parse_query_prefix(self, raw_query: str) -> tuple[str | None, str]:
        """Parse Flow-Launcher-style action prefix before the first space.

        Returns ``(forced_category_or_None, effective_query)``.
        Registered prefixes:
          - ``<commander_prefix> `` (default ``c ``) -> ``"commander"``
          - ``s `` -> ``"win_settings"``
          - ``p `` -> ``"app"``
          - ``f `` -> ``"favorites"``
        Without a space, no prefix is active and the entire text is searched normally.
        """
        q_l = raw_query.lstrip()
        if " " not in q_l:
            return None, q_l.strip()
        head, tail = q_l.split(" ", 1)
        h = head.lower()
        prefix_map = {
            self.config.commander_prefix.lower(): "commander",
            self.config.win_settings_prefix.lower(): "win_settings",
            self.config.apps_prefix.lower(): "app",
            self.config.favorites_prefix.lower(): "favorites",
            self.config.windows_prefix.lower(): "windows",
            self.config.external_prefix.lower(): "external",
        }
        cat = prefix_map.get(h)
        if cat is not None:
            return cat, tail.strip()
        return None, q_l.strip()

    def search(
        self,
        raw_query: str,
        *,
        category: str = "all",
        target_win: WindowInfo | None = None,
    ) -> list[LauncherResult]:
        pref_cat, q = self.parse_query_prefix(raw_query)
        eff_cat = pref_cat if pref_cat is not None else category

        results: list[LauncherResult] = []
        gmap = self.group_map()
        topmost_key = self.normalize_topmost_key(raw_query)
        pinned_id = self.topmost.get(topmost_key, "")

        cmd_only = eff_cat == "commander"
        cmd_query = q

        # 1. Safe real-time calculator (when searching in "all")
        if eff_cat == "all":
            calc = evaluate_expression(q)
            if calc is not None:
                val_str, sub = calc
                results.append(
                    LauncherResult(
                        id="__calc__",
                        title=val_str,
                        subtitle=sub,
                        group_id="calc",
                        group_label="计算器",
                        icon_key="calc",
                        color_key="amber",
                        kind="calc",
                        score=200,
                        payload=val_str,
                    )
                )

        # 1.5. Open Window Switcher (`w ` prefix or mixed search)
        include_windows = eff_cat == "windows" or (
            eff_cat == "all" and self.config.mix_windows_without_prefix and bool(q)
        )
        if include_windows and self.open_windows:
            for z_idx, w in enumerate(self.open_windows):
                proc_stem = Path(w.process).stem if w.process else ""
                item_id = f"win:{w.hwnd}"
                if not q:
                    # Preserve Z-order (most recently used windows first)
                    sc = max(10, 95 - z_idx)
                else:
                    sc = self._score_fields(q, w.title, proc_stem, w.process)
                    if sc < MIN_SCORE:
                        continue
                    sc += max(0, 12 - z_idx)
                tags: list[str] = []
                if w.workspace is not None:
                    tags.append(f"工作台 {w.workspace}")
                if w.is_minimized:
                    tags.append("最小化")
                tag_str = f" · {' / '.join(tags)}" if tags else ""
                sub = f"{w.process or 'Window'}{tag_str}"
                results.append(
                    LauncherResult(
                        id=item_id,
                        title=w.title,
                        subtitle=sub,
                        group_id="windows",
                        group_label="窗口",
                        icon_key="device",
                        color_key="cyan",
                        kind="window",
                        score=sc,
                        payload=w,
                    )
                )

        # 2. Flow Commander window-aware commands
        include_commander = cmd_only or (
            eff_cat == "all" and self.config.mix_commander_without_prefix and bool(q)
        )
        if include_commander:
            self.commander.reload_if_changed()
            exe = target_win.process if target_win else ""
            cls = target_win.class_name if target_win else ""
            title = target_win.title if target_win else ""
            cmds: list[Command] = self.commander.get_commands_for_window(exe, cls, title)
            win_tag = Path(exe).stem if exe else "全局"

            # Built-in reload command when typing `c reload`
            if cmd_only and (not cmd_query or "reload".startswith(cmd_query.lower())):
                results.append(
                    LauncherResult(
                        id="cmd:__reload__",
                        title="重载 Commander 与启动器配置",
                        subtitle=f"{self.commander.rule_count} 规则 · {self.commander.command_count} 命令",
                        group_id="commander",
                        group_label="命令",
                        icon_key="commander",
                        color_key="teal",
                        kind="commander_reload",
                        score=90 if cmd_query else 10,
                        payload=None,
                    )
                )

            for cmd in cmds:
                item_id = f"cmd:{win_tag}:{cmd.name}"
                if not cmd_query:
                    sc = 60 + self._mru_bonus(item_id)
                else:
                    sc = self._score_fields(cmd_query, cmd.name, cmd.subtitle)
                    if sc < MIN_SCORE:
                        continue
                    sc += self._mru_bonus(item_id)
                results.append(
                    LauncherResult(
                        id=item_id,
                        title=cmd.name,
                        subtitle=cmd.subtitle or f"{win_tag} 窗口命令",
                        group_id="commander",
                        group_label=f"命令 · {win_tag}",
                        icon_key="commander",
                        color_key="teal",
                        kind="commander",
                        score=sc,
                        payload=cmd,
                    )
                )

        if cmd_only:
            for r in results:
                r.use_count = self.mru.get(r.id, 0)
                if pinned_id and r.id == pinned_id:
                    r.is_topmost = True
                    r.score += 500
            results.sort(key=lambda r: (-int(r.is_topmost), -r.score, -r.use_count, r.title.lower()))
            return results[: self.config.max_results]

        # 2.5. Externally registered imgui-kit app commands (`a ` prefix or mixed search)
        include_external = eff_cat == "external" or (
            eff_cat == "all" and self.config.mix_external_without_prefix and bool(q)
        )
        if include_external and self.external_apps:
            for ext_app in self.external_apps:
                if not self.external_overrides.is_app_enabled(ext_app.app_id):
                    continue
                for ext_cmd in ext_app.commands:
                    ov = self.external_overrides.get_command(ext_app.app_id, ext_cmd.id)
                    if not ov.enabled:
                        continue
                    item_id = f"ext:{ext_app.app_id}:{ext_cmd.id}"
                    if not q:
                        sc = (72 if ext_app.is_online else 56) + self._mru_bonus(item_id)
                    else:
                        sc = self._score_fields(
                            q,
                            ext_cmd.title,
                            ext_cmd.keywords,
                            ext_app.app_name,
                            ext_cmd.category,
                            ext_cmd.id,
                        )
                        if sc < MIN_SCORE:
                            continue
                        sc += (10 if ext_app.is_online else 4) + self._mru_bonus(item_id)
                    sub_parts: list[str] = []
                    if ext_cmd.category:
                        sub_parts.append(ext_cmd.category)
                    sub_parts.append("在线" if ext_app.is_online else "未运行(将启动)")
                    if not ov.focus:
                        sub_parts.append("静默")
                    sub_parts.append(ext_cmd.id)
                    results.append(
                        LauncherResult(
                            id=item_id,
                            title=ext_cmd.title,
                            subtitle=" · ".join(sub_parts),
                            group_id="external",
                            group_label=f"{ext_app.app_name} · 在线" if ext_app.is_online else ext_app.app_name,
                            icon_key="commander",
                            color_key="purple" if ext_app.is_online else "cyan",
                            kind="external_cmd",
                            score=sc,
                            payload=(ext_app, ext_cmd),
                        )
                    )

        # 3. Favorites (all groups under "favorites" or specific group id)
        if eff_cat in ("all", "favorites") or eff_cat in gmap:
            for fav in self.favorites:
                if not fav.enabled:
                    continue
                if eff_cat not in ("all", "favorites", fav.group):
                    continue
                grp = gmap.get(fav.group)
                g_label = grp.name if grp else fav.group
                g_icon = grp.icon if grp else "tools"
                g_color = grp.color if grp else "accent"
                item_id = f"fav:{fav.name}"
                if not q:
                    sc = 70 + self._mru_bonus(item_id)
                else:
                    sc = self._score_fields(q, fav.name, fav.subtitle, fav.keywords, g_label)
                    if sc < MIN_SCORE:
                        continue
                    sc += 12 + self._mru_bonus(item_id)  # slight boost for explicit favorites
                results.append(
                    LauncherResult(
                        id=item_id,
                        title=fav.name,
                        subtitle=fav.subtitle or fav.command,
                        group_id=fav.group,
                        group_label=g_label,
                        icon_key=g_icon,
                        color_key=g_color,
                        kind="favorite",
                        score=sc,
                        payload=fav,
                    )
                )

        # 4. Windows Settings (from configs/win_settings.toml)
        if eff_cat in ("all", "win_settings"):
            for ws in self.win_settings:
                if not ws.enabled:
                    continue
                item_id = f"ws:{ws.command}"
                if not q:
                    if eff_cat == "all":
                        continue  # don't flood empty query with 30 settings unless filtered
                    sc = 60 + self._mru_bonus(item_id)
                else:
                    sc = self._score_fields(q, ws.name, ws.keywords, ws.command)
                    if sc < MIN_SCORE:
                        continue
                    sc += self._mru_bonus(item_id)
                results.append(
                    LauncherResult(
                        id=item_id,
                        title=ws.name,
                        subtitle=ws.command,
                        group_id="win_settings",
                        group_label="系统设置",
                        icon_key="win_settings",
                        color_key="cyan",
                        kind="win_setting",
                        score=sc,
                        payload=ws,
                    )
                )

        # 5. Scanned directory programs
        if eff_cat in ("all", "app"):
            for prog in self.scanner.snapshot():
                item_id = f"app:{prog.path.lower()}"
                if not q:
                    if eff_cat == "all":
                        continue  # show favorites/MRU on empty query; show apps when typing or filtering "app"
                    sc = 50 + self._mru_bonus(item_id)
                else:
                    sc = self._score_fields(q, prog.name, prog.description, prog.folder)
                    if sc < MIN_SCORE:
                        continue
                    sc += self._mru_bonus(item_id)
                sub = f"{prog.description} · {prog.folder}" if prog.description else prog.path
                results.append(
                    LauncherResult(
                        id=item_id,
                        title=prog.name,
                        subtitle=sub,
                        group_id="app",
                        group_label="程序",
                        icon_key="app",
                        color_key="accent",
                        kind="app",
                        score=sc,
                        payload=prog,
                    )
                )

        # 6. Direct Windows PATH / Win+R executable fallback (e.g. notepad, mspaint, calc, wt, mstsc, cleanmgr)
        if eff_cat in ("all", "app") and q and len(q) >= 2 and re.fullmatch(r"[A-Za-z0-9_.\-]+", q):
            q_low = q.lower()
            resolved = self._which_cache.get(q_low)
            if resolved is None:
                found = shutil.which(q)
                if not found and "." not in q:
                    found = shutil.which(f"{q}.exe") or shutil.which(f"{q}.msc")
                resolved = str(found) if found else ""
                if len(self._which_cache) > 256:
                    self._which_cache.clear()
                self._which_cache[q_low] = resolved
            if resolved:
                res_name_low = Path(resolved).name.lower()
                already = any(
                    (r.kind == "win_setting" and r.subtitle.strip().lower() == res_name_low)
                    or (r.kind == "app" and Path(r.payload.path).name.lower() == res_name_low)
                    for r in results
                )
                if not already:
                    item_id = f"syscmd:{resolved.lower()}"
                    results.append(
                        LauncherResult(
                            id=item_id,
                            title=f"{Path(resolved).name} · 运行系统命令",
                            subtitle=resolved,
                            group_id="app",
                            group_label="系统命令",
                            icon_key="app",
                            color_key="teal",
                            kind="sys_cmd",
                            score=115 + self._mru_bonus(item_id),
                            payload=resolved,
                        )
                    )

        for r in results:
            r.use_count = self.mru.get(r.id, 0)
            if pinned_id and r.id == pinned_id:
                r.is_topmost = True
                r.score += 500

        results.sort(key=lambda r: (-int(r.is_topmost), -r.score, -r.use_count, r.title.lower()))
        return results[: self.config.max_results]

    def execute(
        self,
        item: LauncherResult,
        *,
        target_hwnd: int = 0,
        on_copy: Callable[[str], None] | None = None,
        on_done: Callable[[bool, str], None] | None = None,
    ) -> None:
        if item.kind == "calc":
            val = str(item.payload)
            if on_copy is not None:
                on_copy(val)
            if on_done is not None:
                on_done(True, f"已复制计算结果: {val}")
            return

        if item.kind == "commander_reload":
            msg = self.reload_all()
            if on_done is not None:
                on_done(True, msg)
            return

        self.record_use(item.id)

        if item.kind == "window":
            w: OpenWindowInfo = item.payload

            def _switch_win() -> None:
                time.sleep(0.04)
                ok = activate_switched_window(w.hwnd, workspace=w.workspace)
                msg = f"已切换窗口: {w.title}" if ok else f"无法激活窗口: {w.title}"
                self._log("ok" if ok else "err", "WIN", msg)
                if on_done is not None:
                    on_done(ok, msg)

            threading.Thread(target=_switch_win, name="window-switch", daemon=True).start()
            return

        if item.kind == "commander":
            cmd: Command = item.payload

            def _run_cmd() -> None:
                # Brief pause so Launcher finishes hiding and OS returns focus to target_hwnd
                time.sleep(0.08)
                ok = execute_action(
                    cmd.action,
                    target_hwnd,
                    dc_cmdline_hotkey=self.commander.dc_cmdline_hotkey,
                )
                msg = f"已执行窗口命令: {cmd.name}" if ok else f"命令执行失败: {cmd.name}"
                self._log("ok" if ok else "err", "CMD", msg)
                if on_done is not None:
                    on_done(ok, msg)

            threading.Thread(target=_run_cmd, name="commander-exec", daemon=True).start()
            return

        if item.kind == "external_cmd":
            ext_app, ext_cmd = item.payload
            self.invoke_external_command(ext_app, ext_cmd, args="", on_done=on_done)
            return

        # Favorite / WinSetting / Scanned App
        explicit_opener = ""
        if item.kind == "favorite":
            raw_cmd = item.payload.command
            explicit_opener = getattr(item.payload, "opener", "")
        elif item.kind == "win_setting":
            raw_cmd = item.payload.command
            explicit_opener = "system"
        elif item.kind == "sys_cmd":
            raw_cmd = str(item.payload)
            explicit_opener = "system"
        else:
            raw_cmd = item.payload.path
            explicit_opener = "system"

        openers_snap = list(self.config.openers)

        def _run_launch() -> None:
            ok, msg = _launch_command_detached(
                raw_cmd, openers=openers_snap, explicit_opener=explicit_opener
            )
            self._log("ok" if ok else "err", "LAUNCH", msg)
            if on_done is not None:
                on_done(ok, msg)

        threading.Thread(target=_run_launch, name="launcher-exec", daemon=True).start()

    def open_folder_with_opener(
        self, folder: str, on_done: Callable[[bool, str], None] | None = None
    ) -> None:
        """Open a folder using the configured 'dir' opener (e.g. Double Commander), falling back to Explorer."""
        openers_snap = list(self.config.openers)

        def _run() -> None:
            ok, msg = _launch_command_detached(folder, openers=openers_snap)
            self._log("ok" if ok else "err", "LAUNCH", msg)
            if on_done is not None:
                on_done(ok, msg)

        threading.Thread(target=_run, name="launcher-open-dir", daemon=True).start()

    # ------------------------------------------------------------------
    # Secondary Action Menu (Ctrl+Enter) & Direct Argument Input (/)
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_item_target(item: LauncherResult) -> tuple[str, str]:
        """Return ``(raw_command_or_path, containing_dir_if_exists)`` for *item*."""
        raw = ""
        if item.kind == "app":
            raw = str(item.payload.path)
        elif item.kind == "sys_cmd":
            raw = str(item.payload)
        elif item.kind == "win_setting":
            raw = str(item.payload.command)
        elif item.kind == "favorite":
            raw = str(item.payload.command)
        elif item.kind == "window":
            raw = str(getattr(item.payload, "exe_path", "") or "")
        elif item.kind in ("fs_dir", "fs_file"):
            raw = str(item.payload)
        elif item.kind == "calc":
            raw = str(item.payload)

        expanded = os.path.expandvars(raw).strip()
        unquoted = expanded.strip('"')
        folder = ""
        if unquoted:
            if os.path.isdir(unquoted):
                folder = unquoted
            elif os.path.isfile(unquoted):
                folder = str(Path(unquoted).parent)
            else:
                # Try resolving bare executable name like "notepad.exe" via PATH
                first_tok = expanded.split()[0].strip('"')
                found = shutil.which(first_tok)
                if found and os.path.isfile(found):
                    folder = str(Path(found).parent)
        return expanded, folder

    @staticmethod
    def make_fs_result(path: str, *, is_dir: bool) -> LauncherResult:
        """Build a LauncherResult representing a filesystem directory or file for recursive drill-down."""
        p = Path(path)
        name = p.name or str(p)
        if is_dir:
            return LauncherResult(
                id=f"fs_dir:{path}",
                title=name,
                subtitle=path,
                group_id="folder",
                group_label="文件夹",
                icon_key="folder",
                color_key="amber",
                kind="fs_dir",
                score=100,
                payload=path,
            )
        ext = p.suffix.lower()
        return LauncherResult(
            id=f"fs_file:{path}",
            title=name,
            subtitle=path,
            group_id="file",
            group_label=ext or "文件",
            icon_key="app" if ext in (".exe", ".bat", ".cmd", ".com", ".lnk", ".ps1") else "notes",
            color_key="teal" if ext in (".exe", ".bat", ".cmd", ".com", ".lnk", ".ps1") else "accent",
            kind="fs_file",
            score=100,
            payload=path,
        )

    @staticmethod
    def list_directory_actions(folder_path: str, *, max_entries: int = 2000) -> list[LauncherAction]:
        """List all subdirectories (first) and files (second) in *folder_path*, including dot-prefixed items."""
        dirs: list[tuple[str, str]] = []
        files: list[tuple[str, str]] = []
        try:
            with os.scandir(folder_path) as it:
                for entry in it:
                    try:
                        is_d = entry.is_dir(follow_symlinks=True)
                    except OSError:
                        is_d = False
                    if is_d:
                        dirs.append((entry.name, entry.path))
                    else:
                        files.append((entry.name, entry.path))
                    if len(dirs) + len(files) >= max_entries:
                        break
        except OSError:
            return []

        dirs.sort(key=lambda t: t[0].lower())
        files.sort(key=lambda t: t[0].lower())

        out: list[LauncherAction] = []
        for name, full_path in dirs:
            out.append(
                LauncherAction(
                    id=f"fs_dir:{full_path}",
                    title=name,
                    subtitle=full_path,
                    icon_key="folder",
                    color_key="amber",
                    kind="fs_dir",
                    payload=full_path,
                    keywords=f"{name} dir folder 文件夹",
                    badge="文件夹",
                )
            )
        for name, full_path in files:
            ext = Path(name).suffix.lower()
            is_exec = ext in (".exe", ".bat", ".cmd", ".com", ".lnk", ".ps1")
            if is_exec:
                ikey, ckey = "app", "teal"
            elif ext in (".py", ".js", ".ts", ".c", ".cpp", ".h", ".rs", ".go", ".java", ".sh", ".lua"):
                ikey, ckey = "dev", "cyan"
            elif ext in (".toml", ".json", ".yaml", ".yml", ".ini", ".cfg", ".xml", ".md", ".txt"):
                ikey, ckey = "config", "purple"
            else:
                ikey, ckey = "notes", "accent"
            out.append(
                LauncherAction(
                    id=f"fs_file:{full_path}",
                    title=name,
                    subtitle=full_path,
                    icon_key=ikey,
                    color_key=ckey,
                    kind="fs_file",
                    payload=full_path,
                    keywords=f"{name} {ext.lstrip('.')} file 文件",
                    badge=ext if ext else "文件",
                )
            )
        return out

    @staticmethod
    def _is_executable_target(raw: str) -> bool:
        s = raw.strip().strip('"').lower()
        if not s or s.startswith(("ms-settings:", "http://", "https://")):
            return False
        first = s.split()[0].strip('"')
        ext = Path(first).suffix.lower()
        return ext in (".exe", ".bat", ".cmd", ".com", ".lnk")

    def supports_direct_args(self, item: LauncherResult) -> tuple[bool, str]:
        """Return ``(True, placeholder_hint)`` if pressing ``/`` on *item* should open direct argument input."""
        if item.kind == "sys_cmd":
            return True, f"输入 {Path(str(item.payload)).name} 的命令行参数，回车运行…"
        if item.kind == "app":
            return True, f"输入 {item.title} 的启动参数，回车运行…"
        if item.kind == "win_setting":
            cmd = str(item.payload.command).strip()
            if self._is_executable_target(cmd) and " " not in cmd:
                return True, f"输入 {cmd} 的命令行参数，回车运行…"
            return False, ""
        if item.kind == "external_cmd":
            ext_app, ext_cmd = item.payload
            src = str(getattr(ext_cmd, "args_source", "") or "").strip()
            if ext_cmd.accepts_args or ext_cmd.ask_args or src:
                return True, ext_cmd.args_hint or f"输入「{ext_cmd.title}」的参数，回车传给 {ext_app.app_name}…"
            return False, ""
        if item.kind == "fs_file":
            p_str = str(item.payload)
            if self._is_executable_target(p_str):
                return True, f"输入 {Path(p_str).name} 的启动参数，回车运行…"
            return False, ""
        if item.kind == "favorite":
            fav: FavoriteItem = item.payload
            if fav.ask_args:
                return True, fav.args_hint or f"输入 {fav.name} 的参数，回车运行…"
            expanded = os.path.expandvars(fav.command).strip().strip('"')
            if self._is_executable_target(expanded) and not os.path.isdir(expanded):
                return True, fav.args_hint or f"输入 {fav.name} 的启动参数，回车运行…"
            return False, ""
        return False, ""

    def get_item_actions(self, item: LauncherResult, *, query: str = "") -> list[LauncherAction]:
        """Build the non-redundant secondary action list for *item* (no duplicate 'Run/Open')."""
        actions: list[LauncherAction] = []
        target, folder = self._resolve_item_target(item)

        if item.kind == "calc":
            val_str = str(item.payload)
            try:
                num = int(val_str) if val_str.lstrip("-").isdigit() else None
            except ValueError:
                num = None
            if num is not None:
                hx = hex(num)
                bn = bin(num)
                actions.append(
                    LauncherAction(
                        id="calc:hex",
                        title=f"复制为十六进制 ({hx}) · Copy Hex",
                        subtitle=hx,
                        icon_key="copy",
                        color_key="cyan",
                        kind="copy_text",
                        payload=hx,
                        keywords="hex 16 十六进制 copy",
                    )
                )
                actions.append(
                    LauncherAction(
                        id="calc:bin",
                        title=f"复制为二进制 ({bn}) · Copy Binary",
                        subtitle=bn,
                        icon_key="copy",
                        color_key="purple",
                        kind="copy_text",
                        payload=bn,
                        keywords="bin 2 二进制 copy",
                    )
                )
            full_eq = f"{query.strip()} = {val_str}" if query.strip() else val_str
            actions.append(
                LauncherAction(
                    id="calc:expr",
                    title="复制完整算式与结果 · Copy Expression & Result",
                    subtitle=full_eq,
                    icon_key="copy",
                    color_key="accent",
                    kind="copy_text",
                    payload=full_eq,
                    keywords="expr formula 算式 copy",
                )
            )
            return actions

        if item.kind == "external_cmd":
            ext_app, ext_cmd = item.payload
            cur_focus = self.should_focus_external(ext_app.app_id, ext_cmd.id)
            if ext_cmd.accepts_args or ext_cmd.ask_args:
                actions.append(
                    LauncherAction(
                        id="ext:run_args",
                        title="带参数运行… · Run with Arguments…",
                        subtitle=ext_cmd.args_hint or f"向 {ext_app.app_name} 传递参数执行 (也可按 / 直达)",
                        icon_key="console",
                        color_key="cyan",
                        kind="run_args",
                        payload=(ext_app, ext_cmd),
                        ask_args=True,
                        args_hint=ext_cmd.args_hint or f"输入「{ext_cmd.title}」的参数，回车执行…",
                        keywords="args arguments params 参数",
                        badge="动作",
                    )
                )
            actions.append(
                LauncherAction(
                    id="ext:alt_focus",
                    title="静默执行（本次不切焦点） · Run Silently" if cur_focus else "切换焦点并执行 · Run & Focus App",
                    subtitle=f"{ext_app.app_name} · {ext_cmd.id}",
                    icon_key="play",
                    color_key="teal",
                    kind="ext_run_alt_focus",
                    payload=(ext_app, ext_cmd, not cur_focus),
                    keywords="focus silent background 静默 焦点",
                    badge="动作",
                )
            )
            actions.append(
                LauncherAction(
                    id="ext:toggle_focus",
                    title="默认改为静默执行（不切焦点）" if cur_focus else "默认改为切换焦点执行",
                    subtitle="保存到 configs.local/external_commands.toml",
                    icon_key="config",
                    color_key="purple",
                    kind="ext_toggle_focus",
                    payload=(ext_app.app_id, ext_cmd.id),
                    keywords="focus default toggle 焦点 默认",
                    badge="设置",
                )
            )
            if ext_app.cwd and os.path.isdir(ext_app.cwd):
                actions.append(
                    LauncherAction(
                        id="ext:open_dir",
                        title="打开应用所在目录 · Open App Folder",
                        subtitle=ext_app.cwd,
                        icon_key="folder",
                        color_key="amber",
                        kind="open_dir",
                        payload=ext_app.cwd,
                        keywords="folder dir 目录",
                        badge="动作",
                    )
                )
                actions.append(
                    LauncherAction(
                        id="ext:browse_dir",
                        title="浏览应用所在目录 · Browse App Folder",
                        subtitle=ext_app.cwd,
                        icon_key="folder",
                        color_key="teal",
                        kind="browse_dir",
                        payload=ext_app.cwd,
                        keywords="browse list dir 浏览 目录",
                        badge="目录",
                    )
                )
            actions.append(
                LauncherAction(
                    id="ext:copy_id",
                    title="复制命令 ID · Copy Command ID",
                    subtitle=f"{ext_app.app_id}:{ext_cmd.id}",
                    icon_key="copy",
                    color_key="accent",
                    kind="copy_text",
                    payload=f"{ext_app.app_id}:{ext_cmd.id}",
                    keywords="copy id 复制",
                    badge="动作",
                )
            )
            pinned = self.is_topmost_for(query, item.id)
            actions.append(
                LauncherAction(
                    id="act:topmost",
                    title="取消当前搜索置顶 · Unpin from Query" if pinned else "设为当前搜索置顶 · Pin as Topmost",
                    subtitle=f"关键词: 「{query.strip() or '全部'}」",
                    icon_key="star",
                    color_key="teal",
                    kind="toggle_topmost",
                    payload=query,
                    keywords="pin topmost 置顶",
                    badge="动作",
                )
            )
            return actions

        if item.kind == "window":
            w: OpenWindowInfo = item.payload
            if folder:
                actions.append(
                    LauncherAction(
                        id="win:open_dir",
                        title="打开进程所在目录 · Open Process Folder",
                        subtitle=folder,
                        icon_key="folder",
                        color_key="amber",
                        kind="open_dir",
                        payload=folder,
                        keywords="folder dir explorer 目录 路径",
                        badge="动作",
                    )
                )
                actions.append(
                    LauncherAction(
                        id="win:browse_dir",
                        title="浏览进程所在目录 · Browse Process Folder",
                        subtitle=folder,
                        icon_key="folder",
                        color_key="teal",
                        kind="browse_dir",
                        payload=folder,
                        keywords="browse list dir folder 浏览 目录",
                        badge="目录",
                    )
                )
            actions.append(
                LauncherAction(
                    id="win:close",
                    title="关闭窗口 · Close Window",
                    subtitle=f"向 {w.process or w.title} 发送关闭请求 (WM_CLOSE)",
                    icon_key="clear",
                    color_key="amber",
                    kind="close_window",
                    payload=w,
                    keywords="close quit kill 关闭 退出",
                )
            )
            actions.append(
                LauncherAction(
                    id="win:copy_title",
                    title="复制窗口标题 · Copy Window Title",
                    subtitle=w.title,
                    icon_key="copy",
                    color_key="accent",
                    kind="copy_text",
                    payload=w.title,
                    keywords="copy title 标题 复制",
                )
            )
            if target:
                actions.append(
                    LauncherAction(
                        id="win:copy_path",
                        title="复制进程路径 · Copy Process Path",
                        subtitle=target,
                        icon_key="copy",
                        color_key="cyan",
                        kind="copy_text",
                        payload=target,
                        keywords="copy path exe 路径 复制",
                    )
                )
            return actions

        # Custom TOML sub-actions for Favorites come FIRST
        if item.kind == "favorite":
            fav: FavoriteItem = item.payload
            for idx_a, fa in enumerate(fav.actions):
                actions.append(
                    LauncherAction(
                        id=f"fav_act:{idx_a}:{fa.name}",
                        title=fa.name,
                        subtitle=fa.subtitle or fa.command,
                        icon_key="play" if not fa.ask_args else "console",
                        color_key="teal" if fa.ask_args else "accent",
                        kind="fav_action",
                        payload=fa,
                        ask_args=fa.ask_args,
                        args_hint=fa.args_hint or f"输入「{fa.name}」的参数，回车执行…",
                        keywords=f"{fa.keywords} {fa.command}",
                        badge="自定义",
                    )
                )

        # Standard extended actions for app / sys_cmd / win_setting / favorite / fs_dir / fs_file
        unquoted_target = target.strip('"')
        is_dir_target = item.kind == "fs_dir" or (bool(unquoted_target) and os.path.isdir(unquoted_target))
        is_exec = (not is_dir_target) and self._is_executable_target(target)
        is_msc_or_cpl = (
            (not is_dir_target)
            and bool(target)
            and Path(target.strip().strip('"').split()[0]).suffix.lower() in (".msc", ".cpl")
        )

        if item.kind in ("app", "sys_cmd", "win_setting", "favorite", "fs_dir", "fs_file"):
            if is_exec or is_msc_or_cpl:
                actions.append(
                    LauncherAction(
                        id="act:admin",
                        title="以管理员身份运行 · Run as Administrator",
                        subtitle=f"UAC 提权运行: {target}",
                        icon_key="tools",
                        color_key="amber",
                        kind="run_admin",
                        payload=target,
                        keywords="admin uac root elevate 管理员 提权",
                        badge="动作",
                    )
                )
            if folder:
                if not is_dir_target:
                    actions.append(
                        LauncherAction(
                            id="act:open_dir",
                            title="打开所在目录 · Open Containing Folder",
                            subtitle=folder,
                            icon_key="folder",
                            color_key="amber",
                            kind="open_dir",
                            payload=folder,
                            keywords="folder dir explorer dc 目录 文件夹",
                            badge="动作",
                        )
                    )
                    actions.append(
                        LauncherAction(
                            id="act:browse_dir",
                            title="浏览所在目录 · Browse Containing Folder",
                            subtitle=folder,
                            icon_key="folder",
                            color_key="teal",
                            kind="browse_dir",
                            payload=folder,
                            keywords="browse list dir folder 浏览 目录 文件夹",
                            badge="目录",
                        )
                    )
                actions.append(
                    LauncherAction(
                        id="act:open_term",
                        title="在终端中打开目录 · Open Folder in Terminal",
                        subtitle=f"wt -d {folder}",
                        icon_key="dev",
                        color_key="teal",
                        kind="open_terminal",
                        payload=folder,
                        keywords="terminal wt cmd powershell 终端 命令行",
                        badge="动作",
                    )
                )
            can_args, args_hint = self.supports_direct_args(item)
            if can_args:
                actions.append(
                    LauncherAction(
                        id="act:run_args",
                        title="带参数运行… · Run with Arguments…",
                        subtitle="输入命令行参数后直接运行 (也可在列表按 / 直达)",
                        icon_key="console",
                        color_key="cyan",
                        kind="run_args",
                        payload=target,
                        ask_args=True,
                        args_hint=args_hint,
                        keywords="args arguments params 参数 命令行",
                        badge="动作",
                    )
                )
            if target:
                actions.append(
                    LauncherAction(
                        id="act:copy",
                        title="复制路径 / 命令 · Copy Path or Command",
                        subtitle=target,
                        icon_key="copy",
                        color_key="purple",
                        kind="copy_text",
                        payload=target,
                        keywords="copy path command 复制 路径 命令",
                        badge="动作",
                    )
                )

        if item.kind not in ("calc", "commander_reload", "window", "fs_dir", "fs_file"):
            pinned = self.is_topmost_for(query, item.id)
            actions.append(
                LauncherAction(
                    id="act:topmost",
                    title="取消当前搜索置顶 · Unpin from Query" if pinned else "设为当前搜索置顶 · Pin as Topmost",
                    subtitle=f"关键词: 「{query.strip() or '全部'}」",
                    icon_key="star",
                    color_key="teal",
                    kind="toggle_topmost",
                    payload=query,
                    keywords="pin topmost 置顶",
                    badge="动作",
                )
            )

        # For directory targets, append all child folders & files for recursive browsing
        if is_dir_target and folder:
            actions.extend(self.list_directory_actions(folder))

        return actions

    def filter_item_actions(
        self,
        actions: list[LauncherAction],
        filter_q: str,
        *,
        limit: int = 300,
    ) -> list[LauncherAction]:
        fq = filter_q.strip()
        if not fq:
            return list(actions[:limit])
        scored: list[tuple[int, int, LauncherAction]] = []
        for idx, act in enumerate(actions):
            sc = self._score_fields(fq, act.title, act.keywords, act.subtitle)
            if sc >= MIN_SCORE:
                scored.append((sc, -idx, act))
        scored.sort(key=lambda t: (-t[0], -t[1]))
        return [a for _, _, a in scored[:limit]]

    @staticmethod
    def _launch_as_admin_sync(raw_cmd: str, args_text: str = "") -> tuple[bool, str]:
        cmd = os.path.expandvars(raw_cmd).strip()
        if not cmd:
            return False, "命令为空"
        exe = cmd
        params = args_text.strip()
        if not os.path.exists(cmd):
            try:
                parts = shlex.split(cmd, posix=False)
                if parts:
                    exe = parts[0].strip('"')
                    rest = " ".join(parts[1:])
                    params = f"{rest} {params}".strip() if rest else params
            except ValueError:
                pass
        cwd = str(Path(exe).parent) if os.path.isfile(exe) else None
        try:
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params or None, cwd, 1)
            if rc > 32:
                return True, f"已以管理员身份启动: {Path(exe).name}"
            return False, f"管理员启动被取消或失败 (code={rc})"
        except Exception as exc:
            return False, f"管理员启动失败: {exc}"

    def execute_with_args(
        self,
        item: LauncherResult,
        args_text: str,
        *,
        on_done: Callable[[bool, str], None] | None = None,
    ) -> None:
        """Run *item* with command-line *args_text*."""
        self.record_use(item.id)
        if item.kind == "external_cmd":
            ext_app, ext_cmd = item.payload
            self.invoke_external_command(ext_app, ext_cmd, args=args_text, on_done=on_done)
            return
        target, folder = self._resolve_item_target(item)
        extra = expand_template_vars(args_text.strip())
        if item.kind == "favorite":
            fav: FavoriteItem = item.payload
            raw = fav.command
            if "{args}" in raw:
                final_cmd = expand_template_vars(
                    raw.replace("{args}", extra).replace("{target}", target).replace("{dir}", folder).replace("{name}", fav.name)
                )
            else:
                quoted = f'"{target}"' if (" " in target and not target.startswith('"')) else target
                final_cmd = f"{quoted} {extra}".strip()
            explicit_opener = fav.opener
        else:
            quoted = f'"{target}"' if (" " in target and not target.startswith('"')) else target
            final_cmd = f"{quoted} {extra}".strip()
            explicit_opener = "system"

        openers_snap = list(self.config.openers)

        def _run() -> None:
            ok, msg = _launch_command_detached(final_cmd, openers=openers_snap, explicit_opener=explicit_opener)
            self._log("ok" if ok else "err", "LAUNCH", msg)
            if on_done is not None:
                on_done(ok, msg)

        threading.Thread(target=_run, name="launcher-exec-args", daemon=True).start()

    def execute_item_action(
        self,
        item: LauncherResult,
        action: LauncherAction,
        *,
        args_text: str = "",
        query: str = "",
        on_copy: Callable[[str], None] | None = None,
        on_done: Callable[[bool, str], None] | None = None,
    ) -> None:
        """Execute a selected context *action* on *item*."""
        if action.kind == "copy_text":
            txt = str(action.payload or "")
            if on_copy is not None:
                on_copy(txt)
            if on_done is not None:
                on_done(True, f"已复制: {txt[:48]}")
            return

        if action.kind == "toggle_topmost":
            pinned = self.toggle_topmost(query, item.id)
            if on_done is not None:
                on_done(True, f"已置顶「{item.title}」" if pinned else f"已取消「{item.title}」的置顶")
            return

        if action.kind in ("open_dir", "fs_dir"):
            self.open_folder_with_opener(str(action.payload), on_done=on_done)
            return

        if action.kind == "fs_file":
            file_path = str(action.payload)
            openers_snap = list(self.config.openers)

            def _run_fs_file() -> None:
                ok, msg = _launch_command_detached(file_path, openers=openers_snap)
                self._log("ok" if ok else "err", "LAUNCH", msg)
                if on_done is not None:
                    on_done(ok, msg)

            threading.Thread(target=_run_fs_file, name="launcher-fs-file", daemon=True).start()
            return

        if action.kind == "open_terminal":
            folder = str(action.payload)
            wt_bin = shutil.which("wt.exe") or shutil.which("wt")
            cmd = f'"{wt_bin}" -d "{folder}"' if wt_bin else f'cmd.exe /k cd /d "{folder}"'

            def _run_term() -> None:
                ok, msg = _launch_command_detached(cmd, explicit_opener="system")
                self._log("ok" if ok else "err", "LAUNCH", msg)
                if on_done is not None:
                    on_done(ok, msg)

            threading.Thread(target=_run_term, name="launcher-term", daemon=True).start()
            return

        if action.kind == "close_window":
            w: OpenWindowInfo = action.payload
            WM_CLOSE = 0x0010
            ok = bool(ctypes.windll.user32.PostMessageW(w.hwnd, WM_CLOSE, 0, 0))
            if on_done is not None:
                on_done(ok, f"已发送关闭请求: {w.title}" if ok else f"关闭窗口失败: {w.title}")
            return

        if action.kind == "run_admin":
            raw = str(action.payload)

            def _run_adm() -> None:
                ok, msg = self._launch_as_admin_sync(raw, args_text=args_text)
                self._log("ok" if ok else "err", "LAUNCH", msg)
                if on_done is not None:
                    on_done(ok, msg)

            threading.Thread(target=_run_adm, name="launcher-admin", daemon=True).start()
            return

        if action.kind == "ext_run_alt_focus":
            ext_app, ext_cmd, alt_focus = action.payload
            self.invoke_external_command(ext_app, ext_cmd, args=args_text, focus=bool(alt_focus), on_done=on_done)
            return

        if action.kind == "ext_toggle_focus":
            app_id, cmd_id = action.payload
            new_focus = not self.should_focus_external(app_id, cmd_id)
            self.external_overrides.set_command(app_id, cmd_id, focus=new_focus)
            self.save_external_overrides()
            if on_done is not None:
                on_done(True, f"已设为{'切换焦点执行' if new_focus else '静默执行（不切焦点）'}")
            return

        if action.kind == "run_args":
            self.execute_with_args(item, args_text, on_done=on_done)
            return

        if action.kind == "fav_action":
            fa: FavoriteAction = action.payload
            target, folder = self._resolve_item_target(item)
            extra = expand_template_vars(args_text.strip())
            cmd_tpl = fa.command
            final_cmd = expand_template_vars(
                cmd_tpl.replace("{target}", target)
                .replace("{dir}", folder)
                .replace("{name}", item.title)
                .replace("{args}", extra)
            )
            if fa.admin:
                def _run_fa_adm() -> None:
                    ok, msg = self._launch_as_admin_sync(final_cmd)
                    self._log("ok" if ok else "err", "LAUNCH", msg)
                    if on_done is not None:
                        on_done(ok, msg)

                threading.Thread(target=_run_fa_adm, name="launcher-fav-admin", daemon=True).start()
                return
            openers_snap = list(self.config.openers)

            def _run_fa() -> None:
                ok, msg = _launch_command_detached(
                    final_cmd, openers=openers_snap, explicit_opener=fa.opener
                )
                self._log("ok" if ok else "err", "LAUNCH", msg)
                if on_done is not None:
                    on_done(ok, msg)

            threading.Thread(target=_run_fa, name="launcher-fav-act", daemon=True).start()
            return
