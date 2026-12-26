# KeyDeck

A Windows desktop keyboard & remote-control studio built with [`imgui-kit`](https://github.com/ruoyu0088/imgui-kit) (`imgui-bundle` / Dear ImGui) and pure Win32 (`ctypes`) — **zero kernel drivers**, **all configurations stored in TOML**, and **100% GUI-configurable**.

## Features

### 1. Visual G20S PRO Remote Configurator
- Interactive vector **G20S PRO** remote canvas: click any button to configure it, with live LED and button-press feedback when using the physical remote.
- **Device-aware sticky mode** (pure Win32 `Raw Input` + `WH_KEYBOARD_LL`, no kernel driver): remap remote keys (normal keys, media keys, and Consumer HID buttons like `OK` / `Voice`) without affecting normal typing on your main keyboard.
- **Per-window scenes**: define global defaults plus app/window-specific rules (e.g. DeepSeek / ChatGPT browser tabs, Notepad) using a one-click recent-windows picker — no coding required.
- **Press-to-record**: bind remote hardware `VID/PID` with one keypress, record target shortcuts, or build multi-step macro sequences (`Ctrl+/` → `Win+H`).
- Supports importing legacy `.json` configs into `.toml` profiles.

### 2. Main-Keyboard 87-Key Tester & Chatter Debouncer
- Interactive 87-key TKL visual matrix with per-key press counts, chatter counts, and hover details.
- Configurable chatter threshold (5–300 ms) and Windows hook-level repeat suppression — **strictly scoped to the main keyboard** so it never interferes with remote input.
- Logs keys outside the 87-key layout (`F13`–`F24`, numpad, media, OEM keys) with `VK`, `Scan`, and `flags`.

### 3. Fully Configurable Main-Keyboard Enhancements
- **Key layers** (each toggleable and editable in GUI + `configs/enhancements.toml`):
  - `F13` navigation & `F1`–`F12` layer (short tap toggles IME indicator)
  - `NumpadEnter` navigation layer
  - `j` dual-role tap-hold macro layer (navigation, brackets, symbols, IME & CN/EN/JP layout switching, fast-typing roll-over preservation)
  - Global shortcuts (`Shift+Esc`, `Shift+Space`, `Ctrl+Space`)
  - Optional Japanese JIS keyboard symbol remapping (off by default)
- **App-specific hotkeys**: customizable per-process / per-title rules (JupyterLab, SpeedCrunch, Windows Settings, Double Commander, VS Code on-demand middle-click global search, ChatGPT, DeepSeek).

### 4. Hotstrings (Text Expansion)
- Visual table for managing text-expansion triggers (e.g. `;pl` → `import polars as pl`, `;c` → `pl.col(""){left}{left}`), supporting multi-line snippets and `{left N}` / `{enter}` cursor positioning.

### 5. Floating IME Language Indicator
- Lightweight Win32 topmost click-through badge (`Z` CN / `E` EN / `J` JP) near the caret or cursor across multi-monitor setups, with auto-hide in fullscreen apps and live GUI controls for colors, opacity, font size, and offset.

### 6. Quick Launcher & Window Commander (Dual-Mode Window)
- **Dual-mode window**: press the configurable global wake hotkey (default `Pause`) to pop up a borderless topmost floating search bar centered on the active monitor; click **完整界面** to expand smoothly into the full KeyDeck configuration studio.
- **Pure TOML + directory scanning** (all editable in the `启动器` settings tab):
  - **Multi-directory async program scanner** (`configs/launcher.toml`): indexes Start Menu and portable app directories in the background.
  - **Grouped Favorites** (`configs/favorites.toml`): custom launch items organized into semantic groups (`常用文件夹`, `配置相关`, `开发相关`, `效率工具`, `硬件桌面`) with unified vector squircle icons and MRU frequency ranking.
  - **Windows Settings direct jump** (`configs/win_settings.toml`): 30+ curated `ms-settings:` and system tool entries with bilingual search keywords.
  - **Safe AST Calculator**: instant real-time math evaluation (`128 * 3.5`, `sqrt(144)`, `hex(255)`) with `Enter` to copy.
  - **Merged Flow Commander** (`app/launcher/commander/` + `configs/commander/`): type `c ` to search and execute context-aware commands for the active foreground window (including 216 Double Commander `cm_*` commands, `@paste`, `@menu`, macros, and Python scripts).

### 7. Desktop Ergonomics & Architecture
- **Single-instance fast wake**: relaunching wakes an existing window (including from the system tray) in ~130 ms.
- **`Esc` to system tray**, Close button (`×`) to exit cleanly, `--tray` flag for silent tray startup, `Ctrl+K` command palette, and 12 built-in dark/light themes.
- **Isolated Raw Input worker** (`app/core/raw_worker.py`): keeps `RegisterRawInputDevices` out of the GLFW/hook process to guarantee 0 ms `WH_KEYBOARD_LL` startup responsiveness.

## Requirements

- Windows 10 / 11
- Python 3.11+ (uses stdlib `tomllib`)
- [`imgui-bundle`](https://github.com/pthom/imgui_bundle) >= 1.93
- [`imgui-kit`](https://github.com/ruoyu0088/imgui-kit)

## Quick Start

```bash
python main.py
```

Optional flags:
- `--tray` — start hidden in the system tray
- `--theme dark|light|...` — override theme on startup
- `--no-ime` — disable floating IME indicator
- `--no-listener` — UI preview mode without global hooks

## Running Tests

```bash
python -m unittest discover -s tests -v
```

## Project Layout

```text
KeyDeck/
├── main.py                  # Entrypoint with fast single-instance wake
├── app/
│   ├── core/                # Win32 hooks, isolated Raw Input worker, TOML config,
│   │                        # remapper, debouncer, main-keyboard enhancer, IME indicator
│   ├── launcher/            # Quick Launcher engine, AST calculator, directory scanner,
│   │                        # and merged Flow Commander window-command runner
│   └── ui/                  # imgui-kit DesktopApp, G20S PRO & 87-key canvases,
│                            # floating Launcher overlay, vector icons, and 7 tabs
├── configs/                 # TOML profiles, enhancements, launcher, favorites,
│                            # win_settings, and commander rules
├── assets/                  # App & tray icon
└── tests/                   # Pure-logic unit tests
```

## License

MIT
