"""KeyDeck preset wrapper around imgui-kit's multi-file TomlEditorPanel with WYSIWYG two-layer switching."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_bundle import imgui
from imgui_kit import (
    MessageDialog,
    ThemePalette,
    TomlEditorPanel as _KitTomlEditorPanel,
    TomlFileEntry,
    accent_button,
)
from imgui_kit.widgets.helpers import open_in_explorer

from ..core.config_store import ConfigStore

_KNOWN_META: dict[str, tuple[str, str, str]] = {
    "launcher.toml": ("启动器", "主配置", "热键、扫描目录、字号与自动隐藏"),
    "favorites.toml": ("启动器", "启动项", "自定义分组、矢量图标与常用命令"),
    "win_settings.toml": ("启动器", "系统设置", "Windows ms-settings: 与系统工具清单"),
    "launcher_topmost.toml": ("启动器", "查询置顶", "Set as topmost for this query 置顶规则"),
    "clipboard.toml": ("剪贴板", "主配置", "停靠方向、宽高、样式与排除进程"),
    "clips.toml": ("剪贴板", "分组片段", "剪贴板常用分组与固定文本片段"),
    "commander/commands.toml": ("窗口命令", "主规则", "Flow Commander 窗口快捷键与宏"),
    "enhancements.toml": ("键盘配置", "键盘增强", "F13 / j 键层、应用热键与文本展开"),
    "app.toml": ("键盘配置", "应用状态", "防抖阈值、映射开关与当前方案"),
}

_SECTION_ORDER = ["启动器", "剪贴板", "窗口命令", "键盘配置", "遥控器方案"]
_FILE_ORDER = list(_KNOWN_META.keys())


def _local_placeholder(rel: str) -> str:
    return (
        f"# 本地增量配置：configs.local/{rel}\n"
        f"# 仅填写需要覆盖或新增的配置项，保存后自动与 configs/{rel} 合并生效。\n\n"
    )


def _describe_keydeck_toml(store: ConfigStore, rel: str, p: Path) -> TomlFileEntry:
    if rel in _KNOWN_META:
        sec, _role, desc = _KNOWN_META[rel]
    elif rel.startswith("commander/"):
        sec, desc = "窗口命令", "Commander 扩展窗口菜单规则"
    else:
        sec, desc = "遥控器方案", "遥控器按键映射方案"

    kind = store.source_kind(rel)
    if kind == "override":
        short_tag = "+本地"
        full_desc = f"[默认 + 本地合并] {desc}"
    elif kind == "local_only":
        short_tag = "仅本地"
        full_desc = f"[仅本地 configs.local] {desc}"
    elif kind == "direct":
        short_tag = "仓库"
        full_desc = f"[仓库直编 configs] {desc}"
    else:
        short_tag = "默认"
        full_desc = f"[仅仓库默认 configs] {desc}"

    return TomlFileEntry(path=p, rel_name=rel, section=sec, short_tag=short_tag, desc=full_desc)


class TomlEditorPanel(_KitTomlEditorPanel):
    """WYSIWYG two-layer TOML editor: switch explicitly between configs/ and configs.local/."""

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
        if not self._current_rel_name:
            return
        rel = self._current_rel_name
        if layer == "repo":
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

    def render(self, theme: ThemePalette | None = None, *, lang: str | None = None) -> None:
        store = self.config_store
        cur_rel = self._current_rel_name
        kind = store.source_kind(cur_rel) if cur_rel else "missing"

        imgui.align_text_to_frame_padding()
        if store.is_direct_repo_mode:
            msg = f"配置模式: 仓库直编 ({store.display_user_dir()})"
            if theme is not None:
                imgui.text_colored(theme.amber, msg)
            else:
                imgui.text_unformatted(msg)
        elif cur_rel:
            # Explicit WYSIWYG two-layer switcher: Local (configs.local/) vs Repo (configs/)
            in_local = self._view_layer == "local"
            has_repo = store.has_repo_default(cur_rel)

            if in_local and theme is not None:
                with accent_button(theme):
                    imgui.small_button("本地增量 (configs.local)##kd_layer_local")
            else:
                if imgui.small_button("本地增量 (configs.local)##kd_layer_local"):
                    self._switch_layer("local")

            imgui.same_line()
            imgui.begin_disabled(not has_repo)
            if (not in_local) and theme is not None:
                with accent_button(theme):
                    imgui.small_button("仓库默认 (configs)##kd_layer_repo")
            else:
                if imgui.small_button("仓库默认 (configs)##kd_layer_repo"):
                    self._switch_layer("repo")
            imgui.end_disabled()

            imgui.same_line(0.0, 12.0)
            if in_local:
                exists_local = store.user_path(cur_rel).exists()
                status_txt = (
                    f"[正在编辑本地增量 · {store.source_label(cur_rel)}]"
                    if exists_local
                    else "[本地尚未创建 · 保存后自动生成增量文件]"
                )
                if theme is not None:
                    imgui.text_colored(theme.accent if exists_local else theme.text_muted, status_txt)
                else:
                    imgui.text_unformatted(status_txt)
            else:
                status_txt = "[正在查看/编辑仓库默认 · 保存前会二次确认]"
                if theme is not None:
                    imgui.text_colored(theme.amber, status_txt)
                else:
                    imgui.text_unformatted(status_txt)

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

        super().render(theme, lang=lang)
        self._confirm_dialog.render()

        io = imgui.get_io()
        if (
            io.key_ctrl
            and not io.key_alt
            and imgui.is_key_pressed(imgui.Key.s, False)
            and not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        ):
            self.save_current()
