"""KeyDeck preset wrapper around imgui-kit's multi-file TomlEditorPanel with ConfigStore overlay."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_bundle import imgui
from imgui_kit import ThemePalette, TomlEditorPanel as _KitTomlEditorPanel, TomlFileEntry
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


def _describe_keydeck_toml(store: ConfigStore, rel: str, p: Path) -> TomlFileEntry:
    if rel in _KNOWN_META:
        sec, tag, desc = _KNOWN_META[rel]
    elif rel.startswith("commander/"):
        sec, tag, desc = "窗口命令", "菜单", "Commander 扩展窗口菜单规则"
    else:
        sec, tag, desc = "遥控器方案", "方案", "遥控器按键映射方案"

    kind = store.source_kind(rel)
    if kind == "override":
        short_tag = "合并"
        full_desc = f"[已合并：configs + configs.local] {desc}"
    elif kind == "local_only":
        short_tag = "本地"
        full_desc = f"[仅本地] {desc}"
    else:
        short_tag = tag
        full_desc = f"[{store.source_label(rel)}] {desc}"

    return TomlFileEntry(path=p, rel_name=rel, section=sec, short_tag=short_tag, desc=full_desc)


class TomlEditorPanel(_KitTomlEditorPanel):
    """KeyDeck-configured split-pane TOML editor supporting repo + local overlay configs."""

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

        # Keep current file selected by relative path if its backing path switched (e.g. default <-> override)
        if self._current_path is not None:
            try:
                cur_rel = self.config_store.rel_path(self._current_path)
                for e in self._files:
                    if e.rel_name == cur_rel:
                        if e.path.resolve() != self._current_path.resolve():
                            self.select_file(e.path)
                        return
            except ValueError:
                pass

        if self._current_path is None or not self._current_path.exists():
            if self._files:
                self.select_file(self._files[0].path)
            else:
                self._current_path = None
                self.editor.set_text("", mark_clean=True)
                self._syntax_error = ""
                self._last_checked_text = ""

    def _current_rel(self) -> str | None:
        if self._current_path is None:
            return None
        try:
            return self.config_store.rel_path(self._current_path)
        except ValueError:
            return None

    def render(self, theme: ThemePalette | None = None, *, lang: str | None = None) -> None:
        # Compact overlay status & action bar above the split TOML editor
        cur_rel = self._current_rel()
        store = self.config_store
        kind = store.source_kind(cur_rel) if cur_rel else "missing"

        imgui.align_text_to_frame_padding()
        if store.is_direct_repo_mode:
            if theme is not None:
                imgui.text_colored(theme.amber, f"配置模式: 仓库直编 ({store.display_user_dir()})")
            else:
                imgui.text_unformatted(f"配置模式: 仓库直编 ({store.display_user_dir()})")
        else:
            if theme is not None:
                imgui.text_colored(theme.text_muted, f"本地覆盖目录: {store.display_user_dir()}")
            else:
                imgui.text_unformatted(f"本地覆盖目录: {store.display_user_dir()}")

        if cur_rel:
            imgui.same_line(0.0, 12.0)
            lbl = f"[{store.source_label(cur_rel)}]"
            if theme is not None:
                col = (
                    theme.accent
                    if kind in ("override", "local_only")
                    else (theme.amber if kind == "direct" else theme.green)
                )
                imgui.text_colored(col, lbl)
            else:
                imgui.text_unformatted(lbl)

        if not store.is_direct_repo_mode:
            # Allow quick toggle between viewing repo default vs editing local overlay
            if cur_rel and kind == "override" and self._current_path is not None:
                is_viewing_repo = self._current_path.resolve() == store.repo_path(cur_rel).resolve()
                imgui.same_line(0.0, 10.0)
                if is_viewing_repo:
                    if imgui.small_button("切到本地增量##kd_toml_sw_local"):
                        self.select_file(store.user_path(cur_rel))
                else:
                    if imgui.small_button("查看仓库默认##kd_toml_sw_repo"):
                        self.select_file(store.repo_path(cur_rel))

            can_reset = bool(cur_rel and kind == "override")
            imgui.same_line(0.0, 10.0)
            imgui.begin_disabled(not can_reset)
            if imgui.small_button("清除本地增量##kd_toml_reset") and cur_rel:
                ok, msg = store.reset_to_default(cur_rel)
                if ok:
                    self.refresh_file_list()
                    default_p = store.read_path(cur_rel)
                    if default_p.exists():
                        self.select_file(default_p)
                    if self._on_reload_rel is not None:
                        extra = self._on_reload_rel(cur_rel)
                        if extra:
                            msg = f"{msg} · {extra}"
                    self._notify(msg, "ok")
                else:
                    self._notify(msg, "warn")
            imgui.end_disabled()
            if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                imgui.set_tooltip("删除本地覆盖文件，回退使用仓库 configs/ 中的默认配置")

            can_sync = bool(cur_rel and kind in ("override", "local_only"))
            imgui.same_line()
            imgui.begin_disabled(not can_sync)
            if imgui.small_button("同步到仓库##kd_toml_sync") and cur_rel:
                ok, msg = store.sync_to_repo(cur_rel)
                self._notify(msg, "ok" if ok else "err")
            imgui.end_disabled()
            if imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                imgui.set_tooltip("将当前本地覆盖配置复制回仓库 configs/ 目录，便于 git commit 共享")

        imgui.same_line()
        if imgui.small_button("打开本地目录##kd_toml_open_dir"):
            store.ensure_user_dir()
            open_in_explorer(str(store.user_dir))

        imgui.separator()

        super().render(theme, lang=lang)
        io = imgui.get_io()
        if (
            io.key_ctrl
            and not io.key_alt
            and imgui.is_key_pressed(imgui.Key.s, False)
            and not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        ):
            self.save_current()
