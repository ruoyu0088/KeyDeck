"""Probe: can a write-only HID handle read input reports via IOCTL_HID_READ_REPORT?

Windows denied GENERIC_READ on the keyboard HID interfaces, but GENERIC_WRITE
succeeded.  IOCTL_HID_READ_REPORT uses FILE_ANY_ACCESS, so it might still work.

Run for ~8 seconds and press keys on K1 and K2.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
from ctypes import POINTER, byref, sizeof, wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
hid = ctypes.WinDLL("hid", use_last_error=True)

GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = wt.HANDLE(-1).value
IOCTL_HID_READ_REPORT = 0x000B000B  # HID_CTL_CODE(2)
IOCTL_HID_GET_INPUT_REPORT = 0x000B0007  # HID_CTL_CODE(1)

K1 = (
    r"\\?\HID#{00001124-0000-1000-8000-00805f9b34fb}_VID&000205ac_PID&0255&Col01"
    r"#8&2f4084ff&3&0000#{884b96c3-56ef-11d1-bc8c-00a0c91405dd}"
)
K2 = (
    r"\\?\HID#VID_4842&PID_0001&MI_02&Col01#7&7b55c4f&0&0000"
    r"#{884b96c3-56ef-11d1-bc8c-00a0c91405dd}"
)

kernel32.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE,
]
kernel32.CreateFileW.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.CancelIoEx.argtypes = [wt.HANDLE, ctypes.c_void_p]
kernel32.CancelIoEx.restype = wt.BOOL
kernel32.DeviceIoControl.argtypes = [
    wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, wt.LPVOID, wt.DWORD,
    POINTER(wt.DWORD), ctypes.c_void_p,
]
kernel32.DeviceIoControl.restype = wt.BOOL
hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, POINTER(ctypes.c_void_p)]
hid.HidD_GetPreparsedData.restype = wt.BOOLEAN
hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid.HidD_FreePreparsedData.restype = wt.BOOLEAN
hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
hid.HidP_GetCaps.restype = ctypes.c_long


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("NumberLinkCollectionNodes", wt.USHORT),
        ("NumberInputButtonCaps", wt.USHORT),
        ("NumberInputValueCaps", wt.USHORT),
        ("NumberInputDataIndices", wt.USHORT),
        ("NumberOutputButtonCaps", wt.USHORT),
        ("NumberOutputValueCaps", wt.USHORT),
        ("NumberOutputDataIndices", wt.USHORT),
        ("NumberFeatureButtonCaps", wt.USHORT),
        ("NumberFeatureValueCaps", wt.USHORT),
        ("NumberFeatureDataIndices", wt.USHORT),
    ]


def open_dev(path: str):
    h = kernel32.CreateFileW(
        path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
        None, OPEN_EXISTING, 0, None,
    )
    if h == INVALID_HANDLE_VALUE:
        print(f"open failed err={ctypes.get_last_error()}", flush=True)
        return None
    pp = ctypes.c_void_p()
    if not hid.HidD_GetPreparsedData(h, byref(pp)):
        print(f"HidD_GetPreparsedData failed err={ctypes.get_last_error()}", flush=True)
        kernel32.CloseHandle(h)
        return None
    caps = HIDP_CAPS()
    status = hid.HidP_GetCaps(pp, byref(caps))
    print(
        f"caps status=0x{status:X} usage={caps.UsagePage}:{caps.Usage} "
        f"in={caps.InputReportByteLength} out={caps.OutputReportByteLength}",
        flush=True,
    )
    return h, pp, caps


def reader(name: str, h, caps):
    buf = ctypes.create_string_buffer(caps.InputReportByteLength)
    returned = wt.DWORD(0)
    print(f"{name}: reader thread start, len={caps.InputReportByteLength}", flush=True)
    ok = kernel32.DeviceIoControl(
        h, IOCTL_HID_READ_REPORT, None, 0, buf, caps.InputReportByteLength,
        byref(returned), None,
    )
    err = ctypes.get_last_error()
    print(f"{name}: IOCTL_HID_READ_REPORT -> {bool(ok)} err={err} returned={returned.value}", flush=True)
    if ok and returned.value:
        print(f"{name}: {buf.raw[:returned.value].hex(' ')}", flush=True)


def main() -> None:
    for name, path in (("K1", K1), ("K2", K2)):
        print(f"--- {name} ---", flush=True)
        got = open_dev(path)
        if not got:
            continue
        h, pp, caps = got
        t = threading.Thread(target=reader, args=(name, h, caps), daemon=True)
        t.start()
    time.sleep(8)
    print("done", flush=True)


if __name__ == "__main__":
    main()
