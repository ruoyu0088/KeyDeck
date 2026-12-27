"""Tab 4: Hotstrings text expansion manager (GUI table + TOML persistence)."""

from __future__ import annotations

from typing import Callable

from imgui_bundle import imgui
from imgui_kit import (
    Column,
    DataTable,
    ModalDialog,
    ThemePalette,
    accent_button,
    danger_button,
    teal_button,
)

from ..core.enhancements_config import EnhancementsConfig, HotstringEntry, default_hotstrings
from .source_picker import render_source_selector, source_col_label


class HotstringsTab:
    def __init__(
        self,
        *,
        get_config: Callable[[], EnhancementsConfig],
        on_changed: Callable[[str], None],
        toast: Callable[[str, str], None],
    ) -> None:
        self.get_config = get_config
        self.on_changed = on_changed
        self.toast = toast

        self._selected: HotstringEntry | None = None
        self._edit_idx: int | None = None
        self._edit_trigger: str = ""
        self._edit_replacement: str = ""
        self._edit_enabled: bool = True
        self._edit_source: str = "local"

        self.table = DataTable[HotstringEntry](
            "##hotstrings_tbl",
            columns=[
                Column("enabled", "状态", lambda e: "✓ 启用" if e.enabled else "停用", width=74.0),
                Column("source", "来源", source_col_label, width=56.0),
                Column("trigger", "触发词", lambda e: e.trigger, width=130.0),
                Column(
                    "replacement",
                    "展开内容",
                    lambda e: e.replacement.replace("\n", " ↵ "),
                    stretch=True,
                ),
            ],
            row_key=lambda e: f"{e.trigger}_{id(e)}",
            searchable=True,
            search_hint="搜索触发词或展开内容...",
            empty_text="暂无文本展开词条，点击「+ 新增词条」添加",
            on_select=self._on_select,
            on_double_click=self._on_double_click,
        )

        self.edit_modal = ModalDialog(
            "##hotstring_edit_modal",
            "编辑文本展开词条",
            content=self._render_edit_modal_body,
            size=(520.0, 0.0),
            confirm_label="保存",
            cancel_label="取消",
            on_confirm=self._confirm_edit,
        )

    def _on_select(self, rows: list[HotstringEntry]) -> None:
        self._selected = rows[0] if rows else None

    def _on_double_click(self, row: HotstringEntry) -> None:
        cfg = self.get_config()
        try:
            idx = cfg.hotstrings.index(row)
        except ValueError:
            return
        self._open_editor(idx)

    def _open_editor(self, idx: int | None) -> None:
        self._edit_idx = idx
        cfg = self.get_config()
        if idx is not None and 0 <= idx < len(cfg.hotstrings):
            item = cfg.hotstrings[idx]
            self._edit_trigger = item.trigger
            self._edit_replacement = item.replacement
            self._edit_enabled = item.enabled
            self._edit_source = item.source
        else:
            self._edit_trigger = ";"
            self._edit_replacement = ""
            self._edit_enabled = True
            self._edit_source = "local"
        self.edit_modal.open()

    def _render_edit_modal_body(self) -> None:
        imgui.text("触发词（例如 ;pl、;c、;main）:")
        imgui.set_next_item_width(-1.0)
        ch_t, nv_t = imgui.input_text("##hs_trig", self._edit_trigger)
        if ch_t:
            self._edit_trigger = nv_t

        imgui.spacing()
        ch_e, nv_e = imgui.checkbox("启用此词条", self._edit_enabled)
        if ch_e:
            self._edit_enabled = nv_e

        imgui.spacing()
        self._edit_source = render_source_selector("hotstring", self._edit_source)

        imgui.spacing()
        imgui.text("展开内容（支持多行，以及 {left} / {left 2} / {enter} 光标占位符）:")
        ch_r, nv_r = imgui.input_text_multiline(
            "##hs_rep",
            self._edit_replacement,
            imgui.ImVec2(-1.0, 120.0),
        )
        if ch_r:
            self._edit_replacement = nv_r

        imgui.text_disabled("快捷插入:")
        for tok in ("{left}", "{left 2}", "{enter}", "{date}", "{time:%H:%M}", "{clipboard}"):
            imgui.same_line()
            if imgui.small_button(tok):
                self._edit_replacement += tok

    def _confirm_edit(self) -> None:
        trig = self._edit_trigger.strip()
        if not trig:
            self.toast("触发词不能为空", "warn")
            return
        cfg = self.get_config()
        if self._edit_idx is not None and 0 <= self._edit_idx < len(cfg.hotstrings):
            item = cfg.hotstrings[self._edit_idx]
            item.trigger = trig
            item.replacement = self._edit_replacement
            item.enabled = self._edit_enabled
            item.source = self._edit_source
            where = "仓库" if self._edit_source == "repo" else "本地"
            self.on_changed(f"已更新词条 {trig}（{where}）")
        else:
            cfg.hotstrings.append(
                HotstringEntry(
                    trigger=trig,
                    replacement=self._edit_replacement,
                    enabled=self._edit_enabled,
                    source=self._edit_source,
                )
            )
            where = "仓库" if self._edit_source == "repo" else "本地"
            self.on_changed(f"已新增词条 {trig}（{where}）")

    def render(self, theme: ThemePalette) -> None:
        cfg = self.get_config()
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() + style.window_padding.y * 2.0 + 4.0

        imgui.begin_child(
            "##HotstringsToolbar",
            imgui.ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            ch, nv = imgui.checkbox("启用文本展开（主键盘输入 触发词 + 空格/Tab/分号 自动替换）", cfg.hotstrings_enabled)
            if ch:
                cfg.hotstrings_enabled = nv
                self.on_changed(f"文本展开已{'开启' if nv else '关闭'}")

            imgui.same_line(0.0, 16.0)
            with teal_button(theme):
                if imgui.button("+ 新增词条"):
                    self._open_editor(None)

            imgui.same_line()
            has_sel = self._selected is not None and self._selected in cfg.hotstrings
            if not has_sel:
                imgui.begin_disabled()
            with accent_button(theme):
                if imgui.button("编辑") and has_sel:
                    self._open_editor(cfg.hotstrings.index(self._selected))  # type: ignore[arg-type]
            imgui.same_line()
            if imgui.button("启用/停用") and has_sel and self._selected is not None:
                self._selected.enabled = not self._selected.enabled
                self.on_changed(f"词条 {self._selected.trigger} 已{'启用' if self._selected.enabled else '停用'}")
            imgui.same_line()
            with danger_button(theme):
                if imgui.button("删除") and has_sel and self._selected is not None:
                    trig = self._selected.trigger
                    cfg.hotstrings.remove(self._selected)
                    self._selected = None
                    self.on_changed(f"已删除词条 {trig}")
            if not has_sel:
                imgui.end_disabled()

            imgui.same_line(0.0, 16.0)
            if imgui.button("恢复默认词条"):
                cfg.hotstrings = default_hotstrings()
                self._selected = None
                self.on_changed("已恢复默认 14 条文本展开词条")
        finally:
            imgui.end_child()

        self.table.render(cfg.hotstrings, height=0.0)

    def render_modals(self) -> None:
        self.edit_modal.render()
