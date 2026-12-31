# -*- coding: utf-8 -*-
"""Windows 小工具:找候选窗、找光标、不抢焦点的窗口。"""
import ctypes
import os
import time
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

for fn, res, args in (
        ("GetForegroundWindow", w.HWND, []),
        ("SetForegroundWindow", w.BOOL, [w.HWND]),
        ("FindWindowW", w.HWND, [w.LPCWSTR, w.LPCWSTR]),
        ("ShowWindow", w.BOOL, [w.HWND, ctypes.c_int]),
        ("GetWindowLongPtrW", ctypes.c_ssize_t, [w.HWND, ctypes.c_int]),
        ("SetWindowLongPtrW", ctypes.c_ssize_t,
         [w.HWND, ctypes.c_int, ctypes.c_ssize_t]),
        ("SetWindowPos", w.BOOL, [w.HWND, w.HWND] + [ctypes.c_int] * 4
         + [w.UINT]),
        ("GetAncestor", w.HWND, [w.HWND, w.UINT]),
        ("MonitorFromPoint", w.HANDLE, [w.POINT, w.DWORD]),
        ("GetWindowRect", w.BOOL, [w.HWND, ctypes.POINTER(w.RECT)]),
        ("IsWindowVisible", w.BOOL, [w.HWND]),
        ("GetWindowThreadProcessId", w.DWORD,
         [w.HWND, ctypes.POINTER(w.DWORD)])):
    getattr(user32, fn).restype = res
    getattr(user32, fn).argtypes = args
kernel32.OpenProcess.restype = w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

_names = {}


def exe_name(hwnd):
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    pid = pid.value
    if not pid:
        return ""
    hit = _names.get(pid)
    if hit and time.monotonic() - hit[1] < 30:
        return hit[0]
    name = ""
    h = kernel32.OpenProcess(0x1000, False, pid)
    if h:
        buf, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            name = os.path.basename(buf.value)
        kernel32.CloseHandle(h)
    if len(_names) > 500:
        _names.clear()
    _names[pid] = (name, time.monotonic())
    return name


def foreground():
    hwnd = user32.GetForegroundWindow()
    return hwnd or 0, exe_name(hwnd) if hwnd else ""


def candidate_rect():
    """小狼毫候选窗的位置;没显示时返回 None。"""
    found = []

    @ENUM
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) \
                and exe_name(hwnd).lower() == "weaselserver.exe":
            r = w.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            cloaked = w.DWORD()
            dwmapi.DwmGetWindowAttribute(w.HWND(hwnd), 14,
                                         ctypes.byref(cloaked), 4)
            if (not cloaked.value and r.right - r.left > 60
                    and r.bottom - r.top > 30):
                found.append((r.left, r.top, r.right, r.bottom))
        return True
    user32.EnumWindows(cb, 0)
    return max(found, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]),
               default=None)


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD),
                ("hwndActive", w.HWND), ("hwndFocus", w.HWND),
                ("hwndCapture", w.HWND), ("hwndMenuOwner", w.HWND),
                ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND),
                ("rcCaret", w.RECT)]


def caret_rect():
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)) \
            or not info.hwndCaret:
        return None
    pts = [w.POINT(info.rcCaret.left, info.rcCaret.top),
           w.POINT(info.rcCaret.right, info.rcCaret.bottom)]
    for p in pts:
        user32.ClientToScreen(w.HWND(info.hwndCaret), ctypes.byref(p))
    return pts[0].x, pts[0].y, pts[1].x, pts[1].y


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT),
                ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


def work_area(x, y):
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    mon = user32.MonitorFromPoint(w.POINT(int(x), int(y)), 2)
    user32.GetMonitorInfoW(w.HANDLE(mon), ctypes.byref(mi))
    r = mi.rcWork
    return r.left, r.top, r.right, r.bottom


def place_beside(anchor, size, area, gap=6):
    """卡片放在候选窗下方;放不下就放上方,再不行放右边或左边。"""
    ax1, ay1, ax2, ay2 = anchor
    cw, ch = size
    left, top, right, bottom = area
    x = max(left + gap, min(ax1, right - cw - gap))
    if ay2 + gap + ch <= bottom:
        return x, ay2 + gap
    if ay1 - gap - ch >= top:
        return x, ay1 - gap - ch
    y = max(top, bottom - ch - gap)
    if ax2 + gap + cw <= right:
        return ax2 + gap, y
    return max(left, ax1 - gap - cw), y


GWL_EXSTYLE = -20
WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW = 0x08000000, 0x80
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 1, 2, 0x10
SWP_SHOW, SWP_HIDE, SWP_NOZORDER = 0x40, 0x80, 4
HWND_TOPMOST = w.HWND(-1)


def make_floating(hwnd, dark):
    """不进任务栏、点它也不抢走输入框焦点,并用系统圆角和阴影。"""
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE
                             | WS_EX_TOOLWINDOW)
    # 置顶只能靠 SetWindowPos;直接改样式位会让系统误以为已经置顶
    for attr, val in ((33, 2), (20, 1 if dark else 0)):
        v = ctypes.c_int(val)
        dwmapi.DwmSetWindowAttribute(w.HWND(hwnd), attr, ctypes.byref(v), 4)


def show_at(hwnd, x, y):
    user32.SetWindowPos(hwnd, HWND_TOPMOST, int(x), int(y), 0, 0,
                        SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOW)


def hide(hwnd):
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE
                        | SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDE)


def dark_mode():
    import winreg
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows"
                r"\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False
