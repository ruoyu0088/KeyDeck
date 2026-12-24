"""Tab 3: Main-keyboard enhancement layers & app-specific hotkeys (all toggleable & saved to TOML)."""

from __future__ import annotations

from typing import Callable

from imgui_bundle import imgui
from imgui_kit import Card, CollapsibleCard, ThemePalette, int_stepper, tooltip

from ..core.enhancements_config import EnhancementsConfig

APP_RULE_META: tuple[tuple[str, str, str], ...] = (
    ("jupyterlab", "JupyterLab (Chrome)", "F1 -> Ctrl+Shift+C，Ctrl+W -> Alt+W"),
    ("speedcrunch", "SpeedCrunch 计算器", "Esc -> Alt+F4 快速关闭"),
    ("win_settings", "Windows 系统设置 (設定)", "Esc -> Alt+F4 快速关闭"),
    ("double_commander", "Double Commander", "RCtrl+方向/PgDn 选择，Ctrl/F13+Space 重命名，F13+s 搜索"),
    ("vscode", "VS Code (Code.exe)", "F13 / NumpadEnter + Space -> F1 命令面板"),
    ("chatgpt", "ChatGPT 浏览器页", "播放/暂停 -> Ctrl+Shift+M，下一曲 -> Ctrl+Enter"),
    ("deepseek", "DeepSeek 浏览器页", "播放/暂停 -> Ctrl+/ + Win+H，下一曲 -> Ctrl+Enter，上一曲 -> Shift+Tab×2"),
)


class MainKbEnhancerTab:
    def __init__(
        self,
        *,
        get_config: Callable[[], EnhancementsConfig],
        on_changed: Callable[[str], None],
    ) -> None:
        self.get_config = get_config
        self.on_changed = on_changed
        self.cheat_sheet = CollapsibleCard("##enh_cheatsheet", "常用组合键速查表", expanded=False)

    def render(self, theme: ThemePalette) -> None:
        cfg = self.get_config()
        avail = imgui.get_content_region_avail()
        gap = imgui.get_style().item_spacing.x
        left_w = max(340.0, (avail.x - gap) * 0.50)
        right_w = max(320.0, avail.x - left_w - gap)
        h = max(240.0, avail.y)

        # Left column: Keyboard Layers
        imgui.begin_child("##EnhLeftCol", imgui.ImVec2(left_w, h), imgui.ChildFlags_.none)
        try:
            with Card("##card_layers", "主键盘按键层（仅主键盘生效，可逐项自由开关）"):
                # F13 layer
                ch, nv = imgui.checkbox("启用 F13 功能层", cfg.f13_layer_enabled)
                if ch:
                    cfg.f13_layer_enabled = nv
                    self.on_changed(f"F13 功能层已{'开启' if nv else '关闭'}")
                imgui.same_line(0.0, 14.0)
                imgui.text_colored(theme.text_muted, "短按判定(ms):")
                imgui.same_line()
                ch_t, nv_t = int_stepper("##f13_ms", cfg.f13_tap_ms, 80, 800, 10, 50, width=120.0)
                if ch_t:
                    cfg.f13_tap_ms = nv_t
                    self.on_changed(f"F13 短按阈值设为 {nv_t} ms")
                imgui.text_colored(
                    theme.text_muted,
                    "  ijkl=方向 · uodf=翻页/首尾 · a=Ctrl+Shift+F12 · 1..==F1..F12 · 短按切输入法指示",
                )
                imgui.spacing()

                # NumpadEnter layer
                ch, nv = imgui.checkbox("启用 NumpadEnter 导航层", cfg.numpad_enter_layer_enabled)
                if ch:
                    cfg.numpad_enter_layer_enabled = nv
                    self.on_changed(f"NumpadEnter 导航层已{'开启' if nv else '关闭'}")
                imgui.text_colored(theme.text_muted, "  按住小键盘回车 + ijkl/uodf/a；单独轻按正常发送回车")
                imgui.spacing()

                # j macro layer
                ch, nv = imgui.checkbox("启用 j 键双角色宏层", cfg.j_macro_enabled)
                if ch:
                    cfg.j_macro_enabled = nv
                    self.on_changed(f"j 键宏层已{'开启' if nv else '关闭'}")
                imgui.same_line(0.0, 14.0)
                imgui.text_colored(theme.text_muted, "短按判定(ms):")
                imgui.same_line()
                ch_jt, nv_jt = int_stepper("##j_ms", cfg.j_tap_ms, 100, 800, 10, 50, width=120.0)
                if ch_jt:
                    cfg.j_tap_ms = nv_jt
                    self.on_changed(f"j 键短按阈值设为 {nv_jt} ms")
                imgui.text_colored(
                    theme.text_muted,
                    "  j+f/d/k=右/下/退格 · v/b/g/w/Space==+-*_ · r/t/q=括号 · 1/2/3=切中英日 · ;=切输入法",
                )
                imgui.spacing()

                # Shift/Ctrl + Space/Esc
                ch, nv = imgui.checkbox("启用 空格 / Esc 快捷增强", cfg.space_esc_enabled)
                if ch:
                    cfg.space_esc_enabled = nv
                    self.on_changed(f"空格/Esc 快捷增强已{'开启' if nv else '关闭'}")
                imgui.text_colored(theme.text_muted, "  Shift+Esc -> ~ · Shift+Space -> End · Ctrl+Space -> End+Enter")
                imgui.spacing()

                # Japanese JIS layout (default OFF)
                ch, nv = imgui.checkbox("启用 日文 JIS 键盘符号修正（默认关闭）", cfg.japanese_layout_enabled)
                if ch:
                    cfg.japanese_layout_enabled = nv
                    self.on_changed(f"日文 JIS 键盘符号修正已{'开启' if nv else '关闭'}")
                tooltip("将日文物理键盘的符号键位映射到美式 ANSI 位置（Shift+2 -> @ 等）")

            imgui.spacing()
            with self.cheat_sheet as opened:
                if opened:
                    imgui.text_wrapped(
                        "• j + 1 / 2 / 3：一键切换系统语言为 中文(0804) / 英文(0409) / 日文(0411)\n"
                        "• j + ;：日文布局发送 Alt+半角全角，其他布局发送 RShift\n"
                        "• j + k / Shift+k：Backspace / Ctrl+Backspace\n"
                        "• j + r / t / q：输出 () / [] / {} 并左移光标居中\n"
                        "• j + Esc：输入反引号 ` · j + `：Ctrl+Alt+Shift+[\n"
                        "• j + F1 / F2：Ctrl+Alt+F1 / Ctrl+Alt+F2"
                    )
        finally:
            imgui.end_child()

        imgui.same_line()

        # Right column: App-specific hotkeys
        imgui.begin_child("##EnhRightCol", imgui.ImVec2(right_w, h), imgui.ChildFlags_.none)
        try:
            with Card("##card_app_hk", "软件专属快捷键（按当前前台软件自动触发）"):
                ch, nv = imgui.checkbox("启用软件专属快捷键总开关", cfg.app_hotkeys_enabled)
                if ch:
                    cfg.app_hotkeys_enabled = nv
                    self.on_changed(f"软件专属快捷键已{'开启' if nv else '关闭'}")

                ch_mb, nv_mb = imgui.checkbox("VS Code 鼠标中键 -> 双击选词并全局搜索", cfg.vscode_mbutton_enabled)
                if ch_mb:
                    cfg.vscode_mbutton_enabled = nv_mb
                    self.on_changed(f"VS Code 鼠标中键搜索已{'开启' if nv_mb else '关闭'}")

                imgui.separator()
                if not cfg.app_hotkeys_enabled:
                    imgui.begin_disabled()
                for key, title, desc in APP_RULE_META:
                    cur_on = bool(cfg.app_rules.get(key, True))
                    ch_r, nv_r = imgui.checkbox(f"{title}##app_{key}", cur_on)
                    if ch_r:
                        cfg.app_rules[key] = nv_r
                        self.on_changed(f"「{title}」快捷键已{'开启' if nv_r else '关闭'}")
                    imgui.text_colored(theme.text_muted, f"    {desc}")
                    imgui.spacing()
                if not cfg.app_hotkeys_enabled:
                    imgui.end_disabled()
        finally:
            imgui.end_child()
