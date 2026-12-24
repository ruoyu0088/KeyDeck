"""Observe K2 media keys at both layers.

Registers Raw Input for:
  * keyboard      usage page 0x01, usage 0x06
  * consumer      usage page 0x0C, usage 0x01
  * system control usage page 0x01, usage 0x80
and also installs WH_KEYBOARD_LL.

Run it, press Play/Pause, Next, Previous, Vol+/Vol-/Mute on K2, then read the
log.  Nothing is blocked; this is diagnostic only.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import threading
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_APPCOMMAND = 0x0319

WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
SW_SHOW = 5
COLOR_WINDOW = 5
IDC_ARROW = 32512

APPCOMMAND_NAMES = {
    0x08: "VOLUME_MUTE",
    0x09: "VOLUME_DOWN",
    0x0A: "VOLUME_UP",
    0x0B: "MEDIA_NEXT",
    0x0C: "MEDIA_PREV",
    0x0D: "MEDIA_STOP",
    0x0E: "MEDIA_PLAY_PAUSE",
}

RIDEV_INPUTSINK = 0x00000100
RIDEV_DEVNOTIFY = 0x00020000
RID_INPUT = 0x10000003
RIDI_DEVICENAME = 0x20000007
RIM_TYPEHID = 2

WH_KEYBOARD_LL = 13
HC_ACTION = 0
LLKHF_INJECTED = 0x10

# Consumer page usages.
CONSUMER_NAMES = {
    0x00B0: "Next Track",
    0x00B1: "Previous Track",
    0x00B2: "Stop",
    0x00B3: "Play/Pause",
    0x00B4: "Mail",
    0x00B5: "Media Select",
    0x00B6: "App1",
    0x00B7: "App2",
    0x00CD: "Play",
    0x00E2: "Mute",
    0x00E9: "Volume Up",
    0x00EA: "Volume Down",
    0x0183: "Media Top Menu",
    0x018A: "Media Home",
    0x0192: "Media Back",
    0x0194: "Media Forward",
    0x0221: "Search",
    0x0223: "Home",
    0x0225: "AC Back",
    0x0226: "AC Forward",
    0x0227: "AC Stop",
    0x0228: "AC Refresh",
    0x0229: "AC Bookmarks",
}

VK_NAMES = {
    0xAD: "VK_VOLUME_MUTE",
    0xAE: "VK_VOLUME_DOWN",
    0xAF: "VK_VOLUME_UP",
    0xB0: "VK_MEDIA_NEXT_TRACK",
    0xB1: "VK_MEDIA_PREV_TRACK",
    0xB2: "VK_MEDIA_STOP",
    0xB3: "VK_MEDIA_PLAY_PAUSE",
    0xB4: "VK_LAUNCH_MAIL",
    0xB5: "VK_LAUNCH_MEDIA_SELECT",
    0xB6: "VK_LAUNCH_APP1",
    0xB7: "VK_LAUNCH_APP2",
}


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wt.USHORT),
        ("usUsage", wt.USHORT),
        ("dwFlags", wt.DWORD),
        ("hwndTarget", wt.HWND),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wt.DWORD),
        ("dwSize", wt.DWORD),
        ("hDevice", wt.HANDLE),
        ("wParam", wt.WPARAM),
    ]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [
        ("MakeCode", wt.USHORT),
        ("Flags", wt.USHORT),
        ("Reserved", wt.USHORT),
        ("VKey", wt.USHORT),
        ("Message", wt.UINT),
        ("ExtraInformation", wt.ULONG),
    ]


class RAWHID(ctypes.Structure):
    _fields_ = [
        ("dwSizeHid", wt.DWORD),
        ("dwCount", wt.DWORD),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.RegisterClassW.restype = wt.ATOM
user32.RegisterClassW.argtypes = [ctypes.c_void_p]
user32.GetRawInputData.restype = wt.UINT
user32.GetRawInputData.argtypes = [
    wt.HANDLE, wt.UINT, wt.LPVOID, ctypes.POINTER(wt.UINT), wt.UINT,
]
user32.GetRawInputDeviceInfoW.restype = wt.UINT
user32.GetRawInputDeviceInfoW.argtypes = [
    wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT),
]
user32.RegisterRawInputDevices.restype = wt.BOOL
user32.RegisterRawInputDevices.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT,
]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.GetForegroundWindow.restype = wt.HWND
user32.SetFocus.argtypes = [wt.HWND]
user32.SetFocus.restype = wt.HWND
user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wt.HANDLE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


def device_name(hdevice: int) -> str:
    size = wt.UINT(0)
    user32.GetRawInputDeviceInfoW(hdevice, RIDI_DEVICENAME, None, ctypes.byref(size))
    if size.value <= 1:
        return "?"
    buf = ctypes.create_unicode_buffer(size.value + 1)
    got = user32.GetRawInputDeviceInfoW(
        hdevice, RIDI_DEVICENAME, buf, ctypes.byref(size)
    )
    return buf.value if got not in (0, 0xFFFFFFFF) else "?"


def decode_consumer(data: bytes) -> list[str]:
    """Best-effort HID consumer report decode, including report ID variants."""
    out: list[str] = []
    if not data:
        return out
    # Try 16-bit little-endian usages at every offset, both with and without
    # a leading report ID.  Also treat single bytes as usages for short reports.
    for off in (0, 1):
        chunk = data[off:]
        for i in range(0, len(chunk) - 1, 2):
            usage = chunk[i] | (chunk[i + 1] << 8)
            if usage in CONSUMER_NAMES:
                out.append(f"0x{usage:04X} {CONSUMER_NAMES[usage]}")
        if out:
            break
    if not out and len(data) <= 2:
        for b in data:
            if b in CONSUMER_NAMES:
                out.append(f"0x{b:04X} {CONSUMER_NAMES[b]}")
    return out


class Probe:
    def __init__(self, visible: bool = False, block: bool = False) -> None:
        self.hwnd = wt.HWND()
        self.hook = wt.HHOOK()
        self.hook_proc = None
        self.wnd_proc = None
        self.lock = threading.Lock()
        self.start = time.perf_counter()
        self.visible = visible
        self.block = block

    def log(self, msg: str) -> None:
        t = time.perf_counter() - self.start
        with self.lock:
            print(f"{t:8.3f}  {msg}", flush=True)

    def wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            self.on_raw(lparam)
            return 0
        if msg == WM_APPCOMMAND:
            cmd = (int(lparam) >> 16) & 0x0FFF
            device = int(lparam) & 0xFFFF
            self.log(
                f"APPCOMMAND cmd=0x{cmd:02X} "
                f"{APPCOMMAND_NAMES.get(cmd, '?')} device=0x{device:04X}"
            )
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def on_raw(self, lparam) -> None:
        size = wt.UINT(0)
        user32.GetRawInputData(
            lparam, RID_INPUT, None, ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER)
        )
        if not size.value:
            return
        buf = ctypes.create_string_buffer(size.value)
        got = user32.GetRawInputData(
            lparam, RID_INPUT, buf, ctypes.byref(size),
            ctypes.sizeof(RAWINPUTHEADER),
        )
        if got in (0, 0xFFFFFFFF):
            self.log(f"GetRawInputData failed err={ctypes.get_last_error()}")
            return
        header = RAWINPUTHEADER.from_buffer(buf)
        name = device_name(int(header.hDevice or 0))
        if header.dwType == 1:  # keyboard
            kb = RAWKEYBOARD.from_buffer(buf, ctypes.sizeof(RAWINPUTHEADER))
            self.log(
                f"RAW-KEY vk=0x{kb.VKey:02X} scan=0x{kb.MakeCode:02X} "
                f"msg=0x{kb.Message:04X} dev={name}"
            )
        elif header.dwType == RIM_TYPEHID:
            hid = RAWHID.from_buffer(buf, ctypes.sizeof(RAWINPUTHEADER))
            data_len = min(hid.dwSizeHid * hid.dwCount, 64)
            data = bytes(
                buf[ctypes.sizeof(RAWINPUTHEADER) + ctypes.sizeof(RAWHID):
                    ctypes.sizeof(RAWINPUTHEADER) + ctypes.sizeof(RAWHID) + data_len]
            )
            decoded = decode_consumer(data)
            self.log(
                f"RAW-HID len={hid.dwSizeHid}x{hid.dwCount} "
                f"data={data.hex(' ')} decoded={decoded or '-'} dev={name}"
            )

    def hook_callback(self, ncode, wparam, lparam):
        if ncode == HC_ACTION:
            kb = KBDLLHOOKSTRUCT.from_address(lparam)
            name = VK_NAMES.get(kb.vkCode, "")
            is_up = bool(kb.flags & 0x80)
            if kb.vkCode >= 0xAD or name:
                self.log(
                    f"HOOK vk=0x{kb.vkCode:02X} {name} scan=0x{kb.scanCode:02X} "
                    f"flags=0x{kb.flags:02X} inj={bool(kb.flags & LLKHF_INJECTED)}"
                )
            if (
                self.block
                and 0xAD <= kb.vkCode <= 0xB7
                and (kb.flags & LLKHF_INJECTED)
                and not is_up
            ):
                self.log(f"BLOCK injected media vk=0x{kb.vkCode:02X}")
                return 1
        return user32.CallNextHookEx(self.hook, ncode, wparam, lparam)

    def run(self, duration: float) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        self.wnd_proc = WNDPROC(self.wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self.wnd_proc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.hbrBackground = ctypes.c_void_p(COLOR_WINDOW + 1)
        wc.lpszClassName = "KbMediaProbe"
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err not in (1410,):  # class already exists
                raise OSError(err, "RegisterClassW")
        if self.visible:
            style = WS_OVERLAPPEDWINDOW | WS_VISIBLE
            parent = None
            self.hwnd = user32.CreateWindowExW(
                0, wc.lpszClassName,
                "K2 media probe - press media keys here",
                style, 120, 120, 760, 320, parent, None, hinst, None,
            )
        else:
            self.hwnd = user32.CreateWindowExW(
                0, wc.lpszClassName, "KbMediaProbe", 0,
                0, 0, 0, 0, wt.HWND(-3), None, hinst, None,
            )
        if not self.hwnd:
            raise OSError(ctypes.get_last_error(), "CreateWindowExW")
        if self.visible:
            user32.ShowWindow(self.hwnd, SW_SHOW)
            user32.SetForegroundWindow(self.hwnd)
            user32.SetFocus(self.hwnd)
            self.log(
                f"window=0x{int(self.hwnd):X} "
                f"foreground=0x{int(user32.GetForegroundWindow()):X}"
            )

        self.hook_proc = HOOKPROC(self.hook_callback)
        self.hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self.hook_proc, hinst, 0
        )
        if not self.hook:
            raise OSError(ctypes.get_last_error(), "SetWindowsHookExW")
        self.log(f"hook installed={bool(self.hook)}")

        devices = (RAWINPUTDEVICE * 3)()
        specs = [(0x01, 0x06), (0x0C, 0x01), (0x01, 0x80)]
        for dev, (page, usage) in zip(devices, specs):
            dev.usUsagePage = page
            dev.usUsage = usage
            dev.dwFlags = RIDEV_INPUTSINK
            dev.hwndTarget = self.hwnd
        ok = user32.RegisterRawInputDevices(
            devices, 3, ctypes.sizeof(RAWINPUTDEVICE)
        )
        self.log(f"raw register={bool(ok)} err={ctypes.get_last_error()}")
        if not ok:
            raise OSError(ctypes.get_last_error(), "RegisterRawInputDevices")

        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            msg = wt.MSG()
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0012:  # WM_QUIT
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.02)

        user32.UnhookWindowsHookEx(self.hook)
        user32.DestroyWindow(self.hwnd)
        self.log("done")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument(
        "--visible", action="store_true",
        help="show a foreground window that logs WM_APPCOMMAND",
    )
    ap.add_argument(
        "--block", action="store_true",
        help="block injected media VKs at WH_KEYBOARD_LL",
    )
    args = ap.parse_args()
    print("Press K2 media keys: Play/Pause, Next, Previous, Vol+/Vol-/Mute.")
    if args.block:
        print("BLOCKING injected media VKs; watch whether APPCOMMAND still arrives.")
    else:
        print("This probe does NOT block anything.")
    if args.visible:
        print("Click the probe window first so it is the foreground window.")
    Probe(visible=args.visible, block=args.block).run(args.duration)


if __name__ == "__main__":
    main()
