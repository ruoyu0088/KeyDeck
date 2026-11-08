"""A foreground window that only logs WM_APPCOMMAND.

Used to test whether blocking a media VK in a hidden WH_KEYBOARD_LL probe
prevents the appcommand from reaching the foreground application.

Run it, click its window once, then run probe_media.py --block (hidden) and
send a media key.  The sink logs any WM_APPCOMMAND that still gets through.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import threading
import time
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_APPCOMMAND = 0x0319
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
SW_SHOW = 5
COLOR_WINDOW = 5
IDC_ARROW = 32512

NAMES = {
    0x08: "VOLUME_MUTE",
    0x09: "VOLUME_DOWN",
    0x0A: "VOLUME_UP",
    0x0B: "MEDIA_NEXT",
    0x0C: "MEDIA_PREV",
    0x0D: "MEDIA_STOP",
    0x0E: "MEDIA_PLAY_PAUSE",
}

LRESULT = ctypes.c_ssize_t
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
user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wt.HANDLE
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.SetFocus.argtypes = [wt.HWND]
user32.SetFocus.restype = wt.HWND
user32.GetForegroundWindow.restype = wt.HWND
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


class Sink:
    def __init__(
        self,
        probe_block: bool = False,
        probe_duration: float = 0.0,
    ) -> None:
        self.hwnd = wt.HWND()
        self.proc = WNDPROC(self.wndproc)
        self.start = time.perf_counter()
        self.count = 0
        self.probe_block = probe_block
        self.probe_duration = probe_duration
        self.probe: subprocess.Popen[str] | None = None

    def log(self, msg: str) -> None:
        t = time.perf_counter() - self.start
        print(f"{t:8.3f}  {msg}", flush=True)

    def wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_APPCOMMAND:
            cmd = (int(lparam) >> 16) & 0x0FFF
            self.count += 1
            self.log(
                f"APPCOMMAND cmd=0x{cmd:02X} {NAMES.get(cmd, '?')} "
                f"count={self.count}"
            )
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _probe_reader(self, pipe) -> None:
        try:
            for line in pipe:
                print(f"[probe] {line.rstrip()}", flush=True)
        finally:
            pipe.close()

    def _start_probe(self, duration: float) -> None:
        probe = Path(__file__).with_name("probe_media.py")
        cmd = [sys.executable, str(probe), "--block"]
        if duration:
            cmd.extend(["--duration", f"{duration:g}"])
        flags = 0x08000000  # CREATE_NO_WINDOW: do not steal foreground focus
        self.probe = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            creationflags=flags,
        )
        self.log(f"probe started pid={self.probe.pid} (hidden, blocking)")
        if self.probe.stdout is not None:
            threading.Thread(
                target=self._probe_reader,
                args=(self.probe.stdout,),
                daemon=True,
            ).start()

    def _stop_probe(self) -> None:
        if self.probe is None:
            return
        if self.probe.poll() is None:
            self.probe.terminate()
        try:
            self.probe.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.probe.kill()
            self.probe.wait(timeout=3)
        self.probe = None

    def run(self, duration: float) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self.proc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.hbrBackground = ctypes.c_void_p(COLOR_WINDOW + 1)
        wc.lpszClassName = "AppCommandSink"
        if not user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:
                raise OSError(err, "RegisterClassW")
        self.hwnd = user32.CreateWindowExW(
            0, wc.lpszClassName, "APPCOMMAND sink - click me",
            WS_OVERLAPPEDWINDOW | WS_VISIBLE,
            160, 160, 520, 220, None, None, hinst, None,
        )
        if not self.hwnd:
            raise OSError(ctypes.get_last_error(), "CreateWindowExW")
        user32.ShowWindow(self.hwnd, SW_SHOW)
        user32.SetForegroundWindow(self.hwnd)
        user32.SetFocus(self.hwnd)
        self.log(
            f"window=0x{int(self.hwnd):X} "
            f"foreground=0x{int(user32.GetForegroundWindow()):X}"
        )
        if self.probe_block:
            self._start_probe(self.probe_duration or duration)

        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            msg = wt.MSG()
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0012:
                    deadline = 0
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.02)
        self._stop_probe()
        user32.DestroyWindow(self.hwnd)
        self.log(f"done count={self.count}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=30.0)
    ap.add_argument(
        "--probe-block", action="store_true",
        help="also launch probe_media.py --block in a hidden process",
    )
    ap.add_argument(
        "--probe-duration", type=float, default=0.0,
        help="probe lifetime; default equals --duration",
    )
    args = ap.parse_args()
    print("Click the sink window once so it is foreground.")
    if args.probe_block:
        print("The hidden probe will block media VKs; watch for APPCOMMAND.")
    else:
        print("No probe is running; this is a control run.")
    print("Send a media key; the sink logs only APPCOMMANDs that still arrive.")
    Sink(args.probe_block, args.probe_duration).run(args.duration)


if __name__ == "__main__":
    main()
