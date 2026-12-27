"""Single-monitor GDI capture, UIA region tree, OpenCV smart region detection, and region composition."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore[assignment]
import numpy as np
from PIL import Image

from ..core.app_log import log_event
from ..core.template_vars import expand_template_vars
from .config import ScreenshotConfig

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_g32 = ctypes.WinDLL("gdi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:
    _dwmapi = None

_SRCCOPY = 0x00CC0020
_DIB_RGB_COLORS = 0
_MONITOR_DEFAULTTONEAREST = 2
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_DWMWA_CLOAKED = 14
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SKIP_CLASSES = frozenset({
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
})

Rect = tuple[int, int, int, int]  # (x1, y1, x2, y2) in monitor-local pixel coordinates


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

_u32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
_u32.GetCursorPos.restype = wt.BOOL
_u32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
_u32.MonitorFromPoint.restype = wt.HANDLE
_u32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(_MONITORINFO)]
_u32.GetMonitorInfoW.restype = wt.BOOL
_u32.GetDC.argtypes = [wt.HWND]
_u32.GetDC.restype = wt.HDC
_u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
_u32.ReleaseDC.restype = ctypes.c_int
_u32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
_u32.EnumWindows.restype = wt.BOOL
_u32.IsWindowVisible.argtypes = [wt.HWND]
_u32.IsWindowVisible.restype = wt.BOOL
_u32.IsIconic.argtypes = [wt.HWND]
_u32.IsIconic.restype = wt.BOOL
_u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
_u32.GetWindowRect.restype = wt.BOOL
_u32.GetWindowTextLengthW.argtypes = [wt.HWND]
_u32.GetWindowTextLengthW.restype = ctypes.c_int
_u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_u32.GetWindowTextW.restype = ctypes.c_int
_u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_u32.GetClassNameW.restype = ctypes.c_int
_u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
_u32.GetWindowLongW.restype = ctypes.c_long
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_u32.GetWindowThreadProcessId.restype = wt.DWORD
_u32.GetWindow.argtypes = [wt.HWND, wt.UINT]
_u32.GetWindow.restype = wt.HWND

_g32.CreateCompatibleDC.argtypes = [wt.HDC]
_g32.CreateCompatibleDC.restype = wt.HDC
_g32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
_g32.CreateCompatibleBitmap.restype = wt.HBITMAP
_g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
_g32.SelectObject.restype = wt.HGDIOBJ
_g32.BitBlt.argtypes = [
    wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD,
]
_g32.BitBlt.restype = wt.BOOL
_g32.GetDIBits.argtypes = [
    wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT,
    ctypes.c_void_p, ctypes.POINTER(_BITMAPINFO), wt.UINT,
]
_g32.GetDIBits.restype = ctypes.c_int
_g32.DeleteObject.argtypes = [wt.HGDIOBJ]
_g32.DeleteObject.restype = wt.BOOL
_g32.DeleteDC.argtypes = [wt.HDC]
_g32.DeleteDC.restype = wt.BOOL

_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.OpenProcess.restype = wt.HANDLE
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.CloseHandle.restype = wt.BOOL
_k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
_k32.QueryFullProcessImageNameW.restype = wt.BOOL

_UIA_CTRL_LABELS: dict[int, str] = {
    50000: "按钮",
    50002: "复选框",
    50003: "下拉框",
    50004: "输入框",
    50006: "图片",
    50007: "列表项",
    50008: "列表",
    50009: "菜单",
    50010: "菜单栏",
    50011: "菜单项",
    50016: "滚动条",
    50018: "标签页",
    50019: "标签项",
    50020: "文本",
    50021: "工具栏",
    50023: "树",
    50024: "树节点",
    50026: "分组",
    50028: "表格",
    50030: "文档",
    50032: "窗口",
    50033: "面板",
    50037: "标题栏",
}


@dataclass
class RegionNode:
    id: str
    name: str
    kind: str  # "screen" | "window" | "uia" | "smart" | "manual"
    rect: Rect
    process: str = ""
    control_type: str = ""
    children: list[RegionNode] = field(default_factory=list)


@dataclass
class CaptureSession:
    image: Image.Image  # RGB PIL image of the captured monitor
    monitor_rect: Rect  # global (left, top, right, bottom)
    width: int
    height: int
    root_node: RegionNode
    cv_regions: list[Rect] = field(default_factory=list)
    captured_at: float = field(default_factory=time.time)

    def iter_all_nodes(self) -> list[RegionNode]:
        out: list[RegionNode] = []

        def _walk(n: RegionNode) -> None:
            out.append(n)
            for c in n.children:
                _walk(c)

        _walk(self.root_node)
        return out


def get_active_monitor_rect() -> Rect:
    pt = wt.POINT(0, 0)
    _u32.GetCursorPos(ctypes.byref(pt))
    hmon = _u32.MonitorFromPoint(pt, _MONITOR_DEFAULTTONEAREST)
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if hmon and _u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcMonitor
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    w = int(_u32.GetSystemMetrics(0)) or 1920
    h = int(_u32.GetSystemMetrics(1)) or 1080
    return (0, 0, w, h)


def capture_monitor_image(mon_rect: Rect) -> Image.Image:
    """Fast Win32 GDI BitBlt capture of a single monitor -> RGB PIL.Image."""
    left, top, right, bottom = mon_rect
    w = max(1, right - left)
    h = max(1, bottom - top)

    hdc_src = _u32.GetDC(0)
    hdc_mem = _g32.CreateCompatibleDC(hdc_src)
    hbmp = _g32.CreateCompatibleBitmap(hdc_src, w, h)
    old_obj = _g32.SelectObject(hdc_mem, hbmp)
    try:
        _g32.BitBlt(hdc_mem, 0, 0, w, h, hdc_src, left, top, _SRCCOPY)

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        buf = (ctypes.c_ubyte * (w * h * 4))()
        _g32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), _DIB_RGB_COLORS)
        arr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))
        rgb = arr[:, :, [2, 1, 0]].copy()
        return Image.fromarray(rgb, mode="RGB")
    finally:
        _g32.SelectObject(hdc_mem, old_obj)
        _g32.DeleteObject(hbmp)
        _g32.DeleteDC(hdc_mem)
        _u32.ReleaseDC(0, hdc_src)


def _clip_to_monitor(r: Rect, mon: Rect) -> Rect | None:
    ml, mt, mr, mb = mon
    x1 = max(r[0], ml) - ml
    y1 = max(r[1], mt) - mt
    x2 = min(r[2], mr) - ml
    y2 = min(r[3], mb) - mt
    if x2 - x1 < 16 or y2 - y1 < 16:
        return None
    return (int(x1), int(y1), int(x2), int(y2))


def _window_bounds(hwnd: int) -> Rect | None:
    r = wt.RECT()
    if _dwmapi is not None:
        try:
            hr = _dwmapi.DwmGetWindowAttribute(
                wt.HWND(hwnd),
                wt.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
                ctypes.byref(r),
                ctypes.sizeof(r),
            )
            if hr == 0 and r.right > r.left and r.bottom > r.top:
                return (int(r.left), int(r.top), int(r.right), int(r.bottom))
        except Exception:
            pass
    if _u32.GetWindowRect(hwnd, ctypes.byref(r)) and r.right > r.left and r.bottom > r.top:
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    return None


def _is_cloaked(hwnd: int) -> bool:
    if _dwmapi is None:
        return False
    c = wt.DWORD(0)
    try:
        hr = _dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd), wt.DWORD(_DWMWA_CLOAKED), ctypes.byref(c), ctypes.sizeof(c)
        )
        return hr == 0 and c.value != 0
    except Exception:
        return False


def _proc_name(pid: int) -> str:
    h = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        sz = wt.DWORD(len(buf))
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return Path(buf.value).name
        return ""
    finally:
        _k32.CloseHandle(h)


def _list_monitor_windows(mon: Rect, exclude_pid: int) -> list[tuple[int, str, str, Rect]]:
    """Return ``[(hwnd, title, proc_name, local_rect), ...]`` for visible windows on *mon*."""
    out: list[tuple[int, str, str, Rect]] = []
    cls_buf = ctypes.create_unicode_buffer(128)
    pid_cache: dict[int, str] = {}

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not _u32.IsWindowVisible(hwnd) or _u32.IsIconic(hwnd):
            return True
        ex = _u32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        if (ex & _WS_EX_TOOLWINDOW) and not (ex & _WS_EX_APPWINDOW):
            return True
        if _u32.GetWindow(hwnd, 4) and not (ex & _WS_EX_APPWINDOW):
            return True
        _u32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
        if cls_buf.value in _SKIP_CLASSES or _is_cloaked(hwnd):
            return True

        tlen = _u32.GetWindowTextLengthW(hwnd)
        if tlen <= 0:
            return True
        tbuf = ctypes.create_unicode_buffer(tlen + 1)
        _u32.GetWindowTextW(hwnd, tbuf, tlen + 1)
        title = tbuf.value.strip()
        if not title:
            return True

        pid = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_val = int(pid.value)
        if exclude_pid and pid_val == exclude_pid:
            return True

        b = _window_bounds(hwnd)
        if b is None:
            return True
        clipped = _clip_to_monitor(b, mon)
        if clipped is None:
            return True

        proc = pid_cache.get(pid_val)
        if proc is None:
            proc = _proc_name(pid_val)
            pid_cache[pid_val] = proc

        out.append((int(hwnd), title, proc, clipped))
        return True

    cb_ref = _WNDENUMPROC(_cb)
    _u32.EnumWindows(cb_ref, 0)
    return out


_UIA_CACHE: list = []


def _get_uia_client():
    """Lazily create and reuse the COM IUIAutomation instance (avoids ~80ms per-window overhead)."""
    if _UIA_CACHE:
        return _UIA_CACHE[0]
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
    uia = comtypes.client.CreateObject(
        "{ff48dba4-60ef-4201-aa87-54103eef594e}",
        interface=uia_mod.IUIAutomation,
    )
    _UIA_CACHE.append(uia)
    return uia


def _collect_uia_children(
    hwnd: int,
    mon: Rect,
    parent_rect: Rect,
    *,
    max_depth: int,
    deadline: float,
    id_prefix: str,
) -> list[RegionNode]:
    """Collect UI Automation child regions for *hwnd* within *deadline*."""
    if time.perf_counter() >= deadline or max_depth <= 0:
        return []
    try:
        uia = _get_uia_client()
        root_el = uia.ElementFromHandle(hwnd)
        if not root_el:
            return []
        walker = uia.ControlViewWalker
    except Exception as exc:
        log_event("SHOT", "UIA_INIT_SKIP", err=str(exc))
        return []

    counter = [0]

    def _walk(el, depth: int, p_rect: Rect) -> list[RegionNode]:
        if depth > max_depth or time.perf_counter() >= deadline or counter[0] >= 180:
            return []
        nodes: list[RegionNode] = []
        try:
            child = walker.GetFirstChildElement(el)
        except Exception:
            return []

        siblings = 0
        while child and siblings < 40 and counter[0] < 180 and time.perf_counter() < deadline:
            siblings += 1
            try:
                br = child.CurrentBoundingRectangle
                raw_rect = (int(br.left), int(br.top), int(br.right), int(br.bottom))
                clipped = _clip_to_monitor(raw_rect, mon)
                if clipped is not None:
                    # Clamp within parent window rect
                    cr = (
                        max(clipped[0], p_rect[0]),
                        max(clipped[1], p_rect[1]),
                        min(clipped[2], p_rect[2]),
                        min(clipped[3], p_rect[3]),
                    )
                    cw, ch = cr[2] - cr[0], cr[3] - cr[1]
                    if cw >= 20 and ch >= 20:
                        ct_id = int(child.CurrentControlType)
                        ct_lbl = _UIA_CTRL_LABELS.get(ct_id, f"控件{ct_id}")
                        nm = str(child.CurrentName or "").strip()
                        sub_children = _walk(child, depth + 1, cr)

                        # Collapse redundant wrapper pane that has identical rect to parent
                        same_as_parent = (
                            abs(cr[0] - p_rect[0]) <= 3
                            and abs(cr[1] - p_rect[1]) <= 3
                            and abs(cr[2] - p_rect[2]) <= 3
                            and abs(cr[3] - p_rect[3]) <= 3
                        )
                        if same_as_parent and not nm:
                            nodes.extend(sub_children)
                        else:
                            counter[0] += 1
                            short_nm = nm[:32] + ("…" if len(nm) > 32 else "") if nm else ct_lbl
                            label = f"{short_nm} ({ct_lbl})" if nm and short_nm != ct_lbl else short_nm
                            nodes.append(
                                RegionNode(
                                    id=f"{id_prefix}_u{counter[0]}",
                                    name=label,
                                    kind="uia",
                                    rect=cr,
                                    control_type=ct_lbl,
                                    children=sub_children,
                                )
                            )
            except Exception:
                pass
            try:
                child = walker.GetNextSiblingElement(child)
            except Exception:
                break
        return nodes

    return _walk(root_el, 1, parent_rect)


def is_opencv_available() -> bool:
    """Return True if OpenCV (cv2) is installed and usable."""
    return cv2 is not None


def detect_cv_regions(img: Image.Image) -> list[Rect]:
    """Extract candidate rectangular UI/panel/card contours via OpenCV (~5-12ms).

    Returns an empty list when OpenCV is not installed.
    """
    if cv2 is None:
        log_event("SHOT", "CV_SKIP", reason="opencv_not_installed")
        return []
    w, h = img.size
    arr = np.asarray(img, dtype=np.uint8)
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)

    # Edge detection + slight closing to seal 1px gaps in panel borders
    edges = cv2.Canny(gray, 28, 90)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=1)

    contours, _ = cv2.findContours(closed, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    seen: set[Rect] = set()
    rects: list[Rect] = []
    max_area = w * h * 0.96
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw < 24 or ch < 18:
            continue
        if cw * ch > max_area:
            continue
        r = (int(x), int(y), int(x + cw), int(y + ch))
        if r not in seen:
            seen.add(r)
            rects.append(r)

    # Sort smallest-area first so innermost panel is picked first at any (x, y)
    rects.sort(key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
    return rects


def find_smart_region_at(
    x: int,
    y: int,
    cv_regions: list[Rect],
    img_w: int,
    img_h: int,
    *,
    expand_px: int = 3,
    level_offset: int = 0,
) -> Rect | None:
    """Find the best OpenCV region containing ``(x, y)`` and expand by ``expand_px`` for borders."""
    hits: list[Rect] = []
    for r in cv_regions:
        if r[0] <= x <= r[2] and r[1] <= y <= r[3]:
            # Deduplicate near-identical nested contours (e.g. inner vs outer edge of 1px border)
            if hits:
                prev = hits[-1]
                if (
                    abs(r[0] - prev[0]) <= 4
                    and abs(r[1] - prev[1]) <= 4
                    and abs(r[2] - prev[2]) <= 4
                    and abs(r[3] - prev[3]) <= 4
                ):
                    hits[-1] = r  # keep the slightly outer edge
                    continue
            hits.append(r)
    if not hits:
        return None
    idx = max(0, min(len(hits) - 1, level_offset))
    x1, y1, x2, y2 = hits[idx]
    pad = max(0, int(expand_px))
    return (
        max(0, x1 - pad),
        max(0, y1 - pad),
        min(img_w, x2 + pad),
        min(img_h, y2 + pad),
    )


def capture_screenshot_session(
    cfg: ScreenshotConfig,
    *,
    exclude_pid: int = 0,
) -> CaptureSession:
    """Capture the active monitor, build the window/UIA tree, and precompute OpenCV regions."""
    t0 = time.perf_counter()
    mon = get_active_monitor_rect()
    img = capture_monitor_image(mon)
    w, h = img.size
    t_img = (time.perf_counter() - t0) * 1000.0

    win_list = _list_monitor_windows(mon, exclude_pid=exclude_pid)
    per_win_sec = max(0.12, cfg.uia_timeout_ms / 1000.0)
    total_deadline = time.perf_counter() + max(0.60, per_win_sec * 3.0)

    win_nodes: list[RegionNode] = []
    for idx, (hwnd, title, proc, rect) in enumerate(win_list):
        children: list[RegionNode] = []
        t_w0 = time.perf_counter()
        # Give each of the top 4 visible windows its own UIA budget so one slow window
        # (like Double Commander) never starves sibling windows (like Windows Terminal).
        if cfg.enable_uia_tree and idx < 4 and t_w0 < total_deadline:
            win_deadline = min(total_deadline, t_w0 + per_win_sec)
            children = _collect_uia_children(
                hwnd,
                mon,
                rect,
                max_depth=cfg.uia_max_depth,
                deadline=win_deadline,
                id_prefix=f"w{idx}",
            )
        log_event(
            "SHOT",
            "WIN_UIA",
            idx=idx,
            proc=proc,
            rect=rect,
            uia_children=len(children),
            ms=round((time.perf_counter() - t_w0) * 1000.0, 1),
        )
        short_title = title[:36] + ("…" if len(title) > 36 else "")
        win_nodes.append(
            RegionNode(
                id=f"win_{hwnd}",
                name=short_title,
                kind="window",
                rect=rect,
                process=proc,
                control_type=proc or "窗口",
                children=children,
            )
        )
    t_uia = (time.perf_counter() - t0) * 1000.0

    cv_regions = detect_cv_regions(img)
    t_all = (time.perf_counter() - t0) * 1000.0

    root = RegionNode(
        id="screen_full",
        name=f"当前全屏 ({w}×{h})",
        kind="screen",
        rect=(0, 0, w, h),
        control_type="全屏",
        children=win_nodes,
    )
    log_event(
        "SHOT",
        "CAPTURED",
        size=f"{w}x{h}",
        wins=len(win_nodes),
        cv=len(cv_regions),
        img_ms=round(t_img, 1),
        uia_ms=round(t_uia - t_img, 1),
        total_ms=round(t_all, 1),
    )
    return CaptureSession(
        image=img,
        monitor_rect=mon,
        width=w,
        height=h,
        root_node=root,
        cv_regions=cv_regions,
    )


def _pack_crops_balanced(crops: list[Image.Image], gap: int) -> Image.Image:
    """Pack multiple crops into a compact, aspect-ratio-balanced 2D rectangle.

    Uses Shelf Best-Fit Decreasing Height across multiple candidate widths and picks
    the layout minimizing bounding area while penalizing overly wide/tall aspect ratios.
    """
    import math

    # Sort tallest-first for tight shelf packing (stable on ties)
    ordered = sorted(crops, key=lambda c: (-c.height, -c.width))
    max_w = max(c.width for c in ordered)
    sum_w = sum(c.width for c in ordered) + gap * (len(ordered) - 1)
    total_area = sum((c.width + gap) * (c.height + gap) for c in ordered)
    ideal_w = max(max_w, int(round(math.sqrt(total_area * 1.25))))

    # Candidate target widths: ideal landscape-balanced, square, slightly narrower/wider, plus exact sums
    cand_set: set[int] = {max_w, sum_w, ideal_w}
    for mult in (0.70, 0.85, 1.0, 1.15, 1.35, 1.60, 1.90):
        cw = int(round(ideal_w * mult))
        if max_w <= cw <= sum_w:
            cand_set.add(cw)
    # Also include exact prefix sums of widths so clean 2/3-column grids are always tested
    acc = 0
    for c in ordered:
        acc = (acc + gap + c.width) if acc else c.width
        if max_w <= acc <= sum_w:
            cand_set.add(acc)

    def _layout_for_width(target_w: int) -> tuple[int, int, list[tuple[int, int, Image.Image]]]:
        # Each shelf: [y, shelf_h, used_w]
        shelves: list[list[int]] = []
        placements: list[tuple[int, int, Image.Image]] = []
        for c in ordered:
            cw, ch = c.width, c.height
            placed = False
            # Best-fit shelf where item fits horizontally (prefer tightest height match)
            best_si = -1
            best_waste = 10**9
            for si, sh in enumerate(shelves):
                need_w = (sh[2] + gap + cw) if sh[2] > 0 else cw
                if need_w <= target_w and ch <= sh[1]:
                    waste = sh[1] - ch
                    if waste < best_waste:
                        best_waste = waste
                        best_si = si
            if best_si >= 0:
                sh = shelves[best_si]
                px = (sh[2] + gap) if sh[2] > 0 else 0
                py = sh[0]
                sh[2] = px + cw
                placements.append((px, py, c))
                placed = True
            if not placed:
                py = (shelves[-1][0] + shelves[-1][1] + gap) if shelves else 0
                shelves.append([py, ch, cw])
                placements.append((0, py, c))
        out_w = max((px + c.width for px, _py, c in placements), default=1)
        out_h = max((py + c.height for _px, py, c in placements), default=1)
        return out_w, out_h, placements

    best_score = float("inf")
    best_out: tuple[int, int, list[tuple[int, int, Image.Image]]] | None = None
    for tw in sorted(cand_set):
        ow, oh, pl = _layout_for_width(tw)
        aspect = max(ow / max(1, oh), oh / max(1, ow))
        # Penalize extreme wide/tall strips while keeping total area compact
        score = (ow * oh) * (1.0 + 0.45 * max(0.0, aspect - 1.35))
        if score < best_score:
            best_score = score
            best_out = (ow, oh, pl)

    assert best_out is not None
    out_w, out_h, placements = best_out
    canvas = Image.new("RGB", (out_w, out_h), (24, 24, 28))
    for px, py, c in placements:
        canvas.paste(c, (px, py))
    return canvas


def compose_selected_regions(
    img: Image.Image,
    rects: list[Rect],
    *,
    mode: str = "bbox",
    gap_px: int = 8,
    bbox_mask_opacity: int = 55,
) -> Image.Image:
    """Compose one or more selected rects into the final cropped/stitched/packed PIL.Image."""
    w, h = img.size
    clean: list[Rect] = []
    for x1, y1, x2, y2 in rects:
        cx1 = max(0, min(w, int(min(x1, x2))))
        cy1 = max(0, min(h, int(min(y1, y2))))
        cx2 = max(0, min(w, int(max(x1, x2))))
        cy2 = max(0, min(h, int(max(y1, y2))))
        if cx2 - cx1 >= 2 and cy2 - cy1 >= 2:
            clean.append((cx1, cy1, cx2, cy2))

    if not clean:
        return img.copy()
    if len(clean) == 1:
        return img.crop(clean[0])
    if mode == "bbox":
        bx1 = min(r[0] for r in clean)
        by1 = min(r[1] for r in clean)
        bx2 = max(r[2] for r in clean)
        by2 = max(r[3] for r in clean)
        cropped = img.crop((bx1, by1, bx2, by2))
        op = max(0, min(100, int(bbox_mask_opacity)))
        if op <= 0:
            return cropped
        # Dim unselected areas inside the bounding box while keeping selected rects 100% sharp
        from PIL import ImageDraw

        alpha_val = int(round(255.0 * op / 100.0))
        mask_l = Image.new("L", cropped.size, alpha_val)
        mdraw = ImageDraw.Draw(mask_l)
        for rx1, ry1, rx2, ry2 in clean:
            mdraw.rectangle([rx1 - bx1, ry1 - by1, rx2 - bx1 - 1, ry2 - by1 - 1], fill=0)
        overlay = Image.new("RGBA", cropped.size, (14, 16, 22, 0))
        overlay.putalpha(mask_l)
        return Image.alpha_composite(cropped.convert("RGBA"), overlay).convert("RGB")

    crops = [img.crop(r) for r in clean]
    gap = max(0, int(gap_px))
    if mode == "pack":
        return _pack_crops_balanced(crops, gap)
    if mode == "stitch_h":
        total_w = sum(c.width for c in crops) + gap * (len(crops) - 1)
        total_h = max(c.height for c in crops)
        canvas = Image.new("RGB", (total_w, total_h), (24, 24, 28))
        x = 0
        for c in crops:
            canvas.paste(c, (x, 0))
            x += c.width + gap
        return canvas

    # Default multi-region stitch: vertical ("stitch_v")
    total_w = max(c.width for c in crops)
    total_h = sum(c.height for c in crops) + gap * (len(crops) - 1)
    canvas = Image.new("RGB", (total_w, total_h), (24, 24, 28))
    y = 0
    for c in crops:
        canvas.paste(c, (0, y))
        y += c.height + gap
    return canvas


def save_screenshot_image(img: Image.Image, cfg: ScreenshotConfig) -> Path:
    """Save *img* using *cfg.save_dir* and dynamic *cfg.filename_template*."""
    out_dir = Path(os.path.expandvars(cfg.save_dir)).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_name = expand_template_vars(cfg.filename_template).strip()
    # Sanitize invalid Windows filename chars
    safe_name = "".join("_" if ch in '<>:"/\\|?*' else ch for ch in raw_name).strip()
    if not safe_name:
        safe_name = expand_template_vars("KeyDeck_{date:%Y%m%d}_{time:%H%M%S}")

    ext = ".jpg" if cfg.image_format == "jpg" else ".png"
    if not safe_name.lower().endswith((".png", ".jpg", ".jpeg")):
        safe_name += ext

    dst = out_dir / safe_name
    idx = 1
    while dst.exists():
        dst = out_dir / f"{Path(safe_name).stem}_{idx}{Path(safe_name).suffix}"
        idx += 1

    if dst.suffix.lower() in (".jpg", ".jpeg"):
        img.convert("RGB").save(dst, format="JPEG", quality=int(cfg.jpg_quality))
    else:
        img.save(dst, format="PNG")
    return dst
