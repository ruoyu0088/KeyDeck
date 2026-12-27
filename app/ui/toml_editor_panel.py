"""KeyDeck preset wrapper around imgui-kit's multi-file TomlEditorPanel with WYSIWYG two-layer switching."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from imgui_bundle import ImVec2, imgui
from imgui_kit import (
    MessageDialog,
    ThemePalette,
    TomlEditorPanel as _KitTomlEditorPanel,
    TomlFileEntry,
    accent_button,
    current_theme,
    u32,
    with_alpha,
)
from imgui_kit.widgets.helpers import open_in_explorer, trim_label

from ..core.app_log import log_event
from ..core.config_store import ConfigStore

_KNOWN_META: dict[str, tuple[str, str, str]] = {
    "launcher.toml": ("启动器", "主配置", "热键、扫描目录、字号与自动隐藏"),
    "favorites.toml": ("启动器", "启动项", "自定义分组、矢量图标与常用命令"),
    "win_settings.toml": ("启动器", "系统设置", "Windows ms-settings: 与系统工具清单"),
    "launcher_topmost.toml": ("启动器", "查询置顶", "Set as topmost for this query 置顶规则"),
    "clipboard.toml": ("剪贴板", "主配置", "停靠方向、宽高、样式与排除进程"),
    "clips.toml": ("剪贴板", "分组片段", "剪贴板常用分组与固定文本片段"),
    "screenshot.toml": ("截图", "主配置", "保存目录、命名模板、UIA 树与放大镜"),
    "commander/commands.toml": ("窗口命令", "主规则", "Flow Commander 窗口快捷键与宏"),
    "commander/dc_commands.toml": ("窗口命令", "DC 命令", "Double Commander 内部命令清单 (cm_Xxx)"),
    "enhancements.toml": ("键盘配置", "键盘增强", "F13 / j 键层、应用热键与文本展开"),
    "app.toml": ("键盘配置", "应用状态", "防抖阈值、映射开关与当前方案"),
}

_SECTION_ORDER = ["启动器", "剪贴板", "截图", "窗口命令", "键盘配置", "遥控器方案"]
_FILE_ORDER = list(_KNOWN_META.keys())


def _local_placeholder(rel: str) -> str:
    return (
        f"# 本地增量配置：configs.local/{rel}\n"
        f"# 仅填写需要覆盖或新增的配置项，保存后自动与 configs/{rel} 合并生效。\n\n"
    )


def _describe_keydeck_toml(store: ConfigStore, rel: str, p: Path) -> TomlFileEntry:
    if rel in _KNOWN_META:
        sec, role, desc = _KNOWN_META[rel]
    elif rel.startswith("commander/"):
        sec, role, desc = "窗口命令", "菜单", "Commander 扩展窗口菜单规则"
    else:
        sec, role, desc = "遥控器方案", "方案", "遥控器按键映射方案"

    kind = store.source_kind(rel)
    if kind == "override":
        src_hint = "默认 + 本地合并"
    elif kind == "local_only":
        src_hint = "仅本地 configs.local"
    elif kind == "direct":
        src_hint = "仓库直编 configs"
    else:
        src_hint = "仅仓库默认 configs"

    return TomlFileEntry(
        path=p,
        rel_name=rel,
        section=sec,
        short_tag=role,
        desc=f"[{src_hint}] {desc}",
    )


def _draw_status_dot(
    dl: imgui.ImDrawList,
    cx: float,
    cy: float,
    kind: str,
    th: ThemePalette,
) -> None:
    """Draw a crisp vector status indicator: ○ default, ● default+local, ◆ local-only."""
    if kind == "override":
        dl.add_circle_filled(ImVec2(cx, cy), 4.0, u32(th.teal), 12)
    elif kind == "local_only":
        r = 4.3
        dl.add_quad_filled(
            ImVec2(cx, cy - r),
            ImVec2(cx + r, cy),
            ImVec2(cx, cy + r),
            ImVec2(cx - r, cy),
            u32(th.amber),
        )
    else:
        dl.add_circle(ImVec2(cx, cy), 3.6, u32(th.text_muted), 12, 1.4)


class TomlEditorPanel(_KitTomlEditorPanel):
    """WYSIWYG two-layer TOML editor: vector status dots, role tags, and F1/F2 layer switch."""

    def __init__(
        self,
        *,
        configs_dir: Path,
        config_store: ConfigStore | None = None,
        on_saved: Callable[[Path, str], tuple[bool, str]],
        on_reload_rel: Callable[[str], str] | None = None,
        toast: Callable[[str, str], None],
    ) -> None:
        self.config_store = config_store or ConfigStore.single_dir(configs_dir)
        self._on_reload_rel = on_reload_rel
        self._current_rel_name: str | None = None
        self._view_layer: str = "local"  # "local" | "repo"
        self._confirm_dialog = MessageDialog("##kd_toml_confirm_repo_save")
        super().__init__(
            self.config_store.user_dir,
            on_saved=on_saved,
            toast=toast,
            section_order=_SECTION_ORDER,
            file_order=_FILE_ORDER,
            exclude_names={"launcher_mru.toml"},
            recursive=True,
            id="##kd_all_toml_editor",
        )

    def _is_repo_path(self, p: Path) -> bool:
        try:
            p.resolve().relative_to(self.config_store.repo_dir)
            return True
        except ValueError:
            return False

    def select_file(self, path: Path | str) -> None:
        """Select a config file by path and sync layer view state."""
        resolved = Path(path).resolve()
        try:
            rel = self.config_store.rel_path(resolved)
        except ValueError:
            super().select_file(resolved)
            return

        self._current_rel_name = rel
        if self.config_store.is_direct_repo_mode or self._is_repo_path(resolved):
            self._view_layer = "repo"
        else:
            self._view_layer = "local"

        self._current_path = resolved
        if resolved.exists():
            try:
                content = resolved.read_text(encoding="utf-8")
            except OSError as exc:
                content = f"# Failed to read file: {exc}\n"
        elif self._view_layer == "local":
            content = _local_placeholder(rel)
        else:
            content = f"# 仓库中不存在 {rel}\n"

        self.editor.set_text(content, mark_clean=True)
        self._last_checked_text = ""
        self.check_syntax(content)

    def _switch_layer(self, layer: str) -> None:
        if not self._current_rel_name or self.config_store.is_direct_repo_mode:
            return
        rel = self._current_rel_name
        log_event("TOML", "SWITCH_LAYER", rel=rel, layer=layer)
        if layer == "repo":
            if not self.config_store.has_repo_default(rel):
                return
            self.select_file(self.config_store.repo_path(rel))
        else:
            self.select_file(self.config_store.user_path(rel))

    def refresh_file_list(self) -> None:
        """Scan both repo defaults and local overrides (local overrides win on collision)."""
        merged = self.config_store.list_toml_files(
            recursive=self.recursive,
            exclude_names=self.exclude_names,
        )
        entries = [_describe_keydeck_toml(self.config_store, rel, p) for rel, p in merged]
        sec_ord = self.section_order
        file_ord = self.file_order
        entries.sort(
            key=lambda e: (
                sec_ord.index(e.section) if e.section in sec_ord else 999,
                file_ord.index(e.rel_name) if e.rel_name in file_ord else 999,
                e.section.lower(),
                e.rel_name.lower(),
            )
        )
        self._files = entries

        # Keep current file selected even if editing an unsaved local placeholder
        if self._current_rel_name is not None:
            if any(e.rel_name == self._current_rel_name for e in self._files):
                return

        if self._files:
            self.select_file(self._files[0].path)
        else:
            self._current_rel_name = None
            self._current_path = None
            self.editor.set_text("", mark_clean=True)
            self._syntax_error = ""
            self._last_checked_text = ""

    def save_current(self, text: str | None = None) -> bool:
        """Save strictly to the currently viewed file; confirm before modifying repo configs/."""
        if self._current_path is None:
            return False
        body = self.editor.text if text is None else text
        if not self.check_syntax(body):
            self._notify(f"TOML 语法错误: {self._syntax_error}", "err")
            return False

        rel = self._current_rel_name or self._current_path.name
        writing_repo = self._is_repo_path(self._current_path)
        if writing_repo:
            saved_body = body

            def _do_save_repo() -> None:
                super(TomlEditorPanel, self).save_current(saved_body)

            self._confirm_dialog.confirm(
                "确认修改仓库默认配置",
                f"当前正在编辑仓库默认文件：\nconfigs/{rel}\n\n修改此文件会影响 Git 仓库，真的要保存吗？",
                danger=True,
                confirm_label="确认保存到 configs/",
                cancel_label="取消",
                on_confirm=_do_save_repo,
            )
            return True

        return super().save_current(body)

    def _render_legend(self, th: ThemePalette) -> None:
        dl = imgui.get_window_draw_list()
        lh = imgui.get_text_line_height()
        p = imgui.get_cursor_screen_pos()
        cy = p.y + lh * 0.5
        x = p.x + 6.0

        for kind, label in (("default", "默认"), ("override", "+本地"), ("local_only", "仅本地")):
            _draw_status_dot(dl, x, cy, kind, th)
            x += 8.0
            dl.add_text(ImVec2(x, p.y), u32(th.text_muted), label)
            x += imgui.calc_text_size(label).x + 14.0

        imgui.dummy(ImVec2(max(1.0, x - p.x), lh + 2.0))

    def render(self, theme: ThemePalette | None = None, *, lang: str | None = None) -> None:
        th = current_theme(theme)
        store = self.config_store
        cur_rel = self._current_rel_name
        kind = store.source_kind(cur_rel) if cur_rel else "missing"

        # Handle Alt+1 / Alt+2 layer switch even when CodeEditor is focused
        io = imgui.get_io()
        no_popup = not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        if no_popup and io.key_alt and not io.key_ctrl and not io.key_shift:
            if imgui.is_key_pressed(imgui.Key._1, False):
                self._switch_layer("local")
            elif imgui.is_key_pressed(imgui.Key._2, False):
                self._switch_layer("repo")

        # Top layer switcher & actions bar
        imgui.align_text_to_frame_padding()
        if store.is_direct_repo_mode:
            imgui.text_colored(th.amber, f"配置模式: 仓库直编 ({store.display_user_dir()})")
        elif cur_rel:
            in_local = self._view_layer == "local"
            has_repo = store.has_repo_default(cur_rel)

            if in_local:
                with accent_button(th):
                    imgui.small_button("本地增量 Alt+1##kd_layer_local")
            else:
                if imgui.small_button("本地增量 Alt+1##kd_layer_local"):
                    self._switch_layer("local")
            if imgui.is_item_hovered():
                imgui.set_tooltip(f"快捷键 Alt+1：切换到 configs.local/{cur_rel}")

            imgui.same_line()
            imgui.begin_disabled(not has_repo)
            if not in_local:
                with accent_button(th):
                    imgui.small_button("仓库默认 Alt+2##kd_layer_repo")
            else:
                if imgui.small_button("仓库默认 Alt+2##kd_layer_repo"):
                    self._switch_layer("repo")
            imgui.end_disabled()
            if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                imgui.set_tooltip(f"快捷键 Alt+2：切换到 configs/{cur_rel}")

            imgui.same_line(0.0, 12.0)
            if in_local:
                exists_local = store.user_path(cur_rel).exists()
                status_txt = (
                    "正在编辑本地增量"
                    if exists_local
                    else "本地尚未创建 · 保存后自动生成"
                )
                imgui.text_colored(th.teal if exists_local else th.text_muted, status_txt)
            else:
                imgui.text_colored(th.amber, "正在编辑仓库默认 · 保存前会确认")

            can_reset = kind == "override"
            imgui.same_line(0.0, 12.0)
            imgui.begin_disabled(not can_reset)
            if imgui.small_button("清除本地增量##kd_toml_reset"):
                ok, msg = store.reset_to_default(cur_rel)
                if ok:
                    self.refresh_file_list()
                    self.select_file(store.repo_path(cur_rel))
                    if self._on_reload_rel is not None:
                        extra = self._on_reload_rel(cur_rel)
                        if extra:
                            msg = f"{msg} · {extra}"
                    self._notify(msg, "ok")
                else:
                    self._notify(msg, "warn")
            imgui.end_disabled()
            if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                imgui.set_tooltip("删除 configs.local/ 下的增量文件，完全回退使用仓库默认配置")

        imgui.same_line()
        if imgui.small_button("打开本地目录##kd_toml_open_dir"):
            store.ensure_user_dir()
            open_in_explorer(str(store.user_dir))

        imgui.separator()

        # Split pane: Left file list with vector status dots + role tags; Right editor
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(225.0, min(290.0, avail.x * 0.25))
        right_w = max(280.0, avail.x - left_w - gap)
        h = max(200.0, avail.y)

        imgui.begin_child(f"{self.id}_list", ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            imgui.align_text_to_frame_padding()
            imgui.text_unformatted("配置文件")
            imgui.same_line(max(110.0, left_w - 64.0))
            if imgui.small_button(f"刷新##{self.id}_ref"):
                self.refresh_file_list()
            if not store.is_direct_repo_mode:
                self._render_legend(th)
            imgui.separator()

            if not self._files:
                imgui.text_colored(th.text_muted, "未找到 .toml 文件")
            else:
                dl = imgui.get_window_draw_list()
                cur_sec = ""
                row_h = max(26.0, imgui.get_text_line_height() + 10.0)
                for entry in self._files:
                    if entry.section != cur_sec:
                        if cur_sec:
                            imgui.spacing()
                        cur_sec = entry.section
                        imgui.text_colored(th.text_muted, cur_sec)

                    selected = self._current_rel_name == entry.rel_name
                    dirty = selected and getattr(self.editor, "is_dirty", False)
                    e_kind = store.source_kind(entry.rel_name)

                    p0 = imgui.get_cursor_screen_pos()
                    row_w = imgui.get_content_region_avail().x
                    p1 = ImVec2(p0.x + row_w, p0.y + row_h)

                    if selected:
                        dl.add_rect_filled(p0, p1, u32(with_alpha(th.accent, 0.20 if th.is_dark else 0.13)), 5.0)
                        dl.add_rect_filled(
                            ImVec2(p0.x, p0.y + 4.0), ImVec2(p0.x + 3.0, p1.y - 4.0), u32(th.accent), 1.5
                        )

                    if imgui.invisible_button(f"##tf_{self.id}_{entry.rel_name}", ImVec2(row_w, row_h)):
                        if not selected:
                            self.select_file(entry.path)

                    if imgui.is_item_hovered():
                        if not selected:
                            dl.add_rect_filled(p0, p1, u32(with_alpha(th.text, 0.06)), 5.0)
                        tip = f"{entry.rel_name}\n{entry.desc}" if entry.desc else entry.rel_name
                        imgui.set_tooltip(tip)

                    cy = p0.y + row_h * 0.5
                    ty = p0.y + (row_h - imgui.get_text_line_height()) * 0.5

                    # Left vector status dot (config layer source)
                    _draw_status_dot(dl, p0.x + 13.0, cy, e_kind, th)

                    # Right role tag (file purpose)
                    if entry.short_tag:
                        tag_sz = imgui.calc_text_size(entry.short_tag)
                        tag_x = p1.x - tag_sz.x - 8.0
                        dl.add_text(
                            ImVec2(tag_x, ty),
                            u32(th.accent if selected else th.text_muted),
                            entry.short_tag,
                        )
                        max_name_w = max(60.0, tag_x - (p0.x + 24.0) - 10.0)
                    else:
                        max_name_w = max(60.0, row_w - 30.0)

                    fname = entry.path.name + (" *" if dirty else "")
                    dl.add_text(ImVec2(p0.x + 24.0, ty), u32(th.text), trim_label(fname, max_name_w))
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right: Toolbar + CodeEditor
        imgui.begin_child(
            f"{self.id}_pane",
            ImVec2(right_w, h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            cur_text = self.editor.text
            valid = self.check_syntax(cur_text)

            with accent_button(th):
                if imgui.button(f"校验并保存 (Ctrl+S)##{self.id}_save"):
                    self.save_current(cur_text)
            imgui.same_line()
            if imgui.button(f"从磁盘重载##{self.id}_reload") and self._current_path is not None:
                self.select_file(self._current_path)
                self._notify(f"已从磁盘重新加载 {self._current_path.name}", "info")
            imgui.same_line()
            if imgui.button(f"外部打开##{self.id}_ext") and self._current_path is not None:
                if self._current_path.exists():
                    try:
                        os.startfile(str(self._current_path))  # type: ignore[attr-defined]
                    except Exception:
                        open_in_explorer(str(self._current_path.parent))
                else:
                    store.ensure_user_dir()
                    open_in_explorer(str(self._current_path.parent))
            imgui.same_line(0.0, 14.0)
            if valid:
                imgui.text_colored(th.green, "✓ TOML 语法有效")
            else:
                imgui.text_colored(th.red, f"✗ {self._syntax_error[:64]}")

            if self._current_path is not None:
                imgui.text_colored(th.text_muted, str(self._current_path))
            imgui.separator()

            # Pass height=0.0 so CodeEditor measures remaining height AFTER its own toolbar row
            self.editor.render(width=-1.0, height=0.0)
        finally:
            imgui.end_child()

        self._confirm_dialog.render()

        if (
            io.key_ctrl
            and not io.key_alt
            and imgui.is_key_pressed(imgui.Key.s, False)
            and no_popup
        ):
            self.save_current()
