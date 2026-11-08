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
- `config.allkeys.json` — strict full-key config: every key in the added set is
  `self` (send itself); media keys are silent except the explicit
  `media_play_pause: win+h` mapping and the DeepSeek-window rules for
  `media_next` / `volume_up`; `consumer_mappings` maps the K2 OK button to
  `Enter` and the Voice button to `Win+H`.
- `config.python.json` — routes every remote key through `handlers.smart`, so
  the foreground window decides the output; media keys stay silent.
- `handlers.py` — window-aware Python handler example.
- `run_remapper.bat` — double-click launcher (digit example).
- `run_remapper_python.bat` — launcher using `config.python.json`.
- `run_example.bat` — launcher for the minimal example.
- `run_media_probe.bat` — 60-second multimedia-key diagnostic (does not block).
- `run_media_suppress_test.bat` — foreground APPCOMMAND sink + hidden blocking
  probe; verifies that suppressing a media VK also suppresses the action.
- `config.media.json` — example config for remapping K2 media keys.
- `run_remapper_media.bat` — launcher using `config.media.json`.
- `tests/test_keymap.py` — parser, config, sticky-mode, and Python-handler unit
  tests (no hardware); currently 27 tests.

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
  "default_action": "self",
  "media_action": "none",
  "mappings": {
    "1": "ctrl+1",
    "2": "F14",
    "3": "ctrl+shift+3",
    "4": "win+h",
    "5": "F15",
    "0": "self",
    "6": "self",
    "7": "self",
    "8": "self",
    "9": "self",
    "browser_back": "self",
    "browser_home": "self",
    "pageup": "self",
    "pagedown": "self",
    "up": "self",
    "down": "self",
    "left": "self",
    "right": "self",
    "backspace": "self",
    "appkey": "self"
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
- `default_action` — fallback for every remote key not listed in `mappings`.
  `"self"` means "let the original key through". Omit it (or use `null`) to keep
  the old behavior: unmapped keys pass unless `suppress_unmapped` is true.
- `media_action` — fallback for media VKs (`0xAD..0xB7`) that are not listed
  explicitly. `"none"` swallows them and sends nothing.
- `suppress_unmapped` — if `true`, every remote key with no action is also
  swallowed. Default `false`.
- `ignore_repeat` — hold a mapped key: send the replacement only once instead of
  repeating it. Default `true`.
- `log_keys` — print every physical key and each remap. Useful while testing.

Key names include letters, digits, `F1..F24`, `Enter`, `Esc`, `Tab`, `Space`,
arrows, `Home`, `End`, `PageUp`, `PageDown`, `Insert`, `Delete`, `Backspace`,
`Ctrl`, `Shift`, `Alt`, `Win`, `AppKey`, `num0..num9`, and punctuation names such
as `comma`, `period`, `slash`, `semicolon`. Hex virtual-key codes such as
`0x7D` are accepted too. Multimedia names are also accepted: `volume_up`,
`volume_down`, `volume_mute`, `media_play_pause`, `media_next`, `media_prev`,
`media_stop`, `browser_back`, `browser_home`, and similar.

`config.allkeys.json` is the strict full-key config: every key in the added set
is explicitly `self`, `default_action` is `self`, and `media_action` is `none`.
`media_next` and `volume_up` are routed to `py:handlers.media` for the DeepSeek
browser shortcut described below; the remaining media keys are silent.

### DeepSeek browser shortcut

In `config.allkeys.json`, `media_next` and `volume_up` use
`py:handlers.media`. When the foreground process is Chrome, Edge, or Brave and
the window title contains `DeepSeek -` or `- DeepSeek`:

| K2 key | Sends |
|---|---|
| `media_next` | `Ctrl+Enter` |
| `volume_up` | `Ctrl+Alt+P` |

Everywhere else — and for every other media key — the handler returns `none`,
so the key is swallowed and nothing is sent.

### Consumer-only buttons (OK / Voice)

Some remote buttons are HID **consumer-control** usages and never become a
keyboard VK. K2 reports:

| Button | Report | Usage | Default |
|---|---|---|---|
| OK | `CONSUMER data=03 41 00` | `0x41` (`Menu Pick`) | `Enter` |
| Voice | `CONSUMER data=03 cf 00` | `0xCF` (`Voice Command`) | `Win+H` |

Because there is no VK, they cannot go in `mappings`; use a separate
`consumer_mappings` section instead:

```json
"consumer_mappings": {
  "ok": "enter",
  "voice": "win+h"
}
```

`ok`, `menu_pick`, `menupick`, and `select` all mean usage `0x41`; `voice`,
`voice_command`, and `voicecommand` mean `0xCF`; raw numbers such as `"0x41"`
or `"0xcf"` are accepted too. The action uses the same grammar as a normal
mapping (`enter`, `ctrl+enter`, `none`, or `py:handlers.func`). One action is
sent per press; the all-zero release report re-arms the button.

A consumer-only button is read from Raw Input, so the original consumer event
has already reached Windows by the time the replacement is sent. Unlike a
keyboard key, it cannot be suppressed by the low-level hook. For K2's OK this is
fine because it has no keyboard action; if a future consumer button also
triggers a system action, that action will still occur.

`config.python.json` is the window-aware variant: its `default_action` is
`py:handlers.smart`, so **every** remote key calls the Python function, and the
function decides whether to pass it, block it, or send something else.

## Per-key Python functions (window-aware output)

Any source key can run a Python function instead of a fixed replacement:

```json
{
  "default_action": "self",
  "media_action": "none",
  "mappings": {
    "1": "py:handlers.smart",
    "browser_back": "py:handlers.smart",
    "appkey": "py:handlers.smart"
  }
}
```

`py:handlers.smart` means: import `handlers.py` from the config file's directory,
then call `smart`. `py:package.module.function` and
`py:package.module:function` are also accepted.

To route **every** remote key through Python without listing each one, set
`"default_action": "py:handlers.smart"` (and optionally `"media_action"` too);
explicit `mappings` still take precedence. This is the clean way to implement
"all keys call a function that looks at the foreground window and decides".

The function receives a `KeyContext` and runs in the keyboard-hook thread at the
moment of the key-down:

```python
from keyboard_remapper import KeyContext

def smart(ctx: KeyContext) -> str | list[str]:
    if "notepad" in ctx.foreground.process.casefold():
        return {"1": "ctrl+1", "2": "ctrl+2"}.get(ctx.name, "self")
    if ctx.name == "appkey":
        return "shift+f10"
    return "self"
```

`KeyContext` fields:

- `vk` — virtual-key code (`0x31` for `1`);
- `name` — canonical name (`"1"`, `"browser_back"`, `"appkey"`, ...);
- `scan` — scan code;
- `device` — last device path Raw Input reported (sticky-mode best guess);
- `remote` — whether sticky remote mode is active;
- `foreground` — `WindowInfo(hwnd, title, class_name, pid, process)`, captured
  immediately before the function runs. `process` is the executable basename,
  such as `notepad.exe`.

Return values:

- `"self"` — pass the physical key through unchanged (most common fallback);
- `"none"` — swallow it and send nothing;
- `"ctrl+1"`, `"F14"`, ... — swallow it and send that chord;
- `["ctrl+c", "alt+tab"]` — send several chords in order;
- `None` or `""` — swallow it and send nothing.

Rules and failure behavior:

- Keep the function fast (well under 50 ms). It is called inside
  `WH_KEYBOARD_LL`; sleeping or waiting there delays every key.
- If the function raises, the remapper logs `PY!` and **passes the original key**
  (fail-open), so a typo cannot lock the keyboard.
- `"self"` cannot be mixed with other actions in one list.
- A handler cannot return another `py:` action (no recursion).
- Config files are trusted executable input: `py:` imports Python code.
- `config.python.json` uses `handlers.smart` as `default_action`, so every remote
  key goes through it; `handlers.py` is the editable example. `config.allkeys.json`
  uses fixed `self` actions except for the two conditional DeepSeek media keys.

## Multimedia keys (K2 play / next / volume)

K2 exposes more than one HID collection. `GetRawInputDeviceList` shows:

| K2 collection | Usage page / usage | Contents |
|---|---|---|
| `MI_02&Col01` | `1 / 6` (keyboard) | normal keyboard keys |
| `MI_02&Col02` | `12 / 1` (consumer control) | play/pause, next/previous, volume |
| `MI_03` | mouse | air-mouse pointer |
| `MI_04` | `0xFF00 / 0` (vendor) | vendor data |

On this K2, `WH_KEYBOARD_LL` **does see** media keys, but they arrive marked
`LLKHF_INJECTED` (`flags=0x11`): Windows first decodes the consumer report and
then synthesizes a keyboard VK. The consumer HID report arrives about 20 ms
later and carries the real K2 device path. The keyboard Raw Input event for the
injected VK has `hDevice == 0`, so the consumer collection is the only reliable
device signal for these keys.

Observed mapping:

| K2 button | Hook VK | Consumer usage |
|---|---|---|
| Play/Pause | `0xB3` | `0x00CD` |
| Next | `0xB0` | `0x00B5` |
| Previous | `0xB1` | `0x00B6` |
| Volume Up | `0xAF` | `0x00E9` |
| Volume Down | `0xAE` | `0x00EA` |
| Mute | `0xAD` | `0x00E2` |

### Does blocking the VK stop the original action?

Yes, when the hook actually sees the VK. We verified this with
`tools/appcommand_sink.py`: a separate foreground window logs `WM_APPCOMMAND`
while a hidden probe blocks the injected VK.

- Without blocking: sink receives `APPCOMMAND cmd=0x0E MEDIA_PLAY_PAUSE`.
- With blocking: probe logs `BLOCK injected media vk=0xB3`, sink receives
  **zero** `APPCOMMAND`s.
- With the **physical K2**, the hidden probe logged `BLOCK` for Volume Up/Down
  while a foreground sink received zero `APPCOMMAND`s. The production remapper
  then logged `REMAP vk=0xAE -> F20` and `SEND F20`, and the original volume
  action did not occur.

An earlier visible probe appeared to show no `HOOK`/`BLOCK` at all. That probe
was invalid: when the probe's own window is foreground, Windows delivers
`WM_APPCOMMAND` directly to it and the media VK does not pass through
`WH_KEYBOARD_LL`. The remapper has no visible foreground window, so this is not
a problem in normal use.

Run the verification:

```text
run_media_suppress_test.bat
```

Click the sink window once, then press K2 media keys. Expected: `[probe] BLOCK`
lines and `done count=0`. The `count` is the number of original media actions
that still reached the foreground window.

### How the remapper handles them

The production engine now:

- accepts injected events for media VKs (`0xAD..0xB7`) instead of skipping all
  injected input;
- registers a second Raw Input collection, consumer page `0x0C/1`, and uses a
  non-zero report from K2 `MI_02&Col02` to enter sticky remote mode;
- swallows both the injected media key-down and key-up, then sends the mapped
  replacement.

Add mappings to `config.json` (or use `config.media.json`):

```json
"media_play_pause": "F16",
"media_next": "F17",
"media_prev": "F18",
"volume_up": "F19",
"volume_down": "F20",
"volume_mute": "F21"
```

Source keys are the **hook VK names** in the table above. Do not use the
consumer usage names: K2 "Next" reports usage `0xB5` (Media Select) and
"Previous" reports `0xB6` (App1), but both still arrive as VK `0xB0` / `0xB1`.

Sticky mode applies here too: the first media key after switching to K2 is
still leaked, and it is the consumer report that enters remote mode. Press a
harmless K2 key first, or accept that one media action. While remote mode is
active, an injected media VK from **any** keyboard is treated as K2; this is
the same sticky-mode compromise as ordinary keys.

The old `run_media_block_probe.bat` remains as a diagnostic, but its visible
window takes the `WM_APPCOMMAND` path and bypasses the hook; use
`run_media_suppress_test.bat` for a meaningful result.

## Run

Double-click:

```text
run_remapper.bat
```

For the all-key `self` config use:

```text
run_remapper_python.bat
```

`run_remapper_python.bat` uses `config.python.json`, where every remote key goes
through `handlers.smart`. To test the strict all-`self` config instead, run
`keyboard_remapper.py --config config.allkeys.json`.

For the media-key mappings use:

```text
run_remapper_media.bat
```

or:

```powershell
cd C:\Users\ruoyu\workspace\keyboard
C:\pixi_env\.pixi\envs\default\python.exe keyboard_remapper.py --config config.python.json
```

For strict pass-through, replace `config.python.json` with `config.allkeys.json`.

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
   RAW    keyboard register -> True
   RAW    consumer register -> True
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
7. For media keys, use the media config:
   ```powershell
   C:\pixi_env\.pixi\envs\default\python.exe keyboard_remapper.py --config config.media.json
   ```
   Press a harmless K2 key to enter remote mode, then Play/Next/Volume. The log
   should show `CONSUMER` and `REMAP vk=0xB3 ...`, and Windows' own media action
   should not happen. The first media key after switching to K2 leaks.
8. For the all-key Python handler config:
   ```powershell
   C:\pixi_env\.pixi\envs\default\python.exe keyboard_remapper.py --config config.python.json --verbose
   ```
   Press a harmless K2 key, then `1` in Notepad. The log should show
   `REMAP ... (python)` and send `ctrl+1`. In a normal window the same key should
   pass through because `handlers.smart` returns `"self"`. Press `AppKey` to see
   `shift+f10`. Media keys show `-> none` and send nothing. For the strict
   all-`self` behavior use `config.allkeys.json` instead.

## Limitations

- **The first key after switching devices leaks.** This is unavoidable with a
  pure-Python hook: the key must pass before Raw Input can identify the device.
- **One mistaken key when returning to K1** if the first K1 key is a mapped
  digit. Its key-up should switch back immediately; a timeout is the fallback.
- **First media key also leaks** after switching to K2. The consumer report
  enters remote mode; subsequent mapped media keys are blocked.
- **Ordinary key-up is passed through** for swallowed keys, so the target may
  receive a key-up without a key-down. Most applications ignore it. Media
  key-up is swallowed together with its key-down.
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
