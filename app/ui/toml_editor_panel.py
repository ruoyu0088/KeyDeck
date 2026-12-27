"""KeyDeck preset wrapper around imgui-kit v1.4.0's two-layer TomlEditorPanel."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_kit import TomlEditorPanel as _KitTomlEditorPanel, TomlFileEntry

from ..core.config_store import ConfigStore

_KNOWN_META: dict[str, tuple[str, str, str]] = {
    "launcher.toml": ("启动器", "主配置", "热键、扫描目录、字号与自动隐藏"),
    "favorites.toml": ("启动器", "启动项", "自定义分组、矢量图标与常用命令"),
    "win_settings.toml": ("启动器", "系统设置", "Windows ms-settings: 与系统工具清单"),
    "launcher_topmost.toml": ("启动器", "查询置顶", "Set as topmost for this query 置顶规则"),
    "external_commands.toml": ("启动器", "外部命令", "已注册 imgui-kit 应用命令的启用与焦点覆盖 (local)"),
    "clipboard.toml": ("剪贴板", "主配置", "停靠方向、宽高、样式与排除进程"),
    "clips.toml": ("剪贴板", "分组片段", "剪贴板常用分组与固定文本片段"),
    "screenshot.toml": ("截图", "主配置", "保存目录、命名模板、UIA 树与离线 OCR"),
    "commander/commands.toml": ("窗口命令", "主规则", "Flow Commander 窗口快捷键与宏"),
    "commander/dc_commands.toml": ("窗口命令", "DC 命令", "Double Commander 内部命令清单 (cm_Xxx)"),
    "enhancements.toml": ("键盘配置", "键盘增强", "F13 / j 键层、应用热键与文本展开"),
    "app.toml": ("键盘配置", "应用状态", "防抖阈值、映射开关与当前方案"),
}

_SECTION_ORDER = ["启动器", "剪贴板", "截图", "窗口命令", "键盘配置", "遥控器方案"]
_FILE_ORDER = list(_KNOWN_META.keys())


def _describe_keydeck_toml(root: Path, path: Path) -> TomlFileEntry:
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        rel = path.name
    if rel in _KNOWN_META:
        sec, role, desc = _KNOWN_META[rel]
    elif rel.startswith("commander/"):
        sec, role, desc = "窗口命令", "菜单", "Commander 扩展窗口菜单规则"
    else:
        sec, role, desc = "遥控器方案", "方案", "遥控器按键映射方案"
    return TomlFileEntry(path=path, rel_name=rel, section=sec, short_tag=role, desc=desc)


class TomlEditorPanel(_KitTomlEditorPanel):
    """KeyDeck TOML editor configured with two-layer ``ConfigStore`` and KeyDeck section/file metadata."""

    def __init__(
        self,
        *,
        configs_dir: Path,
        config_store: ConfigStore | None = None,
        on_saved: Callable[[Path], str | None],
        on_reload_rel: Callable[[str], str] | None = None,
        toast: Callable[[str, str], None],
    ) -> None:
        store = config_store if config_store is not None else ConfigStore.single_dir(configs_dir)
        super().__init__(
            configs_dir,
            config_store=store,
            on_saved=on_saved,
            on_reload_rel=on_reload_rel,
            toast=toast,
            file_groups=_describe_keydeck_toml,
            section_order=_SECTION_ORDER,
            file_order=_FILE_ORDER,
            exclude_names=("launcher_mru.toml",),
            recursive=True,
            id="##kd_toml",
        )
