"""Unified in-app TOML editor for all KeyDeck & Commander configuration files."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import CodeEditor, ThemePalette, accent_button, open_in_explorer, trim_label, u32, with_alpha


@dataclass
class TomlFileEntry:
    path: Path
    rel_name: str
    section: str
    short_tag: str
    desc: str


_KNOWN_META: dict[str, tuple[str, str, str]] = {
    "launcher.toml": ("启动器", "主配置", "热键、扫描目录、字号与自动隐藏"),
    "favorites.toml": ("启动器", "启动项", "自定义分组、矢量图标与常用命令"),
    "win_settings.toml": ("启动器", "系统设置", "Windows ms-settings: 与系统工具清单"),
    "launcher_topmost.toml": ("启动器", "查询置顶", "Set as topmost for this query 置顶规则"),
    "clipboard.toml": ("剪贴板", "主配置", "停靠方向、宽高、历史上限与排除进程"),
    "clips.toml": ("剪贴板", "分组片段", "剪贴板常用分组与固定文本片段"),
    "commander/commands.toml": ("窗口命令", "主规则", "Flow Commander 窗口快捷键与宏"),
    "enhancements.toml": ("键盘配置", "键盘增强", "F13 / j 键层、应用热键与文本展开"),
    "app.toml": ("键盘配置", "应用状态", "防抖阈值、映射开关与当前方案"),
}


def _describe_toml(configs_dir: Path, p: Path) -> TomlFileEntry:
    rel = p.relative_to(configs_dir).as_posix()
    if rel in _KNOWN_META:
        sec, tag, desc = _KNOWN_META[rel]
    elif rel.startswith("commander/"):
        sec, tag, desc = "窗口命令", "菜单", "Commander 扩展窗口菜单规则"
    else:
        sec, tag, desc = "遥控器方案", "方案", "遥控器按键映射方案"
    return TomlFileEntry(path=p, rel_name=rel, section=sec, short_tag=tag, desc=desc)


class TomlEditorPanel:
    """Split-pane TOML source editor covering every .toml under configs/."""

    def __init__(
        self,
        *,
        configs_dir: Path,
        on_saved: Callable[[Path, str], tuple[bool, str]],
        toast: Callable[[str, str], None],
    ) -> None:
        self.configs_dir = configs_dir.resolve()
        self.on_saved = on_saved
        self.toast = toast

        self._files: list[TomlFileEntry] = []
        self._current_path: Path | None = None
        self._syntax_error: str = ""
        self._last_checked_text: str = ""

        self.editor = CodeEditor(
            "##kd_all_toml_editor",
            text="",
            language="TOML",
            show_toolbar=True,
            on_save=self._save_current,
        )
        self.refresh_file_list()

    def refresh_file_list(self) -> None:
        found: list[Path] = []
        if self.configs_dir.exists():
            for p in sorted(self.configs_dir.glob("*.toml"), key=lambda x: x.name.lower()):
                if p.name == "launcher_mru.toml":
                    continue
                found.append(p)
            cmd_dir = self.configs_dir / "commander"
            if cmd_dir.exists():
                for p in sorted(cmd_dir.glob("*.toml"), key=lambda x: x.name.lower()):
                    found.append(p)

        sec_order = ["启动器", "剪贴板", "窗口命令", "键盘配置", "遥控器方案"]
        file_order = [
            "launcher.toml",
            "favorites.toml",
            "win_settings.toml",
            "launcher_topmost.toml",
            "clipboard.toml",
            "clips.toml",
            "commander/commands.toml",
            "enhancements.toml",
            "app.toml",
        ]
        entries = [_describe_toml(self.configs_dir, p) for p in found]
        entries.sort(
            key=lambda e: (
                sec_order.index(e.section) if e.section in sec_order else 99,
                file_order.index(e.rel_name) if e.rel_name in file_order else 99,
                e.rel_name.lower(),
            )
        )
        self._files = entries

        if self._current_path is None or not self._current_path.exists():
            if self._files:
                self.select_file(self._files[0].path)

    def select_file(self, path: Path) -> None:
        resolved = path.resolve()
        self._current_path = resolved
        try:
            content = resolved.read_text(encoding="utf-8")
        except OSError as exc:
            content = f"# 无法读取文件: {exc}\n"
        self.editor.set_text(content, mark_clean=True)
        self._last_checked_text = ""
        self._check_syntax(content)

    def _check_syntax(self, text: str) -> bool:
        if text == self._last_checked_text:
            return not self._syntax_error
        self._last_checked_text = text
        try:
            tomllib.loads(text)
            self._syntax_error = ""
            return True
        except Exception as exc:
            self._syntax_error = str(exc).splitlines()[0]
            return False

    def _save_current(self, text: str) -> None:
        if self._current_path is None:
            return
        if not self._check_syntax(text):
            self.toast(f"TOML 语法错误: {self._syntax_error}", "err")
            return
        ok, msg = self.on_saved(self._current_path, text)
        if ok:
            self.editor.mark_clean()
            self.toast(msg or f"已保存并热重载 {self._current_path.name}", "ok")
        else:
            self.toast(msg or "保存失败", "err")

    def render(self, theme: ThemePalette) -> None:
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(230.0, min(275.0, avail.x * 0.24))
        right_w = max(320.0, avail.x - left_w - gap)
        h = max(220.0, avail.y)

        # Left: Compact single-line grouped TOML file list
        imgui.begin_child("##TomlFileList", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.align_text_to_frame_padding()
            imgui.text("配置文件")
            imgui.same_line(max(120.0, left_w - 64.0))
            if imgui.small_button("刷新##toml_ref"):
                self.refresh_file_list()
            imgui.separator()

            dl = imgui.get_window_draw_list()
            cur_sec = ""
            row_h = max(26.0, imgui.get_text_line_height() + 10.0)
            for entry in self._files:
                if entry.section != cur_sec:
                    if cur_sec:
                        imgui.spacing()
                    cur_sec = entry.section
                    imgui.text_colored(theme.text_muted, cur_sec)

                selected = self._current_path is not None and entry.path.resolve() == self._current_path
                dirty = selected and getattr(self.editor, "is_dirty", False)

                p0 = imgui.get_cursor_screen_pos()
                row_w = imgui.get_content_region_avail().x
                p1 = ImVec2(p0.x + row_w, p0.y + row_h)

                if selected:
                    dl.add_rect_filled(p0, p1, u32(with_alpha(theme.accent, 0.20 if theme.is_dark else 0.13)), 5.0)
                    dl.add_rect_filled(
                        ImVec2(p0.x, p0.y + 4.0), ImVec2(p0.x + 3.0, p1.y - 4.0), u32(theme.accent), 1.5
                    )

                if imgui.invisible_button(f"##tf_{entry.rel_name}", ImVec2(row_w, row_h)):
                    if not selected:
                        self.select_file(entry.path)

                if imgui.is_item_hovered():
                    if not selected:
                        dl.add_rect_filled(p0, p1, u32(with_alpha(theme.text, 0.06)), 5.0)
                    imgui.set_tooltip(f"{entry.rel_name}\n{entry.desc}")

                # Right-aligned short Chinese tag
                tag_sz = imgui.calc_text_size(entry.short_tag)
                tag_x = p1.x - tag_sz.x - 8.0
                ty = p0.y + (row_h - tag_sz.y) * 0.5
                dl.add_text(
                    ImVec2(tag_x, ty),
                    u32(theme.accent if selected else theme.text_muted),
                    entry.short_tag,
                )

                # Left-aligned filename (+ dirty asterisk)
                fname = entry.path.name + (" *" if dirty else "")
                max_name_w = max(60.0, tag_x - p0.x - 16.0)
                fname_disp = trim_label(fname, max_name_w)
                dl.add_text(ImVec2(p0.x + 10.0, ty), u32(theme.text), fname_disp)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right: Toolbar + CodeEditor
        imgui.begin_child(
            "##TomlEditorPane",
            ImVec2(right_w, h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            cur_text = self.editor.text
            valid = self._check_syntax(cur_text)

            with accent_button(theme):
                if imgui.button("校验并保存 (Ctrl+S)"):
                    self._save_current(cur_text)
            imgui.same_line()
            if imgui.button("从磁盘重载") and self._current_path is not None:
                self.select_file(self._current_path)
                self.toast(f"已从磁盘重新加载 {self._current_path.name}", "info")
            imgui.same_line()
            if imgui.button("外部打开") and self._current_path is not None:
                try:
                    os.startfile(str(self._current_path))  # type: ignore[attr-defined]
                except Exception:
                    open_in_explorer(str(self._current_path.parent))
            imgui.same_line(0.0, 14.0)
            if valid:
                imgui.text_colored(theme.green, "✓ TOML 语法有效")
            else:
                imgui.text_colored(theme.red, f"✗ {self._syntax_error[:64]}")

            if self._current_path is not None:
                imgui.text_colored(theme.text_muted, str(self._current_path))
            imgui.separator()

            ed_h = max(140.0, imgui.get_content_region_avail().y)
            self.editor.render(width=-1.0, height=ed_h)
        finally:
            imgui.end_child()
