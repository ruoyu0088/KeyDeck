"""List every Raw Input device, including HID consumer-control collections."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)

RIDI_DEVICENAME = 0x20000007
RIDI_DEVICEINFO = 0x2000000B


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [("hDevice", wt.HANDLE), ("dwType", wt.DWORD)]


class RID_DEVICE_INFO_HID(ctypes.Structure):
    _fields_ = [
        ("dwVendorId", wt.DWORD),
        ("dwProductId", wt.DWORD),
        ("dwVersionNumber", wt.DWORD),
        ("usUsagePage", wt.USHORT),
        ("usUsage", wt.USHORT),
    ]


class RID_DEVICE_INFO_KEYBOARD(ctypes.Structure):
    _fields_ = [
        ("dwType", wt.DWORD),
        ("dwSubType", wt.DWORD),
        ("dwKeyboardMode", wt.DWORD),
        ("dwNumberOfFunctionKeys", wt.DWORD),
        ("dwNumberOfIndicators", wt.DWORD),
        ("dwNumberOfKeysTotal", wt.DWORD),
    ]


class RID_DEVICE_INFO(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [
            ("hid", RID_DEVICE_INFO_HID),
            ("keyboard", RID_DEVICE_INFO_KEYBOARD),
        ]

    _fields_ = [("cbSize", wt.DWORD), ("dwType", wt.DWORD), ("u", _U)]


user32.GetRawInputDeviceList.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICELIST), ctypes.POINTER(wt.UINT), wt.UINT
]
user32.GetRawInputDeviceList.restype = wt.UINT
user32.GetRawInputDeviceInfoW.argtypes = [
    wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT)
]
user32.GetRawInputDeviceInfoW.restype = wt.UINT


def name_of(h: int) -> str:
    size = wt.UINT(0)
    user32.GetRawInputDeviceInfoW(h, RIDI_DEVICENAME, None, ctypes.byref(size))
    if not size.value:
        return "?"
    buf = ctypes.create_unicode_buffer(size.value + 1)
    got = user32.GetRawInputDeviceInfoW(
        h, RIDI_DEVICENAME, buf, ctypes.byref(size)
    )
    return buf.value if got not in (0, 0xFFFFFFFF) else "?"


def info_of(h: int):
    info = RID_DEVICE_INFO()
    info.cbSize = ctypes.sizeof(RID_DEVICE_INFO)
    size = wt.UINT(ctypes.sizeof(RID_DEVICE_INFO))
    got = user32.GetRawInputDeviceInfoW(
        h, RIDI_DEVICEINFO, ctypes.byref(info), ctypes.byref(size)
    )
    if got in (0, 0xFFFFFFFF):
        return None
    if info.dwType != 2:  # RIM_TYPEHID
        return (info.dwType, None, None)
    hid = info.u.hid
    return (
        info.dwType,
        (hid.dwVendorId, hid.dwProductId),
        (hid.usUsagePage, hid.usUsage),
    )


def main() -> None:
    count = wt.UINT(0)
    if user32.GetRawInputDeviceList(
        None, ctypes.byref(count), ctypes.sizeof(RAWINPUTDEVICELIST)
    ) == 0xFFFFFFFF:
        print("GetRawInputDeviceList failed", ctypes.get_last_error())
        return
    arr = (RAWINPUTDEVICELIST * count.value)()
    if user32.GetRawInputDeviceList(
        arr, ctypes.byref(count), ctypes.sizeof(RAWINPUTDEVICELIST)
    ) == 0xFFFFFFFF:
        print("GetRawInputDeviceList failed", ctypes.get_last_error())
        return
    print(f"{count.value} devices")
    for i in range(count.value):
        h = int(arr[i].hDevice or 0)
        if not h:
            continue
        name = name_of(h)
        info = info_of(h)
        print(f"\nhandle=0x{h:08X} type={arr[i].dwType}")
        print(f"  {name}")
        print(f"  info={info}")


if __name__ == "__main__":
    main()
