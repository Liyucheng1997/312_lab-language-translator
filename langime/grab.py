# -*- coding: utf-8 -*-
"""选中文字 + 快捷键查词(沿用旧版的做法)。"""
import ctypes
import ctypes.wintypes
import threading
import time

user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32")
P = ctypes.c_void_p
user32.OpenClipboard.argtypes = [P]
user32.GetClipboardData.restype = P
user32.SetClipboardData.restype = P
user32.SetClipboardData.argtypes = [ctypes.c_uint, P]
kernel32.GlobalLock.restype = P
kernel32.GlobalLock.argtypes = [P]
kernel32.GlobalUnlock.argtypes = [P]
kernel32.GlobalAlloc.restype = P
kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
CF_UNICODETEXT = 13


def _open():
    for _ in range(8):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def clip_get():
    if not _open():
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        p = kernel32.GlobalLock(h) if h else None
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def clip_set(text):
    if not _open():
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\0\0"
        h = kernel32.GlobalAlloc(2, len(data))
        ctypes.memmove(kernel32.GlobalLock(h), data, len(data))
        kernel32.GlobalUnlock(h)
        user32.SetClipboardData(CF_UNICODETEXT, h)
        return True
    finally:
        user32.CloseClipboard()


def selection():
    """模拟 Ctrl+C 取选中的文字,再把剪贴板还原。"""
    def key(vk, up=False):
        user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0),
                           2 if up else 0, 0)

    old, seq = clip_get(), user32.GetClipboardSequenceNumber()
    # 只松开真正按着的修饰键:凭空发 Alt 抬起会激活应用菜单
    for vk in (0x12, 0x10, 0x5B, 0x5C):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            key(vk, True)
    time.sleep(0.03)
    key(0x11)
    key(0x43)
    time.sleep(0.03)
    key(0x43, True)
    key(0x11, True)
    for _ in range(24):
        time.sleep(0.025)
        if user32.GetClipboardSequenceNumber() != seq:
            time.sleep(0.05)
            new = clip_get()
            if old is not None and new != old:
                time.sleep(0.2)
                clip_set(old)
            return new.strip() if new else None
    return None


def vk_of(key):
    if len(key) > 1 and key[0] == "F" and key[1:].isdigit():
        return 0x6F + int(key[1:])
    return ord(key.upper()[0])


def hotkey_label(hk):
    return "+".join([n for n, k in (("Ctrl", "ctrl"), ("Alt", "alt"),
                                    ("Shift", "shift")) if hk.get(k)]
                    + [hk.get("key", "F9")])


class Hotkey(threading.Thread):
    def __init__(self, hk, on_text, on_status):
        super().__init__(daemon=True)
        self.hk, self.on_text, self.on_status = hk, on_text, on_status
        self.dirty = True

    def change(self, hk):
        self.hk, self.dirty = hk, True

    def run(self):
        msg, on = ctypes.wintypes.MSG(), False
        while True:
            if self.dirty:
                self.dirty = False
                if on:
                    user32.UnregisterHotKey(None, 1)
                hk = self.hk
                mods = (0x4000 | (1 if hk.get("alt") else 0)
                        | (2 if hk.get("ctrl") else 0)
                        | (4 if hk.get("shift") else 0))
                on = bool(user32.RegisterHotKey(None, 1, mods,
                                                vk_of(hk["key"])))
                self.on_status(on)
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0312:
                    self.on_text(selection())
            time.sleep(0.03)
