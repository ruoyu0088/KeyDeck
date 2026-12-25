"""Tab 1: Visual G20S PRO remote configurator (zero-TOML-editing daily workflow)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from imgui_bundle import imgui
from imgui_kit import (
    Card,
    ModalDialog,
    ThemePalette,
    accent_button,
    current_dialogs,
    danger_button,
    int_stepper,
    teal_button,
    tooltip,
)

from ..core.engine import KeyboardEngine
from ..core.keymap import (
    G20S_BY_ID,
    G20S_BY_KEY,
    ActionSpec,
    ConfigError,
    describe_action_spec,
    parse_action,
)
from ..core.toml_config import RemapperProfile, WindowRule
from .remote_canvas import G20SRemoteCanvas


class RemoteConfigTab:
    """Three-column interactive G20S PRO remote configurator."""

    def __init__(
        self,
        *,
        get_profile: Callable[[], RemapperProfile],
        get_profile_files: Callable[[], list[Path]],
        on_switch_profile: Callable[[Path], None],
        on_new_profile: Callable[[str], None],
        on_duplicate_profile: Callable[[], None],
        on_delete_profile: Callable[[], None],
        on_import_json: Callable[[], None],
        on_profile_mutated: Callable[[str], None],
        engine: KeyboardEngine,
        toast: Callable[[str, str], None],
    ) -> None:
        self.get_profile = get_profile
        self.get_profile_files = get_profile_files
        self.on_switch_profile = on_switch_profile
        self.on_new_profile = on_new_profile
        self.on_duplicate_profile = on_duplicate_profile
        self.on_delete_profile = on_delete_profile
        self.on_import_json = on_import_json
        self.on_profile_mutated = on_profile_mutated
        self.engine = engine
        self.toast = toast

        self.canvas = G20SRemoteCanvas()
        self.selected_rule_idx: int | None = None  # None = Global Default
        self.selected_btn_id: str = "ok"

        # Inline editor state for currently selected button
        self._editor_key: tuple[int | None, str] = (None, "")
        self._action_mode: str = "self"  # "inherit"|"self"|"none"|"key"|"macro"|"python"
        self._key_text: str = ""
        self._macro_steps: list[str] = []
        self._macro_record_idx: int | None = None  # None = recording single key; int = recording macro step
        self._launch_text: str = ""
        self._python_text: str = ""

        # Modals
        self._rule_modal_idx: int | None = None  # None = creating new rule
        self._rule_name: str = ""
        self._rule_procs: str = ""
        self._rule_titles: str = ""
        self.rule_modal = ModalDialog(
            "##window_rule_modal",
            "编辑软件专属场景",
            content=self._render_rule_modal_body,
            size=(520.0, 0.0),
            confirm_label="保存场景",
            cancel_label="取消",
            on_confirm=self._confirm_rule_modal,
        )

        self._new_profile_name: str = ""
        self.new_profile_modal = ModalDialog(
            "##new_profile_modal",
            "新建遥控器方案",
            content=self._render_new_profile_modal_body,
            size=(380.0, 0.0),
            confirm_label="创建",
            cancel_label="取消",
            on_confirm=self._confirm_new_profile,
        )

    # ---------------- External notifications ----------------
    def on_remote_button_flashed(self, kind: str, key_token: str) -> None:
        btn = G20S_BY_KEY.get(key_token)
        if btn is not None and self.engine.capture_mode == "none":
            # Do not hijack if user is actively typing
            if not imgui.get_io().want_text_input:
                self.select_button(btn.id)

    def on_capture_result(self, payload: tuple) -> None:
        tag = payload[0]
        if tag == "cancelled":
            self._macro_record_idx = None
            self.toast("已取消录制", "info")
            return
        if tag == "device":
            vid_pid = payload[1]
            profile = self.get_profile()
            if vid_pid and vid_pid not in profile.remote_match:
                profile.remote_match.append(vid_pid)
                self.on_profile_mutated(f"已绑定遥控器设备: {vid_pid}")
            else:
                self.toast(f"遥控器设备已在匹配列表中: {vid_pid}", "info")
            return
        if tag == "combo":
            combo_str = payload[1]
            if self._macro_record_idx is not None:
                idx = self._macro_record_idx
                self._macro_record_idx = None
                if 0 <= idx < len(self._macro_steps):
                    self._macro_steps[idx] = combo_str
                else:
                    self._macro_steps.append(combo_str)
                self._action_mode = "macro"
                self._commit_button_action()
            else:
                self._action_mode = "key"
                self._key_text = combo_str
                self._commit_button_action()
            return
        if tag == "remote_key":
            _, _, ktoken = payload
            btn = G20S_BY_KEY.get(ktoken)
            if btn is not None:
                self.select_button(btn.id)
                self.toast(f"已选中遥控器按键: {btn.display_name}", "ok")
            else:
                self.toast(f"捕获到按键 {ktoken}（不在 G20S 标准键位上）", "info")

    def select_button(self, btn_id: str) -> None:
        if btn_id in G20S_BY_ID:
            self.selected_btn_id = btn_id
            self._sync_editor_from_profile(force=True)

    def sync_after_profile_change(self) -> None:
        profile = self.get_profile()
        if self.selected_rule_idx is not None and self.selected_rule_idx >= len(profile.window_rules):
            self.selected_rule_idx = None
        self._sync_editor_from_profile(force=True)

    def _sync_editor_from_profile(self, force: bool = False) -> None:
        key = (self.selected_rule_idx, self.selected_btn_id)
        if not force and key == self._editor_key:
            return
        self._editor_key = key
        profile = self.get_profile()
        btn = G20S_BY_ID.get(self.selected_btn_id)
        if btn is None or btn.kind == "hardware":
            return

        spec = profile.get_action(btn.kind, btn.key_token, self.selected_rule_idx)
        if spec is None:
            if self.selected_rule_idx is not None:
                self._action_mode = "inherit"
                self._key_text = ""
                self._macro_steps = []
                self._python_text = ""
                return
            # Global view: show effective fallback
            self._action_mode = "self" if btn.kind == "vk" else "none"
            self._key_text = ""
            self._macro_steps = []
            self._python_text = ""
            return

        kind, _ = describe_action_spec(spec)
        self._action_mode = kind
        if kind == "key" and isinstance(spec, str):
            self._key_text = spec
            self._macro_steps = []
            self._launch_text = ""
            self._python_text = ""
        elif kind == "macro" and isinstance(spec, list):
            self._macro_steps = list(spec)
            self._key_text = ""
            self._launch_text = ""
            self._python_text = ""
        elif kind == "launch" and isinstance(spec, str):
            self._launch_text = spec[len("app:launch:") :].strip() if spec.lower().startswith("app:launch:") else spec
            self._key_text = ""
            self._macro_steps = []
            self._python_text = ""
        elif kind == "python" and isinstance(spec, str):
            self._python_text = spec
            self._key_text = ""
            self._macro_steps = []
            self._launch_text = ""
        else:
            self._key_text = ""
            self._macro_steps = []
            self._launch_text = ""
            self._python_text = ""

    def _commit_button_action(self) -> None:
        profile = self.get_profile()
        btn = G20S_BY_ID.get(self.selected_btn_id)
        if btn is None or btn.kind == "hardware":
            return

        spec: ActionSpec | None
        if self._action_mode == "inherit":
            spec = None
        elif self._action_mode == "self":
            spec = "self"
        elif self._action_mode == "none":
            spec = "none"
        elif self._action_mode == "key":
            txt = self._key_text.strip()
            if not txt:
                self.toast("请先输入或录制快捷键", "warn")
                return
            try:
                parse_action(txt, allow_python=False)
            except ConfigError as exc:
                self.toast(str(exc), "err")
                return
            spec = txt
        elif self._action_mode == "macro":
            steps = [s.strip() for s in self._macro_steps if s.strip()]
            if not steps:
                self.toast("请至少添加一个宏步骤", "warn")
                return
            try:
                parse_action(steps, allow_python=False)
            except ConfigError as exc:
                self.toast(str(exc), "err")
                return
            spec = steps if len(steps) > 1 else steps[0]
        elif self._action_mode == "show_window":
            spec = "app:show_window"
        elif self._action_mode == "launch":
            cmd = self._launch_text.strip()
            if not cmd:
                self.toast("请先填写要启动的程序路径与参数", "warn")
                return
            spec = f"app:launch:{cmd}"
        elif self._action_mode == "python":
            txt = self._python_text.strip()
            if not txt.lower().startswith("py:"):
                txt = f"py:{txt}"
            try:
                bdir = profile.path.parent if profile.path else None
                parse_action(txt, base_dir=bdir)
            except ConfigError as exc:
                self.toast(str(exc), "err")
                return
            self._python_text = txt
            spec = txt
        else:
            return

        profile.set_action(btn.kind, btn.key_token, spec, self.selected_rule_idx)
        self.on_profile_mutated(f"已更新 {btn.display_name}")

    # ---------------- Render ----------------
    def render(self, theme: ThemePalette, fonts) -> None:
        self._sync_editor_from_profile()
        self._render_top_strip(theme)
        self._render_main_three_columns(theme, fonts)

    def render_modals(self) -> None:
        self.rule_modal.render()
        self.new_profile_modal.render()

    def _render_top_strip(self, theme: ThemePalette) -> None:
        profile = self.get_profile()
        files = self.get_profile_files()
        style = imgui.get_style()
        bar_h = imgui.get_frame_height() * 2.0 + style.item_spacing.y + style.window_padding.y * 2.0 + 4.0

        imgui.begin_child(
            "##RemoteTopStrip",
            imgui.ImVec2(0.0, bar_h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            # Row 1: Profile selector & actions
            imgui.align_text_to_frame_padding()
            imgui.text("当前方案:")
            imgui.same_line()

            labels = [f.stem for f in files]
            cur_idx = 0
            if profile.path is not None:
                for i, f in enumerate(files):
                    if f.resolve() == profile.path.resolve():
                        cur_idx = i
                        break
            imgui.set_next_item_width(165.0)
            if labels:
                changed, new_idx = imgui.combo("##profile_sel", cur_idx, labels)
                if changed and 0 <= new_idx < len(files):
                    self.on_switch_profile(files[new_idx])
                    self.sync_after_profile_change()

            imgui.same_line()
            if imgui.button("新建"):
                self._new_profile_name = ""
                self.new_profile_modal.open()
            imgui.same_line()
            if imgui.button("复制"):
                self.on_duplicate_profile()
            imgui.same_line()
            if imgui.button("导入旧 JSON"):
                self.on_import_json()
            if len(files) > 1:
                imgui.same_line()
                with danger_button(theme):
                    if imgui.button("删除"):
                        self.on_delete_profile()

            imgui.same_line(0.0, 18.0)
            imgui.text_colored(theme.text_muted, "|")
            imgui.same_line(0.0, 14.0)

            capturing_dev = self.engine.capture_mode == "device"
            with accent_button(theme):
                lbl = "请按遥控器任意键... (点此取消)" if capturing_dev else "按遥控器一键识别设备"
                if imgui.button(lbl):
                    if capturing_dev:
                        self.engine.cancel_capture()
                    else:
                        self.engine.start_capture("device")
                        self.toast("请按一下实体遥控器的任意按键", "info")
            tooltip("绑定当前遥控器的硬件标识 (VID/PID)，无需手动输入")

            imgui.same_line()
            match_preview = ", ".join(profile.remote_match) if profile.remote_match else "未绑定"
            imgui.text_colored(theme.text_muted, f"已绑定: {match_preview}")

            # Row 2: Global remapper behavior toggles
            imgui.align_text_to_frame_padding()
            imgui.text("普通键默认:")
            imgui.same_line()
            def_opts = ["保持原样 (透传)", "屏蔽 (不响应)"]
            def_idx = 1 if profile.default_action.lower() in ("none", "block") else 0
            imgui.set_next_item_width(132.0)
            ch_d, new_d = imgui.combo("##def_act", def_idx, def_opts)
            if ch_d:
                profile.default_action = "none" if new_d == 1 else "self"
                self.on_profile_mutated("已更新普通键默认行为")

            imgui.same_line(0.0, 12.0)
            imgui.text("媒体键默认:")
            imgui.same_line()
            med_idx = 0 if profile.media_action.lower() in ("none", "block") else 1
            med_opts = ["屏蔽 (不响应)", "保持原样 (透传)"]
            imgui.set_next_item_width(132.0)
            ch_m, new_m = imgui.combo("##med_act", med_idx, med_opts)
            if ch_m:
                profile.media_action = "none" if new_m == 0 else "self"
                self.on_profile_mutated("已更新媒体键默认行为")

            imgui.same_line(0.0, 14.0)
            imgui.text("超时回退(秒):")
            imgui.same_line()
            ch_t, new_t = int_stepper("##timeout_s", int(round(profile.mode_timeout_sec)), 0, 60, 1, 5, width=96.0)
            if ch_t:
                profile.mode_timeout_sec = float(new_t)
                self.on_profile_mutated(f"遥控器超时回退设为 {new_t} 秒")
            tooltip("超过设定秒数未按遥控器时自动切回主键盘模式（0 = 不超时）")

            imgui.same_line(0.0, 14.0)
            ch_r, new_r = imgui.checkbox("长按防连发", profile.ignore_repeat)
            if ch_r:
                profile.ignore_repeat = new_r
                self.on_profile_mutated("已更新长按防连发")

            imgui.same_line(0.0, 14.0)
            if imgui.button("重置为主键盘模式"):
                self.engine.remapper.reset()
                self.toast("已重置为主键盘 (Local) 模式", "info")
        finally:
            imgui.end_child()

    def _render_main_three_columns(self, theme: ThemePalette, fonts) -> None:
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(210.0, min(270.0, avail.x * 0.23))
        center_w = max(220.0, min(310.0, avail.x * 0.27))
        right_w = max(260.0, avail.x - left_w - center_w - gap * 2.0)
        h = max(260.0, avail.y)

        # Column 1: Scene list
        imgui.begin_child("##RemoteScenes", imgui.ImVec2(left_w, h), imgui.ChildFlags_.borders)
        try:
            self._render_scene_list(theme)
        finally:
            imgui.end_child()

        imgui.same_line()

        # Column 2: Interactive G20S PRO Remote
        imgui.begin_child(
            "##RemoteVisual",
            imgui.ImVec2(center_w, h),
            imgui.ChildFlags_.borders,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        try:
            self.canvas.render(
                theme=theme,
                fonts=fonts,
                profile=self.get_profile(),
                rule_index=self.selected_rule_idx,
                selected_id=self.selected_btn_id,
                is_remote_mode=self.engine.remapper.mode.is_remote(),
                flash_until=self.engine.remote_flash_until,
                on_select=self.select_button,
            )
        finally:
            imgui.end_child()

        imgui.same_line()

        # Column 3: Selected button action editor + summary list
        imgui.begin_child("##RemoteButtonEditor", imgui.ImVec2(right_w, h), imgui.ChildFlags_.borders)
        try:
            self._render_button_editor(theme)
        finally:
            imgui.end_child()

    def _render_scene_list(self, theme: ThemePalette) -> None:
        profile = self.get_profile()
        imgui.text("生效场景")
        imgui.same_line()
        btn_lbl = "+ 软件场景"
        bw = imgui.calc_text_size(btn_lbl).x + imgui.get_style().frame_padding.x * 2.0
        tx = imgui.get_window_width() - imgui.get_style().window_padding.x - bw
        if tx > imgui.get_cursor_pos_x() + 6.0:
            imgui.set_cursor_pos_x(tx)
        with teal_button(theme):
            if imgui.button(btn_lbl):
                self._open_rule_modal(None)

        imgui.separator()

        # Global default item
        is_global = self.selected_rule_idx is None
        if imgui.selectable("● 全局默认（所有软件）", is_global)[0]:
            self.selected_rule_idx = None
            self._sync_editor_from_profile(force=True)

        imgui.spacing()
        imgui.text_colored(theme.text_muted, f"软件专属场景 ({len(profile.window_rules)})")

        delete_idx: int | None = None
        for idx, rule in enumerate(profile.window_rules):
            imgui.push_id(f"rule_{idx}")
            ch_en, new_en = imgui.checkbox("##en", rule.enabled)
            if ch_en:
                rule.enabled = new_en
                self.on_profile_mutated(f"场景「{rule.name}」已{'启用' if new_en else '停用'}")
            imgui.same_line()

            is_sel = self.selected_rule_idx == idx
            cnt = len(rule.mappings) + len(rule.consumer_mappings)
            label = f"{rule.name} ({cnt})"
            if not rule.enabled:
                imgui.push_style_color(imgui.Col_.text, theme.text_muted)
            clicked = imgui.selectable(label, is_sel, imgui.SelectableFlags_.allow_double_click)[0]
            if not rule.enabled:
                imgui.pop_style_color()
            if clicked:
                self.selected_rule_idx = idx
                self._sync_editor_from_profile(force=True)
                if imgui.is_mouse_double_clicked(0):
                    self._open_rule_modal(idx)

            if imgui.begin_popup_context_item(f"##rctx_{idx}"):
                if imgui.menu_item("编辑匹配窗口", "", False)[0]:
                    self._open_rule_modal(idx)
                if imgui.menu_item("删除该场景", "", False)[0]:
                    delete_idx = idx
                imgui.end_popup()
            imgui.pop_id()

        if delete_idx is not None:
            removed = profile.window_rules.pop(delete_idx)
            if self.selected_rule_idx == delete_idx:
                self.selected_rule_idx = None
            elif self.selected_rule_idx is not None and self.selected_rule_idx > delete_idx:
                self.selected_rule_idx -= 1
            self.on_profile_mutated(f"已删除场景「{removed.name}」")
            self._sync_editor_from_profile(force=True)

        # Show active rule match conditions at bottom of left column
        if self.selected_rule_idx is not None and 0 <= self.selected_rule_idx < len(profile.window_rules):
            rule = profile.window_rules[self.selected_rule_idx]
            imgui.spacing()
            imgui.separator()
            imgui.text_colored(theme.text_muted, "当前场景触发条件:")
            procs = ", ".join(rule.processes) if rule.processes else "任意软件"
            titles = ", ".join(rule.title_contains) if rule.title_contains else "任意标题"
            imgui.text_wrapped(f"进程: {procs}")
            imgui.text_wrapped(f"标题包含: {titles}")
            if imgui.button("修改匹配条件", imgui.ImVec2(-1.0, 0.0)):
                self._open_rule_modal(self.selected_rule_idx)

    def _render_button_editor(self, theme: ThemePalette) -> None:
        profile = self.get_profile()
        btn = G20S_BY_ID.get(self.selected_btn_id)
        if btn is None:
            return

        scene_name = (
            "全局默认"
            if self.selected_rule_idx is None
            else profile.window_rules[self.selected_rule_idx].name
        )

        # Header
        imgui.text(f"按键配置：{btn.display_name}")
        imgui.same_line()
        imgui.text_colored(theme.accent if self.selected_rule_idx is not None else theme.text_muted, f"[{scene_name}]")
        if btn.note:
            imgui.text_colored(theme.text_muted, btn.note)
        imgui.separator()

        if btn.kind == "hardware":
            imgui.spacing()
            imgui.text_wrapped("此按键由 G20S 遥控器硬件内部处理，不会发送按键信号给 Windows，因此无需在软件中映射。")
            return

        # Action mode selector
        mode_options: list[tuple[str, str]] = []
        if self.selected_rule_idx is not None:
            mode_options.append(("inherit", "跟随全局默认（不在本场景覆盖）"))
        mode_options.extend([
            ("self", "保持原样（透传给系统）"),
            ("none", "屏蔽该按键（不响应）"),
            ("key", "发送快捷键（如 Ctrl+Enter / Win+H）"),
            ("macro", "连续发送多个快捷键（宏序列）"),
            ("launch", "启动外部程序（支持参数）"),
            ("show_window", "恢复 KeyDeck 窗口显示"),
            ("python", "高级：调用 Python 函数"),
        ])

        mode_keys = [m[0] for m in mode_options]
        mode_labels = [m[1] for m in mode_options]
        cur_m_idx = mode_keys.index(self._action_mode) if self._action_mode in mode_keys else 0

        imgui.align_text_to_frame_padding()
        imgui.text("动作类型:")
        imgui.same_line()
        imgui.set_next_item_width(-1.0)
        ch_mode, new_m_idx = imgui.combo("##act_mode", cur_m_idx, mode_labels)
        if ch_mode:
            self._action_mode = mode_keys[new_m_idx]
            if self._action_mode in ("inherit", "self", "none", "show_window"):
                self._commit_button_action()
            elif self._action_mode == "macro" and not self._macro_steps:
                self._macro_steps = [self._key_text] if self._key_text else []

        imgui.spacing()

        # Mode-specific controls
        if self._action_mode == "key":
            imgui.align_text_to_frame_padding()
            imgui.text("目标快捷键:")
            imgui.same_line()
            rec_w = 115.0
            save_w = 64.0
            in_w = max(100.0, imgui.get_content_region_avail().x - rec_w - save_w - imgui.get_style().item_spacing.x * 2.0)
            imgui.set_next_item_width(in_w)
            ch_txt, new_txt = imgui.input_text_with_hint("##key_combo", "例如 ctrl+enter, win+h, F14", self._key_text)
            if ch_txt:
                self._key_text = new_txt

            imgui.same_line()
            recording_single = self.engine.capture_mode == "combo" and self._macro_record_idx is None
            with accent_button(theme):
                lbl = "请按组合键..." if recording_single else "按一下录制"
                if imgui.button(lbl, imgui.ImVec2(rec_w, 0.0)):
                    if recording_single:
                        self.engine.cancel_capture()
                    else:
                        self._macro_record_idx = None
                        self.engine.start_capture("combo")
                        self.toast("请在主键盘上按下要映射的组合键（Esc 取消）", "info")

            imgui.same_line()
            if imgui.button("保存", imgui.ImVec2(save_w, 0.0)):
                self._commit_button_action()

            # Quick presets for convenience
            imgui.text_colored(theme.text_muted, "常用快捷:")
            presets = ["enter", "win+h", "ctrl+enter", "ctrl+alt+p", "alt+left", "ctrl+c", "ctrl+v", "shift+f10"]
            for p_idx, p_str in enumerate(presets):
                if p_idx > 0 and p_idx != 4:
                    imgui.same_line()
                if imgui.small_button(p_str):
                    self._key_text = p_str
                    self._commit_button_action()

        elif self._action_mode == "macro":
            imgui.text_colored(theme.text_muted, "按顺序依次发送以下快捷键：")
            del_step: int | None = None
            for s_idx, step_val in enumerate(self._macro_steps):
                imgui.push_id(f"mstep_{s_idx}")
                imgui.align_text_to_frame_padding()
                imgui.text(f"{s_idx + 1}.")
                imgui.same_line()
                imgui.set_next_item_width(145.0)
                ch_s, nv = imgui.input_text("##st", step_val)
                if ch_s:
                    self._macro_steps[s_idx] = nv
                imgui.same_line()
                rec_this = self.engine.capture_mode == "combo" and self._macro_record_idx == s_idx
                if imgui.button("录制中..." if rec_this else "录制"):
                    if rec_this:
                        self.engine.cancel_capture()
                        self._macro_record_idx = None
                    else:
                        self._macro_record_idx = s_idx
                        self.engine.start_capture("combo")
                        self.toast(f"请按下第 {s_idx + 1} 步组合键（Esc 取消）", "info")
                imgui.same_line()
                if imgui.button("删除"):
                    del_step = s_idx
                imgui.pop_id()

            if del_step is not None:
                self._macro_steps.pop(del_step)
                if self._macro_steps:
                    self._commit_button_action()

            if imgui.button("+ 添加步骤"):
                self._macro_steps.append("win+h")
            imgui.same_line()
            with accent_button(theme):
                if imgui.button("保存宏序列"):
                    self._commit_button_action()

        elif self._action_mode == "launch":
            imgui.text_colored(theme.text_muted, "程序路径与命令行参数（含空格的路径请加双引号）：")
            browse_w = 68.0
            save_w = 62.0
            in_w = max(120.0, imgui.get_content_region_avail().x - browse_w - save_w - imgui.get_style().item_spacing.x * 2.0)
            imgui.set_next_item_width(in_w)
            ch_l, new_l = imgui.input_text_with_hint("##launch_cmd", '例如 "C:\\Path\\app.exe" --arg', self._launch_text)
            if ch_l:
                self._launch_text = new_l
            imgui.same_line()
            if imgui.button("浏览...", imgui.ImVec2(browse_w, 0.0)):
                dlgs = current_dialogs()
                if dlgs is not None:
                    dlgs.open_file(
                        "选择要启动的程序",
                        filters=["可执行程序 (*.exe;*.bat;*.cmd;*.lnk)", "*.exe *.bat *.cmd *.lnk", "所有文件 (*.*)", "*"],
                        callback=self._on_remote_launch_picked,
                    )
            imgui.same_line()
            with accent_button(theme):
                if imgui.button("保存", imgui.ImVec2(save_w, 0.0)):
                    self._commit_button_action()

        elif self._action_mode == "python":
            imgui.text_colored(theme.text_muted, "高级用法：调用 configs/handlers.py 中的函数")
            imgui.set_next_item_width(max(140.0, imgui.get_content_region_avail().x - 76.0))
            ch_py, new_py = imgui.input_text_with_hint("##py_act", "py:handlers.voice_chat", self._python_text)
            if ch_py:
                self._python_text = new_py
            imgui.same_line()
            with accent_button(theme):
                if imgui.button("保存", imgui.ImVec2(66.0, 0.0)):
                    self._commit_button_action()

        # Scene configured keys overview table
        imgui.spacing()
        imgui.separator()
        imgui.text(f"本场景已配置的按键 ({scene_name})")
        imgui.spacing()

        if self.selected_rule_idx is None:
            vk_map = profile.mappings
            cons_map = profile.consumer_mappings
        else:
            rule = profile.window_rules[self.selected_rule_idx]
            vk_map = rule.mappings
            cons_map = rule.consumer_mappings

        entries: list[tuple[str, str, str, ActionSpec]] = []
        for k, v in cons_map.items():
            b = G20S_BY_KEY.get(k)
            entries.append(("consumer", k, b.display_name if b else f"HID:{k}", v))
        for k, v in vk_map.items():
            b = G20S_BY_KEY.get(k)
            entries.append(("vk", k, b.display_name if b else k, v))

        imgui.begin_child("##SceneMappingsList", imgui.ImVec2(0.0, 0.0), imgui.ChildFlags_.none)
        try:
            if not entries:
                imgui.text_colored(
                    theme.text_muted,
                    "当前场景还没有单独配置按键。点击左侧遥控器上的任意按钮即可开始设置。",
                )
            else:
                flags = imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg | imgui.TableFlags_.sizing_stretch_prop
                if imgui.begin_table("##scene_map_tbl", 3, flags):
                    imgui.table_setup_column("按键", imgui.TableColumnFlags_.width_stretch, 0.42)
                    imgui.table_setup_column("动作", imgui.TableColumnFlags_.width_stretch, 0.46)
                    imgui.table_setup_column("操作", imgui.TableColumnFlags_.width_fixed, 48.0)
                    imgui.table_headers_row()

                    remove_item: tuple[str, str] | None = None
                    for kind, ktoken, disp, spec in entries:
                        imgui.table_next_row()
                        imgui.push_id(f"row_{kind}_{ktoken}")
                        imgui.table_set_column_index(0)
                        bdef = G20S_BY_KEY.get(ktoken)
                        sel = bdef is not None and bdef.id == self.selected_btn_id
                        if imgui.selectable(disp, sel)[0] and bdef is not None:
                            self.select_button(bdef.id)

                        imgui.table_set_column_index(1)
                        akind, albl = describe_action_spec(spec)
                        col = theme.accent if akind in ("key", "macro", "python", "show_window", "launch") else (
                            theme.red if akind == "none" else theme.text_muted
                        )
                        imgui.text_colored(col, albl)

                        imgui.table_set_column_index(2)
                        if imgui.small_button("清除"):
                            remove_item = (kind, ktoken)
                        imgui.pop_id()

                    imgui.end_table()

                    if remove_item is not None:
                        rkind, rtok = remove_item
                        profile.set_action(rkind, rtok, None, self.selected_rule_idx)
                        self.on_profile_mutated(f"已清除 {rtok} 的配置")
                        self._sync_editor_from_profile(force=True)
        finally:
            imgui.end_child()

    def _on_remote_launch_picked(self, paths: str | list[str]) -> None:
        if not paths:
            return
        p = paths[0] if isinstance(paths, (list, tuple)) else str(paths)
        if not p:
            return
        self._launch_text = f'"{p}"' if " " in p else p

    # ---------------- Modals ----------------
    def _open_rule_modal(self, rule_idx: int | None) -> None:
        self._rule_modal_idx = rule_idx
        profile = self.get_profile()
        if rule_idx is not None and 0 <= rule_idx < len(profile.window_rules):
            r = profile.window_rules[rule_idx]
            self._rule_name = r.name
            self._rule_procs = ", ".join(r.processes)
            self._rule_titles = ", ".join(r.title_contains)
        else:
            self._rule_name = ""
            self._rule_procs = ""
            self._rule_titles = ""
        self.rule_modal.open()

    def _render_rule_modal_body(self) -> None:
        imgui.text("场景名称（例如：DeepSeek 网页 / 记事本）:")
        imgui.set_next_item_width(-1.0)
        ch_n, nv_n = imgui.input_text("##rname", self._rule_name)
        if ch_n:
            self._rule_name = nv_n

        imgui.spacing()
        imgui.text("匹配进程名（多个用逗号分隔，如 chrome.exe, msedge.exe）:")
        imgui.set_next_item_width(-1.0)
        ch_p, nv_p = imgui.input_text("##rproc", self._rule_procs)
        if ch_p:
            self._rule_procs = nv_p

        imgui.spacing()
        imgui.text("窗口标题包含关键词（留空表示匹配该软件所有窗口）:")
        imgui.set_next_item_width(-1.0)
        ch_t, nv_t = imgui.input_text("##rtitle", self._rule_titles)
        if ch_t:
            self._rule_titles = nv_t

        imgui.spacing()
        imgui.separator()
        imgui.text("从最近打开过的窗口一键填入（点击即可）:")
        imgui.begin_child("##recent_wins", imgui.ImVec2(0.0, 140.0), imgui.ChildFlags_.borders)
        try:
            wins = self.engine.recent_windows
            if not wins:
                imgui.text_disabled("暂无记录。先切到目标软件再切回本窗口，就会自动出现在这里。")
            else:
                for i, w in enumerate(wins):
                    label = f"{w.process}  —  {w.title[:48]}"
                    if imgui.selectable(f"{label}##rw_{i}", False)[0]:
                        if not self._rule_name:
                            self._rule_name = Path(w.process).stem
                        existing = [p.strip() for p in self._rule_procs.split(",") if p.strip()]
                        if w.process and w.process not in existing:
                            existing.append(w.process)
                            self._rule_procs = ", ".join(existing)
                        if w.title and not self._rule_titles:
                            self._rule_titles = w.title[:32]
        finally:
            imgui.end_child()

    def _confirm_rule_modal(self) -> None:
        name = self._rule_name.strip() or "未命名场景"
        procs = [p.strip() for p in self._rule_procs.split(",") if p.strip()]
        titles = [t.strip() for t in self._rule_titles.split(",") if t.strip()]
        if not procs and not titles:
            self.toast("请至少填写进程名或窗口标题关键词", "warn")
            return
        profile = self.get_profile()
        if self._rule_modal_idx is not None and 0 <= self._rule_modal_idx < len(profile.window_rules):
            r = profile.window_rules[self._rule_modal_idx]
            r.name = name
            r.processes = procs
            r.title_contains = titles
            self.on_profile_mutated(f"已更新场景「{name}」")
        else:
            profile.window_rules.append(
                WindowRule(name=name, enabled=True, processes=procs, title_contains=titles)
            )
            self.selected_rule_idx = len(profile.window_rules) - 1
            self.on_profile_mutated(f"已创建场景「{name}」")
            self._sync_editor_from_profile(force=True)

    def _render_new_profile_modal_body(self) -> None:
        imgui.text("输入新方案名称（将保存为 configs/<名称>.toml）:")
        imgui.set_next_item_width(-1.0)
        ch, nv = imgui.input_text_with_hint("##np_name", "例如 work / media / gaming", self._new_profile_name)
        if ch:
            self._new_profile_name = nv

    def _confirm_new_profile(self) -> None:
        name = self._new_profile_name.strip()
        if not name:
            self.toast("方案名称不能为空", "warn")
            return
        self.on_new_profile(name)
        self.sync_after_profile_change()
