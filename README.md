# Device-aware keyboard remapper (pure Python, no driver)

A Windows keyboard remapper that distinguishes **which keyboard** sent a key,
swallows that key, and sends a configured replacement instead.

Target use case: a normal keyboard **K1** and a remote-control keyboard **K2**.
Digits `1..5` on K2 become shortcuts such as `Ctrl+1` or `F14`, while `1..5`
on K1 stay normal.

## Status

- `example_remote_letters.py` — the minimal proof: K2 `1..5` -> `a..e`.
  It has been physically tested and works.
- `keyboard_remapper.py` — config-driven production version.
- `config.json` — mapping example.
- `run_remapper.bat` — double-click launcher.
- `run_example.bat` — launcher for the minimal example.
- `run_media_probe.bat` — 60-second multimedia-key diagnostic (does not block).
- `tests/test_keymap.py` — parser, config, and sticky-mode unit tests (no hardware).

No driver, no third-party Python package, no GUI.

## Why the obvious design does not work

The natural idea is:

```text
Raw Input sees the device -> remember "K2 just sent 1"
low-level hook sees 1 -> look up the remembered device -> block or pass
```

This cannot work in the required order:

1. `WH_KEYBOARD_LL` runs **before** Raw Input.
2. If the hook returns 1 immediately, Windows never generates `WM_INPUT`, so
   Raw Input cannot tell us which device it was.
3. If the hook passes the key, the foreground application already receives it.
4. Sleeping inside the hook and waiting for Raw Input does not help: a
   separate-process key sink receives the key **before** Raw Input arrives
   (measured; see `tools/probe_delayed_console.py`).
5. `RIDEV_NOLEGACY` is per-process, not global; it cannot suppress keys going
   to other applications.

So pure Python + no driver cannot identify a device and block its key in the
same keystroke.

## The sticky-mode solution

We accept **one leaked key** when switching devices, and then track the device
continuously:

```text
K2 key down/up
    -> Raw Input (hDevice -> path) -> mode = remote
    -> while remote, mapped key-down is swallowed and replaced
    -> key-up is passed through, so Raw Input can still see the device
K1 key down/up
    -> Raw Input -> mode = local
    -> keys pass normally
```

Practical behavior:

- Press any harmless key on K2 (for example `Home`) to enter remote mode.
  That first key is not remapped.
- Press K2 `1` — it is swallowed and `Ctrl+1` is sent. The target sees no `1`.
- Press a key on K1 — the first mapped K1 digit may still be remapped once;
  its key-up reveals K1 and the mode returns to local.
- A timeout (`mode_timeout_sec`, default 5 s) returns to local mode if no K2
  key is seen. This is a fallback for a lost key-up.

## Configuration

`config.json`:

```json
{
  "remote_match": ["VID_4842&PID_0001"],
  "mode_timeout_sec": 5.0,
  "mappings": {
    "1": "ctrl+1",
    "2": "F14",
    "3": "ctrl+shift+3",
    "4": "win+h",
    "5": "F15"
  },
  "suppress_unmapped": false,
  "ignore_repeat": true,
  "log_keys": true
}
```

- `remote_match` — one or more substrings of the remote's Raw Input device path,
  case-insensitive. Use `--list-devices` to print the real paths.
- `mappings` — source key -> replacement. Source keys are matched by virtual-key
  code. Replacement supports `ctrl`, `shift`, `alt`, `win` plus one key.
- `suppress_unmapped` — if `true`, every remote key not in `mappings` is also
  swallowed. Default `false`.
- `ignore_repeat` — hold a mapped key: send the replacement only once instead of
  repeating it. Default `true`.
- `log_keys` — print every physical key and each remap. Useful while testing.

Key names include letters, digits, `F1..F24`, `Enter`, `Esc`, `Tab`, `Space`,
arrows, `Home`, `End`, `PageUp`, `PageDown`, `Insert`, `Delete`, `Backspace`,
`Ctrl`, `Shift`, `Alt`, `Win`, `num0..num9`, and punctuation names such as
`comma`, `period`, `slash`, `semicolon`. Hex virtual-key codes such as `0x7D`
are accepted too. Multimedia names are also accepted: `volume_up`,
`volume_down`, `volume_mute`, `media_play_pause`, `media_next`, `media_prev`,
`media_stop`, `browser_back`, and similar.

## Multimedia keys (K2 play / next / volume)

K2 exposes more than one HID collection. `GetRawInputDeviceList` shows:

| K2 collection | Usage page / usage | Contents |
|---|---|---|
| `MI_02&Col01` | `1 / 6` (keyboard) | normal keyboard keys |
| `MI_02&Col02` | `12 / 1` (consumer control) | play/pause, next/previous, volume |
| `MI_03` | mouse | air-mouse pointer |
| `MI_04` | `0xFF00 / 0` (vendor) | vendor data |

The current `RawListener` registers only usage page `1/6`, and
`WH_KEYBOARD_LL` only receives keyboard-class events. Therefore multimedia
keys may be completely invisible to both layers: Raw Input never sees them,
and the hook never gets a VK to block.

There is an important distinction:

- If K2 sends a media key as an ordinary keyboard VK (`0xB0`–`0xB3`,
  `0xAD`–`0xAF`), the hook can block it and the mapping works. `probe_media.py`
  will print a `HOOK vk=0xB3 ...` line.
- If K2 sends it only as a HID consumer report, the hook does not see it. Raw
  Input can identify K2 from the consumer collection, but Raw Input cannot
  suppress the original action. Pure Python + no driver cannot block it.

Run the diagnostic before changing config:

```text
run_media_probe.bat
```

Press K2 Play/Pause, Next, Previous, Vol+/Vol-/Mute once each. The probe does
not block anything. It prints:

- `HOOK vk=...` — the keyboard hook saw the key (blockable);
- `RAW-HID ...` — a consumer report arrived (identifiable, but not blockable by
  Raw Input alone).

If only `RAW-HID` appears, the honest options are:

1. Accept the original media action and send an **additional** shortcut from a
   consumer Raw Input listener (the original still happens).
2. Reconfigure the remote in its vendor software/firmware so the button sends a
   keyboard key instead of a consumer usage.
3. Install a real interception driver / HID filter (excluded by this project).
4. Use a different remote whose media buttons are keyboard keys.

## Run

Double-click:

```text
run_remapper.bat
```

or:

```powershell
cd C:\Users\ruoyu\workspace\keyboard
C:\pixi_env\.pixi\envs\default\python.exe keyboard_remapper.py --config config.json
```

Useful options:

```text
--list-devices     print Raw Input keyboard device paths and exit
--duration 30      run for 30 seconds, then exit
--verbose          log every key
--config PATH      use another JSON config
```

Console commands while running: `r` reset to local, `s` status, `l` list
devices, `q` quit.

## Test procedure

1. Start the program; verify:
   ```text
   RAW    register -> True
   HOOK   install -> True
   ```
2. Press a harmless K2 key. The log should show the remote path and:
   ```text
   MODE   -> remote (from raw device)
   ```
3. Press K2 `1` in Notepad. You should see:
   ```text
   REMAP  vk=0x31 -> ctrl+1 (swallow down)
   SEND   ctrl+1 (vk=0x31)
   ```
   No `1` should appear in Notepad. (`Ctrl+1` may do nothing in Notepad; that is
   fine — the important part is that `1` is absent.)
4. Press K2 `2`. `F14` is sent; use a key viewer if you want to see it.
5. Press K1 `1`. It may be wrongly remapped once; release it, then press K1 `1`
   again — it should type `1` normally.
6. If the mode does not return, press `Shift` on K1, or wait 5 seconds.

## Limitations

- **The first key after switching devices leaks.** This is unavoidable with a
  pure-Python hook: the key must pass before Raw Input can identify the device.
- **One mistaken key when returning to K1** if the first K1 key is a mapped
  digit. Its key-up should switch back immediately; a timeout is the fallback.
- **Key-up is passed through** for swallowed keys, so the target may receive a
  key-up without a key-down. Most applications ignore it.
- **Elevated foreground windows** (UAC, Task Manager, some installers) bypass a
  non-elevated low-level hook (UIPI). Run as administrator if you need those.
- **Secure desktop** (UAC prompt, lock screen) cannot be reached by this method.
- **Games with raw input / anti-cheat** may ignore synthetic input or object to
  it. This is not a bypass tool.
- **No driver** means no per-key hardware-level interception. The project
  deliberately does not install Interception or any kernel driver.

## AHK v2 port (later)

The same architecture is portable to AHK v2:

- low-level hotkeys for swallowing and replacement;
- `OnMessage(0x00FF)` + `RegisterRawInputDevices` for `hDevice`;
- a shared sticky-mode variable;
- `SendInput` / `SendEvent` for the replacement.

AHK has the same layer contradiction as Python: hotkeys can block but do not
expose the device; Raw Input exposes the device but arrives after the key. The
sticky-mode compromise is therefore also the right design for the AHK version.

## Reference project

`ref/` was analysed but **not run**. It contains only a Raw Input listener and
no `SetWindowsHookEx`/`WH_KEYBOARD_LL`; its "block" action is literally `pass`,
so it cannot suppress a physical key. See `ref/action_dispatcher.py`.
