# 键盘助手 · Keyboard Studio

基于 `imgui-kit`（Dear ImGui）与纯 Win32 (`ctypes`) 打造的桌面键盘工具，将 **G20S PRO 遥控器可视化映射** 与 **87 键机械键盘主键盘测试/双击防抖** 合二为一，所有配置自动以 TOML 格式保存。

## 核心功能

1. **交互式 G20S PRO 遥控器可视化配置**
   - 界面内置等比例矢量 G20S PRO 遥控器，点选任意按键即可配置，按下实体遥控器时实时亮灯反馈。
   - **零代码定义软件专属场景**：支持全局默认 + 多个软件专属场景（如 DeepSeek 网页、记事本等），可从“最近打开的窗口”一键填入进程与标题关键词。
   - **按键录制 & 宏序列**：支持透传、屏蔽、按一下录制快捷键、连续多步快捷键宏序列（如 `ctrl+/` → `win+h`），并保留高级 `py:handlers.*` 扩展。
   - **一键识别设备**：点一下按钮再按遥控器任意键，自动绑定硬件 `VID/PID`，无需手动查设备路径。
   - **全 TOML 配置**：方案存储在 `configs/*.toml`，全局状态存储在 `configs/app.toml`，支持导入旧 JSON 配置文件。

2. **主键盘 87 键测试与双击防抖**
   - 87 键 TKL 实时可视化矩阵（未测 / 已测通 / 有双击记录 / 按下状态）。
   - 双击检测与系统级拦截**仅作用于主键盘（Local 模式）**，不干扰遥控器输入。

3. **设备与实时监视**
   - 列出所有 Raw Input 键盘与 HID 设备，实时显示当前前台窗口、最近 Raw Input 按键与 Consumer HID 报告，支持随时弹窗查看/编辑当前方案的 TOML 源码。

4. **窗口与常驻体验**
   - **单例运行**：重复启动自动秒速唤醒已有窗口（包括已隐藏在托盘中的窗口）。
   - **按 `Esc` 直接隐藏到系统托盘**（有弹窗、正在输入文本或录制按键时不误隐藏）；**点击窗口关闭按钮直接退出程序**。
   - 支持 `--tray` 参数启动后直接进托盘，支持 `Ctrl+K` 命令面板与 12 套内置主题切换。

## 运行方式

```powershell
C:\pixi_env\.pixi\envs\default\python.exe main.py
```

可选参数：
- `--tray`：启动后直接隐藏到系统托盘
- `--theme dark|light|...`：强制指定主题
- `--no-listener`：禁用全局钩子（仅界面预览）

## 运行测试

```powershell
C:\pixi_env\.pixi\envs\default\python.exe -m unittest discover -s tests -v
```

## 目录说明

- `main.py`：统一入口（含快速单例唤醒）
- `app/core/`：统一单钩子引擎、Win32 Raw Input / Hook / SendInput、TOML 配置读写、主键盘防抖
- `app/ui/`：基于 `imgui-kit` 的桌面界面与 G20S PRO / 87 键矢量画布
- `configs/`：TOML 方案文件与全局设置
- `tests/`：核心逻辑单元测试
- `legacy/`：旧版脚本、JSON 配置与诊断工具归档（仅作参考）
