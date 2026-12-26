"""Unified in-app TOML editor for all KeyDeck & Commander configuration files."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import CodeEditor, ThemePalette, accent_button, open_in_explorer


@dataclass
class TomlFileEntry:
    path: Path
    rel_name: str
    label: str
    desc: str


_KNOWN_LABELS: dict[str, tuple[str, str]] = {
    "launcher.toml": ("启动器主配置", "热键、扫描目录、字号与自动隐藏"),
    "favorites.toml": ("自定义启动项", "分组、矢量图标与常用命令"),
    "win_settings.toml": ("Windows 常用设置", "ms-settings: 与系统工具清单"),
    "enhancements.toml": ("主键盘增强与短语", "F13 / j 键层、应用热键与文本展开"),
    "app.toml": ("应用状态配置", "防抖阈值、映射开关与当前方案"),
    "commander/commands.toml": ("Commander 窗口命令", "按进程/窗口标题匹配的快捷键与宏"),
}


def _describe_toml(configs_dir: Path, p: Path) -> TomlFileEntry:
    rel = p.relative_to(configs_dir).as_posix()
    if rel in _KNOWN_LABELS:
        lbl, desc = _KNOWN_LABELS[rel]
    elif rel.startswith("commander/"):
        lbl = f"菜单: {p.stem}"
        desc = "Commander 扩展窗口菜单规则"
    else:
        lbl = f"遥控器: {p.stem}"
        desc = "遥控器按键映射方案"
    return TomlFileEntry(path=p, rel_name=rel, label=lbl, desc=desc)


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

        order = [
            "launcher.toml",
            "favorites.toml",
            "win_settings.toml",
            "commander/commands.toml",
            "enhancements.toml",
            "app.toml",
        ]
        entries = [_describe_toml(self.configs_dir, p) for p in found]
        entries.sort(
            key=lambda e: (
                order.index(e.rel_name) if e.rel_name in order else 100,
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
        left_w = max(215.0, min(260.0, avail.x * 0.24))
        right_w = max(320.0, avail.x - left_w - gap)
        h = max(220.0, avail.y)

        # Left: TOML file list
        imgui.begin_child("##TomlFileList", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.align_text_to_frame_padding()
            imgui.text("配置文件列表")
            imgui.same_line(max(110.0, left_w - 64.0))
            if imgui.small_button("刷新##toml_ref"):
                self.refresh_file_list()
            imgui.separator()

            for entry in self._files:
                selected = self._current_path is not None and entry.path.resolve() == self._current_path
                dirty_mark = " *" if (selected and getattr(self.editor, "is_dirty", False)) else ""
                if imgui.selectable(f"{entry.label}{dirty_mark}##tf_{entry.rel_name}", selected)[0]:
                    if not selected:
                        self.select_file(entry.path)
                if imgui.is_item_hovered():
                    imgui.set_tooltip(f"{entry.rel_name}\n{entry.desc}")
                imgui.indent(8.0)
                imgui.text_colored(theme.text_muted, entry.rel_name)
                imgui.unindent(8.0)
                imgui.spacing()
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
