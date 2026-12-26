"""KeyDeck preset wrapper around imgui-kit's multi-file TomlEditorPanel."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_bundle import imgui
from imgui_kit import ThemePalette, TomlEditorPanel as _KitTomlEditorPanel, TomlFileEntry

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


def _describe_keydeck_toml(configs_dir: Path, p: Path) -> TomlFileEntry:
    rel = p.relative_to(configs_dir).as_posix()
    if rel in _KNOWN_META:
        sec, tag, desc = _KNOWN_META[rel]
    elif rel.startswith("commander/"):
        sec, tag, desc = "窗口命令", "菜单", "Commander 扩展窗口菜单规则"
    else:
        sec, tag, desc = "遥控器方案", "方案", "遥控器按键映射方案"
    return TomlFileEntry(path=p, rel_name=rel, section=sec, short_tag=tag, desc=desc)


class TomlEditorPanel(_KitTomlEditorPanel):
    """KeyDeck-configured split-pane TOML editor covering every .toml under configs/."""

    def __init__(
        self,
        *,
        configs_dir: Path,
        on_saved: Callable[[Path, str], tuple[bool, str]],
        toast: Callable[[str, str], None],
    ) -> None:
        super().__init__(
            configs_dir,
            on_saved=on_saved,
            toast=toast,
            file_groups=_describe_keydeck_toml,
            section_order=_SECTION_ORDER,
            file_order=_FILE_ORDER,
            exclude_names={"launcher_mru.toml"},
            recursive=True,
            id="##kd_all_toml_editor",
        )

    def render(self, theme: ThemePalette | None = None, *, lang: str | None = None) -> None:
        super().render(theme, lang=lang)
        io = imgui.get_io()
        if (
            io.key_ctrl
            and not io.key_alt
            and imgui.is_key_pressed(imgui.Key.s, False)
            and not imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)
        ):
            self.save_current()
