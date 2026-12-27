"""Unified KeyDeck Launcher engine (Calculator + Commander + Favorites + Win Settings + Scanned Apps)."""

from __future__ import annotations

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

from ..core.config_store import ConfigStore
from ..core.keymap import WindowInfo
from .calculator import evaluate_expression
from .commander.action_engine import execute_action
from .commander.command_config import Command, CommandConfig
from .commander.matcher import MIN_SCORE
from .pinyin_match import fuzzy_pinyin_score
from .config import (
    FavoriteItem,
    LauncherConfig,
    LauncherGroup,
    OpenerRule,
    WinSettingItem,
    load_favorites_merged,
    load_launcher_config_merged,
    load_mru,
    load_topmost_merged,
    load_win_settings_merged,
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
    kind: str  # "calc" | "commander" | "commander_reload" | "favorite" | "win_setting" | "app"
    score: int
    payload: Any
    is_topmost: bool = False
    use_count: int = 0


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
        self.scanner = ProgramScanner()
        self.scanner.start_scan(self.config, on_done=self._on_scan_done)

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

    def _score_fields(self, query: str, *fields: str) -> int:
        best = 0
        for idx, text in enumerate(fields):
            if not text:
                continue
            s = fuzzy_pinyin_score(query, text)
            if idx > 0 and s > 0:
                s = max(MIN_SCORE, int(s * 0.88))
            if s > best:
                best = s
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
