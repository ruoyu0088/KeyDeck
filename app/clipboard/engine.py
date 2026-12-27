"""Unified KeyDeck Clipboard Manager engine (SQLite history + TOML groups + merge paste)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..core.config_store import ConfigStore
from ..core.keymap import KeyAction
from ..core.template_vars import expand_template_vars
from ..core.win32_input import ActionSender
from ..launcher.commander.matcher import MIN_SCORE
from ..launcher.pinyin_match import fuzzy_pinyin_score
from .config import (
    ClipGroup,
    ClipItem,
    ClipboardConfig,
    load_clipboard_config_merged,
    load_clips_merged,
    save_clipboard_config_delta,
    save_clips_delta,
)
from .store import ClipboardStore, HistoryEntry
from .win32_clip import (
    ClipboardMonitorThread,
    write_clipboard_files,
    write_clipboard_image_file,
    write_clipboard_text,
)


@dataclass
class ClipSearchResult:
    uid: str  # unique id for multi-select (e.g. "clip:0", "hist:42", "grp:common")
    source: str  # "group_dir" | "clip" | "history"
    kind: str  # "group" | "text" | "rich" | "image" | "files"
    title: str
    preview: str
    full_text: str
    badge: str
    color_key: str
    pinned: bool
    score: int
    payload: Any  # ClipGroup | ClipItem | HistoryEntry
    # Unified display metadata
    body_lines: list[str] | None = None
    source_label: str = ""
    clip_title: str = ""
    kind_label: str = ""
    timestamp: float = 0.0
    char_count: int = 0
    line_count: int = 1
    size_label: str = ""


def _one_line_preview(text: str, max_chars: int = 120) -> str:
    s = " ".join(text.replace("\r\n", "\n").replace("\r", "\n").split())
    return (s[:max_chars] + "…") if len(s) > max_chars else s


def extract_body_lines(text: str, max_lines: int = 8) -> tuple[list[str], int]:
    """Extract clean display lines starting from first non-blank text (skipping leading blank lines & whitespace)."""
    if not text:
        return ([""], 1)
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n")
    # Trim leading & trailing blank/whitespace-only lines
    start = 0
    while start < len(raw_lines) and not raw_lines[start].strip():
        start += 1
    end = len(raw_lines)
    while end > start and not raw_lines[end - 1].strip():
        end -= 1
    core = raw_lines[start:end]
    if not core:
        return ([""], 1)

    total_lines = len(core)
    sample = core[: max(1, max_lines)]
    # Compute common leading indent on subsequent non-blank lines (line 0 always starts from text)
    sub_indents = [len(ln) - len(ln.lstrip(" ")) for ln in sample[1:] if ln.strip()]
    first_indent = len(sample[0]) - len(sample[0].lstrip(" "))
    common_indent = min([first_indent, *sub_indents]) if sub_indents else first_indent

    out: list[str] = []
    for idx, ln in enumerate(sample):
        if idx == 0:
            out.append(ln.lstrip())
        elif not ln.strip():
            out.append("")
        else:
            out.append(ln[common_indent:].rstrip() if common_indent > 0 and len(ln) >= common_indent else ln.rstrip())
    return (out, total_lines)


def format_relative_time(ts: float, now: float | None = None) -> str:
    """Format a UNIX timestamp into a concise Chinese relative or clock string."""
    if ts <= 0:
        return ""
    cur = time.time() if now is None else now
    dt = max(0.0, cur - ts)
    if dt < 60:
        return "刚刚"
    if dt < 3600:
        return f"{int(dt // 60)}分钟前"
    lt = time.localtime(ts)
    cn = time.localtime(cur)
    if lt.tm_year == cn.tm_year and lt.tm_yday == cn.tm_yday:
        return time.strftime("%H:%M", lt)
    return time.strftime("%m-%d %H:%M", lt)


class ClipboardEngine:
    """Coordinates clipboard monitoring, SQLite history, TOML groups, search, and pasting."""

    def __init__(
        self,
        configs_dir: Path,
        data_dir: Path,
        *,
        config_store: ConfigStore | None = None,
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self.config_store = config_store or ConfigStore.single_dir(configs_dir)
        self.configs_dir = self.config_store.user_dir
        self.data_dir = data_dir.resolve()
        self.on_log = on_log

        self.config_path = self.config_store.read_path("clipboard.toml")
        self.clips_path = self.config_store.read_path("clips.toml")
        self.db_path = self.data_dir / "clipboard.db"

        self.config: ClipboardConfig = load_clipboard_config_merged(
            *self.config_store.read_pair("clipboard.toml")
        )
        self.groups, self.clips = load_clips_merged(
            *self.config_store.read_pair("clips.toml")
        )
        self.store = ClipboardStore(self.db_path)

        self._monitor: ClipboardMonitorThread | None = None
        self._sender = ActionSender()
        self._revision: int = 0
        self._clip_last_used: dict[str, float] = {}

    def _log(self, level: str, src: str, msg: str) -> None:
        if self.on_log is not None:
            self.on_log(level, src, msg)

    @property
    def revision(self) -> int:
        return self._revision

    def start(self) -> None:
        if not self.config.enabled:
            return
        self._sender.start()
        if self._monitor is None or not self._monitor.is_alive():
            self._monitor = ClipboardMonitorThread(
                on_captured=self._on_captured,
                is_excluded=self._is_excluded_process,
            )
            self._monitor.start()
            self._log("ok", "CLIP", "剪贴板监听已启动 (WM_CLIPBOARDUPDATE)")

    def stop(self) -> None:
        if self._monitor is not None:
            self._monitor.stop()
            self._monitor = None
        self._sender.stop()
        self.store.close()

    def _is_excluded_process(self, proc_name: str) -> bool:
        if not proc_name:
            return False
        low = proc_name.lower()
        return any(low == ex.lower() for ex in self.config.exclude_processes)

    def _on_captured(self, snap: dict, source_app: str) -> None:
        if not self.config.enabled:
            return
        kind = snap.get("kind")
        if kind == "files":
            self.store.add_files(snap["files"], source_app=source_app, max_history=self.config.max_history)
            self._revision += 1
        elif kind == "text":
            self.store.add_text(
                snap["text"],
                html_bytes=snap.get("html", b""),
                rtf_bytes=snap.get("rtf", b""),
                source_app=source_app,
                max_history=self.config.max_history,
            )
            self._revision += 1
        elif kind == "image":
            self.store.add_image(
                snap["png"],
                int(snap["w"]),
                int(snap["h"]),
                source_app=source_app,
                max_history=self.config.max_history,
            )
            self._revision += 1

    def group_map(self) -> dict[str, ClipGroup]:
        return {g.id: g for g in self.groups}

    def save_config(self) -> None:
        dst = self.config_store.write_path("clipboard.toml")
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("clipboard.toml")
        save_clipboard_config_delta(self.config, repo, dst)
        self.config_path = self.config_store.read_path("clipboard.toml")

    def save_clips(self) -> None:
        dst = self.config_store.write_path("clips.toml")
        repo = None if self.config_store.is_direct_repo_mode else self.config_store.repo_path("clips.toml")
        save_clips_delta(self.groups, self.clips, repo, dst)
        self.clips_path = self.config_store.read_path("clips.toml")
        self._revision += 1

    def reload_all(self) -> str:
        self.config_path = self.config_store.read_path("clipboard.toml")
        self.clips_path = self.config_store.read_path("clips.toml")
        self.config = load_clipboard_config_merged(*self.config_store.read_pair("clipboard.toml"))
        self.groups, self.clips = load_clips_merged(*self.config_store.read_pair("clips.toml"))
        self._revision += 1
        return f"已重载剪贴板配置: {len(self.groups)} 分组 · {len(self.clips)} 固定片段 · {self.store.count()} 条历史"

    def save_history_to_group(self, entry: HistoryEntry, group_id: str, title: str = "") -> ClipItem:
        t = title.strip() or _one_line_preview(entry.text, 32)
        item = ClipItem(title=t, content=entry.text, group=group_id or "common")
        self.clips.append(item)
        self.save_clips()
        return item

    def _score(self, query: str, *fields: str) -> int:
        best = 0
        for idx, text in enumerate(fields):
            if not text:
                continue
            s = fuzzy_pinyin_score(query, text)
            if idx > 0 and s > 0:
                s = max(MIN_SCORE, int(s * 0.90))
            if s > best:
                best = s
        return best

    def search(
        self,
        raw_query: str,
        *,
        filter_kind: str = "all",  # "all" | "groups" | "text" | "image" | "files"
        active_group_id: str = "",
        history_limit: int = 200,
    ) -> list[ClipSearchResult]:
        q_l = raw_query.lstrip()
        gmap = self.group_map()

        # Mode A: ";" prefix or filter_kind == "groups" -> show group directory to pick & enter!
        group_dir_mode = (not active_group_id) and (filter_kind == "groups" or q_l.startswith(";"))
        if group_dir_mode:
            gq = q_l[1:].strip() if q_l.startswith(";") else q_l.strip()
            # Support ";groupname keyword" -> jump straight into matching group's clips!
            if " " in gq:
                g_tok, c_tok = gq.split(" ", 1)
                matched_gid = ""
                best_gs = 0
                for g in self.groups:
                    sc = self._score(g_tok, g.name, g.id)
                    if sc > best_gs:
                        best_gs = sc
                        matched_gid = g.id
                if matched_gid and best_gs >= MIN_SCORE:
                    return self.search(c_tok, filter_kind="all", active_group_id=matched_gid)

            out_grps: list[ClipSearchResult] = []
            for g in self.groups:
                cnt = sum(1 for c in self.clips if c.enabled and c.group == g.id)
                if not gq:
                    sc = 100
                else:
                    sc = self._score(gq, g.name, g.id)
                    if sc < MIN_SCORE:
                        continue
                out_grps.append(
                    ClipSearchResult(
                        uid=f"grp:{g.id}",
                        source="group_dir",
                        kind="group",
                        title=g.name,
                        preview=f"按 Enter 进入分组 · 共 {cnt} 条常用片段",
                        full_text=g.name,
                        badge=f"{cnt} 项",
                        color_key=g.color,
                        pinned=False,
                        score=sc,
                        payload=g,
                    )
                )
            out_grps.sort(key=lambda r: (-r.score, r.title.lower()))
            return out_grps

        q = q_l.strip()
        results: list[ClipSearchResult] = []

        # 1. Pinned group clips from configs/clips.toml
        if active_group_id or filter_kind in ("all", "text"):
            for idx, clip in enumerate(self.clips):
                if not clip.enabled:
                    continue
                if active_group_id and clip.group != active_group_id:
                    continue
                grp = gmap.get(clip.group)
                g_name = grp.name if grp else clip.group
                g_col = grp.color if grp else "accent"
                used_ts = self._clip_last_used.get(f"{clip.group}:{clip.title}", 0.0)
                if not q:
                    sc = 95 if active_group_id else (90 if used_ts > 0 else 55)
                else:
                    sc = self._score(q, clip.title, clip.content[:300], clip.keywords, g_name)
                    if sc < MIN_SCORE:
                        continue
                    sc += 15 + (6 if used_ts > 0 else 0)
                body_lines, line_cnt = extract_body_lines(clip.content, max_lines=8)
                char_cnt = len(clip.content)
                results.append(
                    ClipSearchResult(
                        uid=f"clip:{idx}:{clip.title}",
                        source="clip",
                        kind="text",
                        title=clip.title,
                        preview=_one_line_preview(clip.content, 110),
                        full_text=clip.content,
                        badge=g_name,
                        color_key=g_col,
                        pinned=True,
                        score=sc,
                        payload=clip,
                        body_lines=body_lines,
                        source_label=g_name,
                        clip_title=clip.title,
                        kind_label="文本",
                        timestamp=used_ts,
                        char_count=char_cnt,
                        line_count=line_cnt,
                        size_label=f"{char_cnt}字",
                    )
                )

        # If inside a specific TOML group, sort recently pasted clips first
        if active_group_id:
            if not q:
                results.sort(
                    key=lambda r: (
                        -self._clip_last_used.get(f"{r.payload.group}:{r.payload.title}", 0.0),
                        r.title.lower(),
                    )
                )
            else:
                results.sort(key=lambda r: (-r.score, r.title.lower()))
            return results

        # 2. SQLite clipboard history
        hist_entries = self.store.list_recent(limit=history_limit)
        for rank, entry in enumerate(hist_entries):
            if filter_kind == "text" and entry.kind not in ("text", "rich"):
                continue
            if filter_kind == "image" and entry.kind != "image":
                continue
            if filter_kind == "files" and entry.kind != "files":
                continue

            if not q:
                # Preserve exact recency order (pinned first, then newest)
                sc = (120 if entry.pinned else 80) - min(rank, 70)
            else:
                sc = self._score(q, entry.text[:400], entry.source_app)
                if sc < MIN_SCORE:
                    continue
                if entry.pinned:
                    sc += 12

            if entry.kind == "rich":
                badge, col = "富文本", "purple"
            elif entry.kind == "image":
                badge, col = "图片", "teal"
            elif entry.kind == "files":
                badge, col = f"文件({len(entry.files)})", "amber"
            else:
                badge, col = "文本", "cyan"

            if entry.kind == "files":
                body_lines = list(entry.files[:8]) if entry.files else [entry.text]
                line_cnt = max(1, len(entry.files))
                char_cnt = sum(len(f) for f in entry.files)
                size_lbl = f"{len(entry.files)}个文件"
            elif entry.kind == "image":
                dim_txt = f"图片 {entry.image_w}×{entry.image_h}" if entry.image_w > 0 else "图片"
                body_lines = [dim_txt]
                line_cnt = 1
                char_cnt = 0
                size_lbl = f"{entry.image_w}×{entry.image_h}" if entry.image_w > 0 else ""
            else:
                body_lines, line_cnt = extract_body_lines(entry.text, max_lines=8)
                char_cnt = len(entry.text)
                size_lbl = f"{char_cnt}字"

            lines = [ln.strip() for ln in entry.text.splitlines() if ln.strip()]
            first_line = _one_line_preview(lines[0] if lines else entry.text, 64)
            second_line = _one_line_preview(" ".join(lines[1:]), 110) if len(lines) > 1 else (entry.source_app or badge)
            results.append(
                ClipSearchResult(
                    uid=f"hist:{entry.id}",
                    source="history",
                    kind=entry.kind,
                    title=first_line,
                    preview=second_line,
                    full_text=entry.text,
                    badge=badge,
                    color_key=col,
                    pinned=entry.pinned,
                    score=sc,
                    payload=entry,
                    body_lines=body_lines,
                    source_label=entry.source_app or "",
                    clip_title="",
                    kind_label=badge,
                    timestamp=entry.updated_at,
                    char_count=char_cnt,
                    line_count=line_cnt,
                    size_label=size_lbl,
                )
            )

        if not q:
            # Empty query: pinned history first, then newest / most-recently-pasted (history or clip)
            def _empty_key(r: ClipSearchResult) -> tuple[int, float, int]:
                if r.source == "history":
                    ent: HistoryEntry = r.payload
                    return (0 if ent.pinned else 1, -ent.updated_at, 0)
                used = self._clip_last_used.get(f"{r.payload.group}:{r.payload.title}", 0.0)
                return (1 if used > 0 else 2, -used, 0)

            results.sort(key=_empty_key)
        else:
            results.sort(key=lambda r: (-r.score, 0 if r.source == "clip" else 1))
        return results[:200]

    @staticmethod
    def plain_text_for_item(item: ClipSearchResult) -> str:
        """Return clean plain text for Shift+Enter paste (full file paths joined by \\n for files)."""
        if item.source == "history" and item.kind == "files":
            ent: HistoryEntry = item.payload
            return "\n".join(ent.files) if ent.files else item.full_text
        if item.source == "clip":
            return expand_template_vars(item.full_text)
        return item.full_text

    def paste_items(
        self,
        items: list[ClipSearchResult],
        *,
        plain_only: bool = False,
        send_ctrl_v: bool = True,
        on_done: Callable[[bool, str], None] | None = None,
    ) -> None:
        """Write one or multiple (merged) items to clipboard and optionally send Ctrl+V."""
        if not items:
            return
        sep = self.config.merge_separator

        # Record paste recency immediately so recently pasted items bubble to the top
        now_ts = time.time()
        for it in items:
            if it.source == "history":
                self.store.touch(it.payload.id)
            elif it.source == "clip":
                self._clip_last_used[f"{it.payload.group}:{it.payload.title}"] = now_ts
        self._revision += 1

        def _worker() -> None:
            if self._monitor is not None:
                self._monitor.suppress_briefly(0.65)
            ok = False
            desc = ""

            if len(items) == 1:
                it = items[0]
                if it.source == "clip":
                    expanded = expand_template_vars(it.full_text)
                    ok = write_clipboard_text(expanded, plain_only=True)
                    desc = f"已粘贴片段: {it.title}"
                elif it.source == "history":
                    ent: HistoryEntry = it.payload
                    if ent.kind == "image" and not plain_only:
                        ok = write_clipboard_image_file(ent.image_path)
                        desc = f"已粘贴图片 ({ent.image_w}×{ent.image_h})"
                    elif ent.kind == "files":
                        if plain_only:
                            ok = write_clipboard_text(self.plain_text_for_item(it), plain_only=True)
                            desc = f"已粘贴 {len(ent.files)} 个文件路径"
                        else:
                            ok = write_clipboard_files(list(ent.files))
                            desc = f"已粘贴 {len(ent.files)} 个文件"
                    else:
                        ok = write_clipboard_text(
                            ent.text,
                            html_bytes=ent.html_bytes,
                            rtf_bytes=ent.rtf_bytes,
                            plain_only=plain_only,
                        )
                        desc = "已纯文本粘贴" if plain_only else "已粘贴剪贴板项"
            else:
                # Multi-select merge paste!
                all_files = all(it.kind == "files" and it.source == "history" for it in items)
                if all_files and not plain_only:
                    merged_files: list[str] = []
                    for it in items:
                        for f in it.payload.files:
                            if f not in merged_files:
                                merged_files.append(f)
                    ok = write_clipboard_files(merged_files)
                    desc = f"已合并粘贴 {len(merged_files)} 个文件"
                else:
                    merged_text = sep.join(self.plain_text_for_item(it) for it in items)
                    ok = write_clipboard_text(merged_text, plain_only=True)
                    desc = f"已合并粘贴 {len(items)} 条内容"

            if ok and send_ctrl_v:
                time.sleep(0.08)
                self._sender.submit(KeyAction(ord("V"), (0xA2,), "ctrl+v"))

            self._log("ok" if ok else "err", "CLIP", desc if ok else "写入剪贴板失败")
            if on_done is not None:
                on_done(ok, desc if ok else "写入剪贴板失败")

        threading.Thread(target=_worker, daemon=True, name="clipboard-paste").start()
