"""Floating Win32 IME language indicator (InputTipLite port) and keyboard layout helpers."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from ctypes import POINTER, byref, sizeof

from .enhancements_config import ImeConfig

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
imm32 = ctypes.WinDLL("imm32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_QUIT = 0x0012
WM_TIMER = 0x0113
WM_INPUTLANGCHANGEREQUEST = 0x0050
WM_IME_CONTROL = 0x0283
IMC_GETCONVERSIONMODE = 0x0001
IMC_GETOPENSTATUS = 0x0005

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
LWA_ALPHA = 0x00000002
SWP_NOACTIVATE = 0x0010
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
HWND_TOPMOST = -1

DT_CENTER = 0x00000001
DT_VCENTER = 0x00000004
DT_SINGLELINE = 0x00000020
TRANSPARENT_BK = 1
FW_BOLD = 700
DEFAULT_CHARSET = 1
MONITOR_DEFAULTTONEAREST = 2


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hwndActive", wt.HWND),
        ("hwndFocus", wt.HWND),
        ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND),
        ("hwndMoveSize", wt.HWND),
        ("hwndCaret", wt.HWND),
        ("rcCaret", wt.RECT),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wt.HDC),
        ("fErase", wt.BOOL),
        ("rcPaint", wt.RECT),
        ("fRestore", wt.BOOL),
        ("fIncUpdate", wt.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


# Win32 prototypes
imm32.ImmGetDefaultIMEWnd.argtypes = [wt.HWND]
imm32.ImmGetDefaultIMEWnd.restype = wt.HWND
user32.SendMessageTimeoutW.argtypes = [
    wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, POINTER(ctypes.c_size_t)
]
user32.SendMessageTimeoutW.restype = LRESULT
user32.GetKeyboardLayout.argtypes = [wt.DWORD]
user32.GetKeyboardLayout.restype = ctypes.c_void_p
user32.LoadKeyboardLayoutW.argtypes = [wt.LPCWSTR, wt.UINT]
user32.LoadKeyboardLayoutW.restype = ctypes.c_void_p
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.GetGUIThreadInfo.argtypes = [wt.DWORD, POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wt.BOOL
user32.ClientToScreen.argtypes = [wt.HWND, POINTER(wt.POINT)]
user32.ClientToScreen.restype = wt.BOOL
user32.GetCursorPos.argtypes = [POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HMONITOR
user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
user32.MonitorFromPoint.restype = wt.HMONITOR
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, ctypes.c_ubyte, wt.DWORD]
user32.SetLayeredWindowAttributes.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.InvalidateRect.argtypes = [wt.HWND, POINTER(wt.RECT), wt.BOOL]
user32.InvalidateRect.restype = wt.BOOL
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wt.BOOL
user32.BeginPaint.argtypes = [wt.HWND, POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wt.HDC
user32.EndPaint.argtypes = [wt.HWND, POINTER(PAINTSTRUCT)]
user32.EndPaint.restype = wt.BOOL
user32.FillRect.argtypes = [wt.HDC, POINTER(wt.RECT), wt.HBRUSH]
user32.FillRect.restype = ctypes.c_int
user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, POINTER(wt.RECT), wt.UINT]
user32.DrawTextW.restype = ctypes.c_int
user32.RegisterClassW.argtypes = [POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.GetMessageW.argtypes = [POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
gdi32.CreateSolidBrush.argtypes = [wt.COLORREF]
gdi32.CreateSolidBrush.restype = wt.HBRUSH
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
gdi32.SetTextColor.restype = wt.COLORREF
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD,
    wt.LPCWSTR,
]
gdi32.CreateFontW.restype = wt.HFONT
shell32.SHQueryUserNotificationState.argtypes = [POINTER(ctypes.c_int)]
shell32.SHQueryUserNotificationState.restype = ctypes.c_long


def _hex_to_colorref(hex_str: str) -> int:
    s = hex_str.lstrip("#")
    if len(s) != 6:
        return 0
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    return r | (g << 8) | (b << 16)


def get_focused_hwnd() -> int:
    fore = int(user32.GetForegroundWindow() or 0)
    if not fore:
        return 0
    tid = user32.GetWindowThreadProcessId(fore, None)
    gti = GUITHREADINFO()
    gti.cbSize = sizeof(GUITHREADINFO)
    if user32.GetGUIThreadInfo(tid, byref(gti)) and gti.hwndFocus:
        return int(gti.hwndFocus)
    return fore


def get_cur_layout(hwnd: int = 0) -> int:
    target = hwnd or get_focused_hwnd()
    if not target:
        return 0
    tid = user32.GetWindowThreadProcessId(target, None)
    hkl = user32.GetKeyboardLayout(tid)
    return int(hkl or 0)


def switch_to_layout(lang_id: str) -> bool:
    """Switch foreground window keyboard layout (e.g. '0804' CN, '0409' EN, '0411' JP)."""
    hkl = user32.LoadKeyboardLayoutW("0000" + lang_id, 1)
    if not hkl:
        return False
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return False
    return bool(user32.PostMessageW(hwnd, WM_INPUTLANGCHANGEREQUEST, 0, int(hkl)))


def get_ime_state(hwnd: int = 0) -> str:
    """Return 'CN', 'JP', or 'EN' for the focused window."""
    target = hwnd or get_focused_hwnd()
    if not target:
        return "EN"
    hkl = get_cur_layout(target)
    lang = hkl & 0xFF
    if lang == 0x09:
        return "EN"
    if lang == 0x11:
        return "JP"
    if lang == 0x04:
        ime_wnd = imm32.ImmGetDefaultIMEWnd(target)
        if not ime_wnd:
            return "EN"
        status = ctypes.c_size_t(0)
        user32.SendMessageTimeoutW(ime_wnd, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0, 0, 200, byref(status))
        if not status.value:
            return "EN"
        mode = ctypes.c_size_t(0)
        user32.SendMessageTimeoutW(ime_wnd, WM_IME_CONTROL, IMC_GETCONVERSIONMODE, 0, 0, 200, byref(mode))
        return "CN" if (mode.value & 1) else "EN"
    return "EN"


def _is_fullscreen_active() -> bool:
    qstate = ctypes.c_int(0)
    if shell32.SHQueryUserNotificationState(byref(qstate)) == 0:
        if qstate.value in (2, 3, 4):
            return True
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return False
    rc = wt.RECT()
    if not user32.GetWindowRect(hwnd, byref(rc)):
        return False
    if rc.right <= rc.left or rc.bottom <= rc.top:
        return False
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return False
    mi = MONITORINFO()
    mi.cbSize = sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, byref(mi)):
        return False
    m = mi.rcMonitor
    return rc.left <= m.left and rc.top <= m.top and rc.right >= m.right and rc.bottom >= m.bottom


def _get_caret_or_cursor_pos() -> tuple[int, int] | None:
    fore = int(user32.GetForegroundWindow() or 0)
    if fore:
        tid = user32.GetWindowThreadProcessId(fore, None)
        gti = GUITHREADINFO()
        gti.cbSize = sizeof(GUITHREADINFO)
        if user32.GetGUIThreadInfo(tid, byref(gti)) and gti.hwndCaret:
            rc = gti.rcCaret
            if rc.right > rc.left or rc.bottom > rc.top:
                pt = wt.POINT(rc.left, rc.bottom)
                if user32.ClientToScreen(gti.hwndCaret, byref(pt)):
                    return int(pt.x), int(pt.y)
    pt = wt.POINT()
    if user32.GetCursorPos(byref(pt)):
        return int(pt.x), int(pt.y)
    return None


class ImeIndicatorThread(threading.Thread):
    """Lightweight Win32 floating IME badge ('Z' / 'E' / 'J') near caret or cursor."""

    def __init__(self, cfg: ImeConfig) -> None:
        super().__init__(name="ime-indicator", daemon=True)
        self._lock = threading.RLock()
        self._cfg = cfg
        self._manual_hidden = False
        self._hwnd: int = 0
        self._state: str = "EN"
        self._shown: bool = False
        self._last_pos: tuple[int, int] = (-99999, -99999)
        self._last_poll_ms: int = cfg.poll_ms
        self._wndproc = WNDPROC(self._wndproc_impl)
        self._ready = threading.Event()
        self._running = False

    def update_config(self, cfg: ImeConfig) -> None:
        with self._lock:
            self._cfg = cfg

    def toggle_manual_hidden(self) -> bool:
        with self._lock:
            self._manual_hidden = not self._manual_hidden
            return self._manual_hidden

    @property
    def manual_hidden(self) -> bool:
        with self._lock:
            return self._manual_hidden

    def set_manual_hidden(self, hidden: bool) -> None:
        with self._lock:
            self._manual_hidden = bool(hidden)

    def _wndproc_impl(self, hwnd, msg, wparam, lparam):
        if msg == WM_TIMER:
            self._tick()
            return 0
        if msg == WM_PAINT:
            self._paint(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.KillTimer(hwnd, 1)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _badge_size(self, cfg: ImeConfig) -> tuple[int, int]:
        h = max(18, int(cfg.font_size * 2.1))
        w = max(20, int(h * 1.15))
        return w, h

    def _paint(self, hwnd: int) -> None:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, byref(ps))
        if not hdc:
            return
        try:
            with self._lock:
                cfg = self._cfg
                state = self._state
            if state == "CN":
                bg_hex, fg_hex, text = cfg.color_cn_bg, cfg.color_cn_text, "Z"
            elif state == "JP":
                bg_hex, fg_hex, text = cfg.color_jp_bg, cfg.color_jp_text, "J"
            else:
                bg_hex, fg_hex, text = cfg.color_en_bg, cfg.color_en_text, "E"

            w, h = self._badge_size(cfg)
            rc = wt.RECT(0, 0, w, h)
            brush = gdi32.CreateSolidBrush(_hex_to_colorref(bg_hex))
            user32.FillRect(hdc, byref(rc), brush)
            gdi32.DeleteObject(brush)

            font_h = -int(cfg.font_size * 1.45)
            hfont = gdi32.CreateFontW(
                font_h, 0, 0, 0, FW_BOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, 0, 0, cfg.font_name
            )
            old_font = gdi32.SelectObject(hdc, hfont)
            gdi32.SetBkMode(hdc, TRANSPARENT_BK)
            gdi32.SetTextColor(hdc, _hex_to_colorref(fg_hex))
            user32.DrawTextW(hdc, text, -1, byref(rc), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
            gdi32.SelectObject(hdc, old_font)
            gdi32.DeleteObject(hfont)
        finally:
            user32.EndPaint(hwnd, byref(ps))

    def _hide(self) -> None:
        if self._shown and self._hwnd:
            user32.ShowWindow(self._hwnd, SW_HIDE)
            self._shown = False
        self._last_pos = (-99999, -99999)

    def _tick(self) -> None:
        if not self._hwnd:
            return
        with self._lock:
            cfg = self._cfg
            manual_hidden = self._manual_hidden

        if cfg.poll_ms != self._last_poll_ms:
            self._last_poll_ms = cfg.poll_ms
            user32.SetTimer(self._hwnd, 1, max(50, int(cfg.poll_ms)), None)

        if not cfg.enabled or manual_hidden:
            self._hide()
            return

        if cfg.hide_in_fullscreen and _is_fullscreen_active():
            self._hide()
            return

        state = get_ime_state()
        if state == "EN" and not cfg.show_on_english:
            self._hide()
            return

        pos = _get_caret_or_cursor_pos()
        if pos is None:
            self._hide()
            return

        cx, cy = pos
        w, h = self._badge_size(cfg)
        mon_l, mon_t, mon_r, mon_b = 0, 0, (user32.GetSystemMetrics(0) or 1920), (user32.GetSystemMetrics(1) or 1080)
        hmon = user32.MonitorFromPoint(wt.POINT(cx, cy), MONITOR_DEFAULTTONEAREST)
        if hmon:
            mi = MONITORINFO()
            mi.cbSize = sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, byref(mi)):
                m = mi.rcMonitor
                mon_l, mon_t, mon_r, mon_b = m.left, m.top, m.right, m.bottom
        nx = max(mon_l, min(cx + cfg.offset_x, mon_r - w - 4))
        ny = max(mon_t, min(cy + cfg.offset_y, mon_b - h - 4))

        need_repaint = (state != self._state) or not self._shown
        self._state = state
        user32.SetLayeredWindowAttributes(self._hwnd, 0, max(40, min(255, int(cfg.transparency))), LWA_ALPHA)

        if (nx, ny) != self._last_pos or not self._shown:
            user32.SetWindowPos(self._hwnd, HWND_TOPMOST, nx, ny, w, h, SWP_NOACTIVATE)
            self._last_pos = (nx, ny)

        if not self._shown:
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            self._shown = True

        if need_repaint:
            user32.InvalidateRect(self._hwnd, None, True)

    def run(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        cls = f"KbStudioImeTip_{id(self)}"
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls
        if not user32.RegisterClassW(byref(wc)):
            self._ready.set()
            return

        ex_style = WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE
        self._hwnd = int(
            user32.CreateWindowExW(
                ex_style, cls, "InputTipLite", WS_POPUP,
                0, 0, 24, 20, None, None, hinst, None,
            )
            or 0
        )
        self._running = bool(self._hwnd)
        self._ready.set()
        if not self._hwnd:
            return

        user32.SetTimer(self._hwnd, 1, max(50, int(self._cfg.poll_ms)), None)
        msg = wt.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

        if self._hwnd:
            user32.DestroyWindow(self._hwnd)
            self._hwnd = 0
        self._running = False

    def stop(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_QUIT, 0, 0)
