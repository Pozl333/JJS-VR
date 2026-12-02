"""Нода Windows API: hotkeys, курсор Roblox, приоритет процесса, acrylic-эффект."""

import ctypes
import sys

from .math3d import clamp

user32 = ctypes.windll.user32


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long), ("top", ctypes.c_long),
        ("right", ctypes.c_long), ("bottom", ctypes.c_long),
    ]


class MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int),
    ]


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint32), ("AnimationId", ctypes.c_int),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int), ("Data", ctypes.POINTER(ACCENT_POLICY)),
        ("SizeOfData", ctypes.c_size_t),
    ]


def enable_native_acrylic_glass(hwnd: int):
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(-1, -1, -1, -1)))
        ac = ACCENT_POLICY(4, 2, 0xAA221812, 0)
        data = WINDOWCOMPOSITIONATTRIBDATA(19, ctypes.pointer(ac), ctypes.sizeof(ac))
        user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
    except Exception:
        pass


def lower_process_priority():
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    except Exception:
        pass


def key_down(vk: int) -> bool:
    return (user32.GetAsyncKeyState(vk) & 0x8000) != 0


def get_mouse_in_roblox_window():
    pt = POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    hwnd = user32.FindWindowW(None, "Roblox") or user32.GetForegroundWindow()
    rc = RECT()
    if hwnd and user32.GetClientRect(hwnd, ctypes.byref(rc)) and rc.right > 200 and rc.bottom > 200:
        tl = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(tl))
        cx, cy, sc = tl.x + rc.right * 0.5, tl.y + rc.bottom * 0.5, max(rc.bottom * 0.5, 120.0)
        return clamp((pt.x - cx) / sc, -1.4, 1.4), clamp((cy - pt.y) / sc, -1.2, 1.2)
    sw, sh = max(user32.GetSystemMetrics(0), 1), max(user32.GetSystemMetrics(1), 1)
    return clamp((pt.x - sw * 0.5) / (sh * 0.5), -1.4, 1.4), clamp((sh * 0.5 - pt.y) / (sh * 0.5), -1.2, 1.2)


def open_windows_firewall(ports: tuple[int, ...]) -> bool:
    p_str = ",".join(str(p) for p in ports)
    args = (
        f'/c netsh advfirewall firewall delete rule name="JJS_VR_PhoneCam" >nul 2>&1 & '
        f'netsh advfirewall firewall add rule name="JJS_VR_PhoneCam" dir=in action=allow protocol=TCP localport={p_str} profile=any & '
        f'netsh advfirewall firewall delete rule name="JJS_VR_Python" >nul 2>&1 & '
        f'netsh advfirewall firewall add rule name="JJS_VR_Python" dir=in action=allow program="{sys.executable}" profile=any'
    )
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", args, None, 0)
    return rc > 32