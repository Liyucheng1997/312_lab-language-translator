# -*- coding: utf-8 -*-
"""
语言学习输入法 —— 选词即学外语

在任何软件里选中文字,按快捷键(默认 F9):
  · 选中中文句子  → 翻译成目标外语,并朗读
  · 选中外语句子  → 翻译成中文帮你理解,并朗读原句
  · 选中单个单词  → 显示详细释义 + 音标 + 发音

原理: 快捷键触发时模拟 Ctrl+C 获取选中文字(随后恢复原剪贴板),
调用免费翻译/词典/语音接口,结果显示在圆角悬浮窗中。
"""

import os
import re
import sys
import json
import html
import time
import queue
import ctypes
import ctypes.wintypes
import tempfile
import threading
import datetime
import traceback
import faulthandler
import tkinter as tk
from tkinter import ttk, messagebox

import requests
import pystray
from PIL import Image, ImageDraw, ImageFont

# 打包成 exe 后 __file__ 在临时解压目录,配置/历史必须放在 exe 旁边
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
HISTORY_PATH = os.path.join(APP_DIR, "history.tsv")
LOG_PATH = os.path.join(APP_DIR, "error.log")
TTS_PATH = os.path.join(tempfile.gettempdir(), "lang_ime_tts.mp3")

LANGUAGES = [
    ("英语", "en"),
    ("意大利语", "it"),
    ("日语", "ja"),
    ("法语", "fr"),
    ("德语", "de"),
    ("西班牙语", "es"),
    ("韩语", "ko"),
    ("俄语", "ru"),
    ("葡萄牙语", "pt"),
    ("泰语", "th"),
]
LANG_NAME = {code: name for name, code in LANGUAGES}

DEFAULT_CONFIG = {
    "target_lang": "en",
    "hotkey": {"ctrl": False, "alt": False, "shift": False, "key": "F9"},
    "auto_speak": True,
    "close_to_tray": False,     # ✕ 按钮: False=退出, True=最小化到托盘
    "window_x": None,
    "window_y": None,
}

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}

CJK_RE = re.compile(r"[一-鿿]")
WORD_RE = re.compile(r"[A-Za-zÀ-ÿĀ-žА-яЁё぀-ヿー가-힣'’\-]+")

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
winmm = ctypes.windll.winmm

# 64 位下句柄/指针默认被 ctypes 当作 32 位 int 截断,必须显式声明
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [ctypes.wintypes.UINT, ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = [ctypes.wintypes.UINT, ctypes.c_size_t]

KEY_CHOICES = ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9",
               "F10", "F11", "F12"] + list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") \
              + list("0123456789")


def vk_of(key):
    if key.startswith("F") and key[1:].isdigit():
        return 0x6F + int(key[1:])          # F1 = 0x70
    return ord(key.upper())


def hotkey_label(hk):
    parts = []
    if hk.get("ctrl"):
        parts.append("Ctrl")
    if hk.get("alt"):
        parts.append("Alt")
    if hk.get("shift"):
        parts.append("Shift")
    parts.append(hk.get("key", "F9"))
    return "+".join(parts)


# ---------------------------------------------------------------- 配置

def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    hk = dict(DEFAULT_CONFIG["hotkey"])
    hk.update(cfg.get("hotkey") or {})
    cfg["hotkey"] = hk
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------- 剪贴板

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def clip_get_text():
    for _ in range(5):
        if user32.OpenClipboard(0):
            break
        time.sleep(0.02)
    else:
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = kernel32.GlobalLock(ctypes.c_void_p(h))
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(ctypes.c_void_p(h))
    except Exception:
        return None
    finally:
        user32.CloseClipboard()


def clip_set_text(text):
    for _ in range(5):
        if user32.OpenClipboard(0):
            break
        time.sleep(0.02)
    else:
        return
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        p = kernel32.GlobalLock(ctypes.c_void_p(h))
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(ctypes.c_void_p(h))
        user32.SetClipboardData(CF_UNICODETEXT, h)
    except Exception:
        pass
    finally:
        user32.CloseClipboard()


def double_click_at_cursor():
    """在鼠标当前位置模拟双击(用于选中单词)。"""
    MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
    for _ in range(2):
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.02)


def grab_selection():
    """模拟 Ctrl+C 抓取当前选中文字,随后恢复原剪贴板。"""
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL, VK_MENU, VK_SHIFT = 0x11, 0x12, 0x10
    VK_LWIN, VK_RWIN = 0x5B, 0x5C

    old = clip_get_text()
    seq0 = user32.GetClipboardSequenceNumber()

    def key(vk, up=False):
        sc = user32.MapVirtualKeyW(vk, 0)
        user32.keybd_event(vk, sc, KEYEVENTF_KEYUP if up else 0, 0)

    # 只松开真正被按住的修饰键 —— 凭空发 Alt 抬起会激活应用菜单,吞掉 Ctrl+C
    released = False
    for vk in (VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN):
        if user32.GetAsyncKeyState(vk) & 0x8000:
            key(vk, up=True)
            released = True
    if released:
        time.sleep(0.03)
    key(VK_CONTROL)
    time.sleep(0.02)
    key(ord("C"))
    time.sleep(0.02)
    key(ord("C"), up=True)
    time.sleep(0.02)
    key(VK_CONTROL, up=True)

    new = None
    seq_changed = False
    for _ in range(24):                       # 最多等 600ms
        time.sleep(0.025)
        if user32.GetClipboardSequenceNumber() != seq0:
            seq_changed = True
            time.sleep(0.05)                  # 等应用写完剪贴板
            new = clip_get_text()
            break
    if seq_changed and not new:
        return None                           # 复制到了非文本内容
    if new and old is not None and new != old:
        def _restore(prev=old):
            time.sleep(0.35)
            clip_set_text(prev)
        threading.Thread(target=_restore, daemon=True).start()
    return new.strip() if new else None


# ---------------------------------------------------------------- 翻译 / 词典 / 语音

class Translator:
    def __init__(self):
        self.cache = {}

    def translate(self, text, target, source="auto"):
        key = (text, target, source)
        if key in self.cache:
            return self.cache[key]
        result = self._google(text, target, source)
        if not result and CJK_RE.search(text):
            result = self._mymemory(text, target)
        if result:
            if len(self.cache) > 500:
                self.cache.clear()
            self.cache[key] = result
        return result

    def _google(self, text, target, source="auto"):
        try:
            r = requests.get(
                "https://translate.google.com/m",
                params={"sl": source, "tl": target, "q": text},
                headers=UA, timeout=8)
            m = re.search(r'class="result-container">(.*?)</div>', r.text)
            if m:
                return html.unescape(m.group(1))
        except Exception:
            pass
        return None

    def _mymemory(self, text, target):
        try:
            r = requests.get(
                "https://api.mymemory.translated.net/get",
                params={"q": text, "langpair": "zh-CN|" + target},
                headers=UA, timeout=8)
            t = r.json().get("responseData", {}).get("translatedText")
            if t and "MYMEMORY WARNING" not in t:
                return t
        except Exception:
            pass
        return None


TAG_RE = re.compile(r"<[^>]+>")
YOUDAO_BLOCKS = {"en": "ec", "fr": "fc", "ja": "jc", "ko": "kc"}


def dict_lookup(word, lang):
    """查词典,返回 (音标, 释义列表, 例句列表)。
    英/法/日/韩 → 有道词典(中文释义+双语例句);其余 → 维基词典。"""
    if lang in YOUDAO_BLOCKS:
        return _youdao_lookup(word, lang)
    return _wiktionary_lookup(word, lang)


def _youdao_lookup(word, lang):
    phonetic, defs, examples = None, [], []
    try:
        params = {"q": word}
        if lang != "en":
            params["le"] = lang
        r = requests.get("https://dict.youdao.com/jsonapi",
                         params=params, headers=UA, timeout=6)
        d = r.json()
        try:
            w0 = d[YOUDAO_BLOCKS[lang]]["word"][0]
            ph = []
            if w0.get("usphone"):
                ph.append("美 /{}/".format(w0["usphone"]))
            if w0.get("ukphone"):
                ph.append("英 /{}/".format(w0["ukphone"]))
            if w0.get("phone"):
                ph.append("/{}/".format(w0["phone"]))
            if not ph:                     # 日语等: 用假名读音
                try:
                    rp = w0["return-phrase"]["l"]["i"]
                    rp = rp if isinstance(rp, str) else rp[0]
                    if rp and rp != word:
                        ph.append(rp)
                except Exception:
                    pass
            phonetic = " ".join(ph) or None
            for tr in w0.get("trs", []):
                try:
                    senses = []
                    for t in tr.get("tr", []):
                        try:
                            senses.append(t["l"]["i"][0])
                        except Exception:
                            pass
                    line = "；".join(senses)
                    if line:
                        defs.append(
                            (tr.get("pos", "") + " " + line).strip())
                except Exception:
                    pass
            defs = defs[:5]
        except Exception:
            pass
        try:
            for sp in d["blng_sents_part"]["sentence-pair"][:2]:
                s, t = sp.get("sentence"), sp.get("sentence-translation")
                if s and t:
                    examples.append("例: {}\n     {}".format(
                        TAG_RE.sub("", s), TAG_RE.sub("", t)))
        except Exception:
            pass
    except Exception:
        pass
    return phonetic, defs, examples


def _wiktionary_lookup(word, lang):
    phonetic, defs, examples = None, [], []
    try:
        for w in ([word] if word == word.lower()
                  else [word, word.lower()]):
            r = requests.get(
                "https://en.wiktionary.org/api/rest_v1/page/definition/"
                + requests.utils.quote(w), headers=UA, timeout=8)
            if r.status_code != 200:
                continue
            groups = r.json().get(lang, [])
            if not groups:
                continue
            for grp in groups[:3]:
                pos = grp.get("partOfSpeech", "")
                for df in grp.get("definitions", [])[:3]:
                    txt = TAG_RE.sub("", df.get("definition", "")).strip()
                    if txt and len(defs) < 5:
                        defs.append("{}. {}".format(pos, txt)
                                    if pos else txt)
                    if len(examples) < 2:
                        for ex in (df.get("parsedExamples") or [])[:1]:
                            et = TAG_RE.sub(
                                "", ex.get("example", "")).strip()
                            if et:
                                examples.append("例: " + et)
            break
    except Exception:
        pass
    return phonetic, defs, examples


def _tts_chunks(text, limit=180):
    """长文本按句读切成 ≤limit 的片段(Google TTS 单次有长度上限)。"""
    parts = re.split(r"(?<=[。！？!?；;.\n])", text)
    chunks, cur = [], ""
    for p in parts:
        if len(cur) + len(p) <= limit:
            cur += p
        else:
            if cur:
                chunks.append(cur)
            while len(p) > limit:
                chunks.append(p[:limit])
                p = p[limit:]
            cur = p
    if cur:
        chunks.append(cur)
    return [c for c in chunks if c.strip()][:10]


def tts_fetch(text, lang):
    """Google TTS 分段取 mp3 并拼接,返回音频字节;失败返回 None。
    只下载,不播放 —— 播放必须在主线程(MCI 需要消息循环)。"""
    try:
        audio = b""
        for chunk in _tts_chunks(text):
            r = requests.get(
                "https://translate.google.com/translate_tts",
                params={"ie": "UTF-8", "q": chunk, "tl": lang,
                        "client": "tw-ob"},
                headers=UA, timeout=8)
            if r.status_code != 200 or not r.content:
                return None
            audio += r.content
        return audio or None
    except Exception:
        return None


def mci_mode():
    """当前语音播放状态: 'playing' / 'paused' / 'stopped' / ''(未打开)"""
    try:
        buf = ctypes.create_unicode_buffer(32)
        winmm.mciSendStringW("status ime_tts mode", buf, 32, None)
        return buf.value
    except Exception:
        return ""


def is_single_word(t):
    if len(t) > 40 or re.search(r"\s", t):
        return False
    if CJK_RE.search(t):
        return len(t) <= 4 and re.fullmatch(r"[一-鿿]+", t) is not None
    return WORD_RE.fullmatch(t) is not None


# ---------------------------------------------------------------- 后台工作线程

class Worker(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.translator = Translator()

    def run(self):
        while True:
            kind, payload = self.app.job_queue.get()
            try:
                if kind == "lookup":
                    self._lookup(payload)
                elif kind == "word_inline":
                    word, word_lang = payload
                    self._lookup_word(word,
                                      self.app.config["target_lang"],
                                      inline=True, word_lang=word_lang)
                elif kind == "speak":
                    text, lang = payload
                    audio = tts_fetch(text, lang)
                    if audio:
                        self.app.ui_queue.put(("play", audio))
                    else:
                        self.app.ui_queue.put(("error", "朗读失败,请检查网络"))
            except Exception:
                self.app.ui_queue.put(("error", "出错了,请重试"))

    def _lookup(self, text):
        target = self.app.config["target_lang"]
        self.app.ui_queue.put(("busy", text))
        if is_single_word(text):
            self._lookup_word(text, target)
        else:
            self._lookup_sentence(text, target)

    def _lookup_sentence(self, text, target):
        if CJK_RE.search(text):          # 中文 → 外语,朗读译文
            dst = self.translator.translate(text, target, source="zh-CN")
            speak_text = dst
            dst_lang = target            # 译文是目标外语
        else:                            # 外语 → 中文,朗读原句
            dst = self.translator.translate(text, "zh-CN")
            speak_text = text
            dst_lang = "zh-CN"           # 译文是中文
        if not dst:
            self.app.ui_queue.put(("error", "翻译失败,请检查网络"))
            return
        data = {"src": text, "dst": dst, "detail": "",
                "speak_text": speak_text, "speak_lang": target,
                "dst_lang": dst_lang}
        self.app.ui_queue.put(("result", data))
        self._log_history(target, text, dst, kind="句")
        if self.app.config.get("auto_speak"):
            audio = tts_fetch(speak_text, target)
            if audio:
                self.app.ui_queue.put(("play", audio))

    def _lookup_word(self, word, target, inline=False, word_lang=None):
        details = []
        speak_lang = target
        if CJK_RE.search(word):          # 中文词 → 外语词,朗读译词
            dst = self.translator.translate(word, target, source="zh-CN")
            speak_text = dst
            if target != "en":
                en = self.translator.translate(word, "en", source="zh-CN")
                if en and dst and en.lower() != dst.lower():
                    details.append("英语: " + en)
            back = self.translator.translate(dst, "zh-CN",
                                             source=target) if dst else None
            if back and back != word:
                details.append("回译: " + back)
        else:
            # 外语词: 用它所属的语言查(点击译文时=译文语言,F9=目标语言)
            lang = word_lang or target
            speak_lang = lang
            dst = self.translator.translate(word, "zh-CN", source=lang)
            speak_text = word
            phonetic, defs, examples = dict_lookup(word, lang)
            if phonetic:
                details.append(phonetic)
            details.extend(defs)
            if lang != "en":
                en = self.translator.translate(word, "en", source=lang)
                if en and en.lower() != word.lower():
                    details.append("英语: " + en)
            details.extend(examples)
        if not dst:
            self.app.ui_queue.put(("error", "查询失败,请检查网络"))
            return
        if inline:
            # 独立小悬浮框显示,不动句子翻译
            data = {"title": "{}  →  {}".format(word, dst),
                    "body": "\n".join(details),
                    "speak_text": speak_text, "speak_lang": speak_lang}
            self.app.ui_queue.put(("word_inline", data))
        else:
            dst_lang = target if CJK_RE.search(word) else "zh-CN"
            data = {"src": word, "dst": dst, "detail": "\n".join(details),
                    "speak_text": speak_text, "speak_lang": speak_lang,
                    "dst_lang": dst_lang}
            self.app.ui_queue.put(("result", data))
        self._log_history(target, word, dst, kind="词")
        if self.app.config.get("auto_speak") and speak_text:
            audio = tts_fetch(speak_text, speak_lang)
            if audio:
                self.app.ui_queue.put(("play", audio))

    @staticmethod
    def _log_history(lang, src, dst, kind="句"):
        try:
            line = "{}\t{}\t{}\t{}\t{}\n".format(
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                lang, kind,
                src.replace("\t", " ").replace("\n", " "),
                dst.replace("\t", " ").replace("\n", " "))
            with open(HISTORY_PATH, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass


# ---------------------------------------------------------------- 快捷键线程

class HotkeyThread(threading.Thread):
    """注册自定义全局快捷键;触发时抓取选中文字并提交任务。"""

    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.reload_flag = True

    def request_reload(self):
        self.reload_flag = True

    def run(self):
        MOD_ALT, MOD_CONTROL, MOD_SHIFT = 0x1, 0x2, 0x4
        WM_HOTKEY, PM_REMOVE = 0x0312, 0x0001
        registered = False
        msg = ctypes.wintypes.MSG()
        while True:
            if self.reload_flag:
                self.reload_flag = False
                if registered:
                    user32.UnregisterHotKey(None, 1)
                    registered = False
                hk = self.app.config["hotkey"]
                mods = ((MOD_CONTROL if hk.get("ctrl") else 0)
                        | (MOD_ALT if hk.get("alt") else 0)
                        | (MOD_SHIFT if hk.get("shift") else 0))
                ok = user32.RegisterHotKey(None, 1, mods,
                                           vk_of(hk.get("key", "F9")))
                registered = bool(ok)
                self.app.ui_queue.put(("hotkey_status", registered))
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0,
                                      PM_REMOVE):
                if msg.message == WM_HOTKEY and msg.wParam == 1:
                    text = grab_selection()
                    if not text:
                        # 没有选中内容 → 在鼠标位置双击选词后再取
                        double_click_at_cursor()
                        time.sleep(0.15)
                        text = grab_selection()
                    if text and len(text) <= 1000:
                        self.app.job_queue.put(("lookup", text))
                    elif text:
                        self.app.ui_queue.put(("error", "选中内容太长了"))
                    else:
                        self.app.ui_queue.put(
                            ("error",
                             "没获取到文字:选中文本,或把鼠标停在单词上再按"))
            time.sleep(0.03)


# ---------------------------------------------------------------- 界面

MAGIC = "#ff00fe"        # 透明色键
CARD = "#ffffff"
TXT = "#1d1d1f"
SUB = "#86868b"
BLUE = "#0071e3"
RED = "#e0443e"
PAGE = "#f5f5f7"
BTN_BG = "#f0f0f3"
BTN_HOVER = "#e2e2e7"

RADIUS = 16
PAD = 8
WIDTH = 380
FONT = "Microsoft YaHei UI"


def make_tray_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, 62, 62], radius=14, fill="#0071e3")
    try:
        f = ImageFont.truetype("msyh.ttc", 34)
    except Exception:
        f = None
    d.text((32, 30), "译", font=f, anchor="mm", fill="white")
    return img


def round_rect(cv, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def flat_button(parent, text, command, fg=TXT, font_size=10, padx=10):
    b = tk.Label(parent, text=text, bg=BTN_BG, fg=fg,
                 font=(FONT, font_size), padx=padx, pady=3, cursor="hand2")
    b.bind("<Button-1>", lambda e: command())
    b.bind("<Enter>", lambda e: b.config(bg=BTN_HOVER))
    b.bind("<Leave>", lambda e: b.config(bg=BTN_BG))
    return b


class App:
    def __init__(self):
        self.config = load_config()
        self.ui_queue = queue.Queue()
        self.job_queue = queue.Queue()
        self.history_win = None
        self.settings_win = None
        self.speak_payload = None
        self.word_popup = None
        self._popup_pos = (200, 200)
        self.dst_lang = None

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True, "-alpha", 0.97)
        self.root.configure(bg=MAGIC)
        try:
            self.root.attributes("-transparentcolor", MAGIC)
        except tk.TclError:
            pass
        self._build_ui()
        self._place_window()

        Worker(self).start()
        self.hotkeys = HotkeyThread(self)
        self.hotkeys.start()
        self._start_tray()
        self.root.after(120, self._poll_queue)

    # ---- 布局

    def _build_ui(self):
        self.canvas = tk.Canvas(self.root, bg=MAGIC, highlightthickness=0,
                                bd=0, width=WIDTH, height=140)
        self.canvas.pack(fill="both", expand=True)
        self.card = tk.Frame(self.canvas, bg=CARD)
        self.canvas.create_window(PAD, PAD, anchor="nw", window=self.card,
                                  width=WIDTH - 2 * PAD)
        self.card.bind("<Configure>", self._on_card_resize)

        # -- 顶栏: 标题 + 语言 + 记录/设置/关闭
        bar = tk.Frame(self.card, bg=CARD)
        bar.pack(fill="x", padx=12, pady=(10, 2))

        self.title_label = tk.Label(bar, text="语言学习", bg=CARD, fg=TXT,
                                    font=(FONT, 11, "bold"))
        self.title_label.pack(side="left")

        flat_button(bar, "✕", self.on_close_btn, fg=RED, padx=8).pack(
            side="right", padx=(6, 0))
        flat_button(bar, "设置", self.show_settings).pack(
            side="right", padx=(6, 0))
        flat_button(bar, "记录", self.show_history).pack(
            side="right", padx=(6, 0))

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Mac.TCombobox", fieldbackground=BTN_BG,
                        background=BTN_BG, foreground=TXT,
                        arrowcolor=SUB, borderwidth=0, relief="flat",
                        selectbackground=BTN_BG, selectforeground=TXT)
        style.map("Mac.TCombobox",
                  fieldbackground=[("readonly", BTN_BG)],
                  selectbackground=[("readonly", BTN_BG)],
                  selectforeground=[("readonly", TXT)])
        self.lang_var = tk.StringVar()
        self.lang_var.set(LANG_NAME.get(self.config["target_lang"], "英语"))
        combo = ttk.Combobox(bar, textvariable=self.lang_var,
                             values=[n for n, _ in LANGUAGES],
                             state="readonly", width=7, font=(FONT, 10),
                             style="Mac.TCombobox")
        combo.pack(side="right", padx=(10, 0))
        combo.bind("<<ComboboxSelected>>", self._on_lang_change)

        self.mute_btn = flat_button(
            bar, "🔊" if self.config.get("auto_speak") else "🔇",
            self.toggle_mute,
            fg=BLUE if self.config.get("auto_speak") else SUB,
            font_size=11, padx=8)
        self.mute_btn.pack(side="right", padx=(8, 0))

        # -- 正文
        body = tk.Frame(self.card, bg=CARD)
        body.pack(fill="both", expand=True, padx=16, pady=(6, 4))
        self.src_label = tk.Label(
            body, text="选中文字按快捷键翻译 · 点击译文单词查详解",
            bg=CARD, fg=SUB, font=(FONT, 10),
            wraplength=WIDTH - 2 * PAD - 32, justify="left", anchor="w")
        self.src_label.pack(fill="x")

        dst_row = tk.Frame(body, bg=CARD)
        dst_row.pack(fill="x", pady=(4, 0))
        self.dst_text = tk.Text(
            dst_row, bg=CARD, fg=TXT, font=(FONT, 13, "bold"),
            wrap="word", bd=0, highlightthickness=0, relief="flat",
            height=2, cursor="hand2", selectbackground="#cfe8ff")
        self.dst_text.pack(side="left", fill="x", expand=True)
        self._set_dst("译文显示在这里")
        self.dst_text.bind("<ButtonRelease-1>", self._on_dst_click)
        self.speak_btn = flat_button(dst_row, "🔊", self.speak_toggle,
                                     fg=BLUE, font_size=12, padx=8)
        self.speak_btn.pack(side="right", anchor="n")
        self._last_mci_mode = ""

        self.detail_label = tk.Label(
            body, text="", bg=CARD, fg=SUB, font=(FONT, 9),
            wraplength=WIDTH - 2 * PAD - 32, justify="left", anchor="w")

        # -- 底栏
        foot = tk.Frame(self.card, bg=CARD)
        foot.pack(fill="x", padx=16, pady=(2, 10))
        self.status = tk.Label(foot, text="", bg=CARD, fg=SUB,
                               font=(FONT, 8), anchor="w")
        self.status.pack(side="left")
        self._set_idle_status()

        # 拖动: 除按钮和译文区(点击查词)外,卡片任何位置都可以拖
        for w in (self.card, bar, self.title_label, body, dst_row, foot,
                  self.src_label, self.detail_label, self.status):
            w.bind("<Button-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)

    def _on_card_resize(self, _e=None):
        w = WIDTH
        h = self.card.winfo_reqheight() + 2 * PAD
        self.canvas.config(width=w, height=h)
        self.canvas.delete("bgrect")
        round_rect(self.canvas, 1, 1, w - 1, h - 1, RADIUS,
                   fill=CARD, outline="#dcdce1", tags="bgrect")
        self.canvas.tag_lower("bgrect")

    def _place_window(self):
        self.root.update_idletasks()
        x, y = self.config.get("window_x"), self.config.get("window_y")
        if x is None or y is None:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            x, y = sw - WIDTH - 30, sh - 260
        self.root.geometry("+{}+{}".format(x, y))

    def _set_idle_status(self):
        label = hotkey_label(self.config["hotkey"])
        self.status.config(
            text="选中文字按 {} 翻译 · 点译文单词查详解".format(label))

    def _set_dst(self, s):
        t = self.dst_text
        t.config(state="normal")
        t.delete("1.0", "end")
        t.insert("1.0", s)
        t.config(state="disabled")
        try:
            self.root.update_idletasks()
            n = t.count("1.0", "end", "displaylines")
            if isinstance(n, tuple):
                n = n[0]
            t.config(height=max(1, int(n)))
        except Exception:
            t.config(height=max(1, min(8, len(s) // 18 + 1)))

    def _on_dst_click(self, e):
        t = self.dst_text
        try:
            if t.tag_ranges("sel"):
                return          # 用户在拖选文字,不当作点击查词
        except Exception:
            pass
        try:
            idx = t.index("@{},{}".format(e.x, e.y))
            word = t.get(idx + " wordstart", idx + " wordend").strip()
        except Exception:
            return
        if CJK_RE.search(word) and len(word) > 4:
            word = t.get(idx, idx + " +1c").strip()   # 中文长串取单字
        word = word.strip("'’-–—.,;:!?()[]\"")
        if (not word or len(word) > 40
                or not re.search(r"[^\W\d_]", word, re.UNICODE)):
            return
        self._popup_pos = (e.x_root, e.y_root)
        self.status.config(text="查询 {} …".format(word))
        self.job_queue.put(("word_inline", (word, self.dst_lang)))

    # ---- 查词悬浮框

    def _close_word_popup(self):
        if self.word_popup is not None:
            try:
                self.word_popup.destroy()
            except Exception:
                pass
            self.word_popup = None

    def _show_word_popup(self, d):
        self._close_word_popup()
        win = tk.Toplevel(self.root)
        self.word_popup = win
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#c9c9ce")               # 1px 边框色
        inner = tk.Frame(win, bg=CARD, padx=12, pady=8)
        inner.pack(padx=1, pady=1)

        top = tk.Frame(inner, bg=CARD)
        top.pack(fill="x")
        tk.Label(top, text=d["title"], bg=CARD, fg=TXT,
                 font=(FONT, 11, "bold"), anchor="w").pack(side="left")
        payload = (d["speak_text"], d["speak_lang"])
        flat_button(top, "✕", self._close_word_popup, fg=SUB,
                    font_size=9, padx=6).pack(side="right", padx=(6, 0))
        flat_button(top, "🔊",
                    lambda: self.job_queue.put(("speak", payload)),
                    fg=BLUE, font_size=10, padx=6).pack(side="right")

        if d["body"]:
            tk.Label(inner, text=d["body"], bg=CARD, fg="#3a3a3c",
                     font=(FONT, 9), wraplength=300,
                     justify="left").pack(anchor="w", pady=(4, 0))

        # 出现在点击位置附近,防止超出屏幕
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, min(self._popup_pos[0] + 12, sw - w - 10))
        y = max(0, min(self._popup_pos[1] + 14, sh - h - 10))
        win.geometry("+{}+{}".format(x, y))

    # ---- 交互

    def _drag_start(self, e):
        self._dx = e.x_root - self.root.winfo_x()
        self._dy = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self.root.geometry("+{}+{}".format(e.x_root - self._dx,
                                           e.y_root - self._dy))

    def _on_lang_change(self, _=None):
        name = self.lang_var.get()
        code = next((c for n, c in LANGUAGES if n == name), "en")
        self.config["target_lang"] = code
        save_config(self.config)
        self.status.config(text="目标语言已切换为 " + name)

    def speak_again(self):
        if self.speak_payload:
            self.job_queue.put(("speak", self.speak_payload))

    def _play_audio(self, data):
        """在主线程播放(MCI 需要消息循环,后台线程播会中途停)。"""
        try:
            winmm.mciSendStringW("close ime_tts", None, 0, None)
            with open(TTS_PATH, "wb") as f:
                f.write(data)
            winmm.mciSendStringW(
                'open "{}" type mpegvideo alias ime_tts'.format(TTS_PATH),
                None, 0, None)
            winmm.mciSendStringW("play ime_tts", None, 0, None)
        except Exception:
            self.status.config(text="播放失败")

    def speak_toggle(self):
        """🔊 播放 / ⏸ 暂停 / ▶ 继续"""
        mode = mci_mode()
        if mode == "playing":
            winmm.mciSendStringW("pause ime_tts", None, 0, None)
        elif mode == "paused":
            winmm.mciSendStringW("resume ime_tts", None, 0, None)
        else:
            self.speak_again()

    def toggle_mute(self):
        on = not self.config.get("auto_speak")
        self.config["auto_speak"] = on
        save_config(self.config)
        self.mute_btn.config(text="🔊" if on else "🔇",
                             fg=BLUE if on else SUB)
        if not on:
            winmm.mciSendStringW("close ime_tts", None, 0, None)  # 停止当前播放
            self.status.config(text="已静音,不再自动朗读(点 🔊 仍可手动播放)")
        else:
            self.status.config(text="自动朗读已开启")
        # 若设置窗口开着,同步其勾选状态
        try:
            if (self.settings_win is not None
                    and self.settings_win.winfo_exists()):
                self.auto_speak_var.set(on)
        except Exception:
            pass

    # ---- 托盘

    def _start_tray(self):
        try:
            menu = pystray.Menu(
                pystray.MenuItem("显示悬浮窗",
                                 lambda: self.ui_queue.put(("tray_show",)),
                                 default=True),
                pystray.MenuItem("退出",
                                 lambda: self.ui_queue.put(("tray_quit",))))
            self.tray = pystray.Icon("lang_ime", make_tray_image(),
                                     "语言学习输入法", menu)
            threading.Thread(target=self.tray.run, daemon=True).start()
        except Exception:
            self.tray = None

    def on_close_btn(self):
        """✕ 按钮: 按设置退出或最小化到托盘。"""
        if self.config.get("close_to_tray"):
            self._close_word_popup()
            self.root.withdraw()
        else:
            self.quit()

    def show_window(self):
        self.root.deiconify()
        self.root.attributes("-topmost", True)

    def quit(self):
        self.config["window_x"] = self.root.winfo_x()
        self.config["window_y"] = self.root.winfo_y()
        save_config(self.config)
        if getattr(self, "tray", None) is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    # ---- 设置窗口

    def show_settings(self):
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.deiconify()
            self.settings_win.lift()
            return
        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.title("设置")
        win.configure(bg=PAGE)
        win.geometry("340x400")
        win.resizable(False, False)
        win.attributes("-topmost", True)

        pad = {"padx": 20}
        tk.Label(win, text="翻译快捷键", bg=PAGE, fg=TXT,
                 font=(FONT, 11, "bold")).pack(anchor="w", pady=(16, 6), **pad)

        hk = self.config["hotkey"]
        row = tk.Frame(win, bg=PAGE)
        row.pack(anchor="w", **pad)
        self.hk_ctrl = tk.BooleanVar(value=hk.get("ctrl", False))
        self.hk_alt = tk.BooleanVar(value=hk.get("alt", False))
        self.hk_shift = tk.BooleanVar(value=hk.get("shift", False))
        for text, var in (("Ctrl", self.hk_ctrl), ("Alt", self.hk_alt),
                          ("Shift", self.hk_shift)):
            tk.Checkbutton(row, text=text, variable=var, bg=PAGE, fg=TXT,
                           font=(FONT, 10), activebackground=PAGE,
                           selectcolor=CARD).pack(side="left", padx=(0, 8))
        self.hk_key = tk.StringVar(value=hk.get("key", "F9"))
        ttk.Combobox(row, textvariable=self.hk_key, values=KEY_CHOICES,
                     state="readonly", width=5,
                     font=(FONT, 10)).pack(side="left")

        tk.Label(win, text="提示: 字母/数字键必须搭配 Ctrl 或 Alt,\n"
                           "以免影响正常打字;功能键(F1-F12)可单独使用。",
                 bg=PAGE, fg=SUB, font=(FONT, 8),
                 justify="left").pack(anchor="w", pady=(6, 12), **pad)

        tk.Label(win, text="语音", bg=PAGE, fg=TXT,
                 font=(FONT, 11, "bold")).pack(anchor="w", pady=(0, 4), **pad)
        self.auto_speak_var = tk.BooleanVar(
            value=bool(self.config.get("auto_speak")))
        tk.Checkbutton(win, text="翻译后自动朗读", variable=self.auto_speak_var,
                       bg=PAGE, fg=TXT, font=(FONT, 10),
                       activebackground=PAGE,
                       selectcolor=CARD).pack(anchor="w", **pad)

        tk.Label(win, text="点 ✕ 按钮时", bg=PAGE, fg=TXT,
                 font=(FONT, 11, "bold")).pack(anchor="w",
                                               pady=(14, 4), **pad)
        self.close_tray_var = tk.BooleanVar(
            value=bool(self.config.get("close_to_tray")))
        for text, val in (("退出程序", False), ("最小化到托盘", True)):
            tk.Radiobutton(win, text=text, value=val,
                           variable=self.close_tray_var, bg=PAGE, fg=TXT,
                           font=(FONT, 10), activebackground=PAGE,
                           selectcolor=CARD).pack(anchor="w", **pad)
        tk.Label(win, text="最小化后从任务栏右下角托盘图标可恢复或退出",
                 bg=PAGE, fg=SUB, font=(FONT, 8)).pack(anchor="w", **pad)

        btn = tk.Label(win, text="保存", bg=BLUE, fg="white",
                       font=(FONT, 10, "bold"), padx=28, pady=6,
                       cursor="hand2")
        btn.pack(pady=18)
        btn.bind("<Button-1>", lambda e: self._save_settings())

    def _save_settings(self):
        key = self.hk_key.get()
        ctrl, alt, shift = (self.hk_ctrl.get(), self.hk_alt.get(),
                            self.hk_shift.get())
        if not key.startswith("F") and not (ctrl or alt):
            messagebox.showwarning(
                "快捷键无效", "字母/数字键必须搭配 Ctrl 或 Alt,以免影响正常打字。",
                parent=self.settings_win)
            return
        self.config["hotkey"] = {"ctrl": ctrl, "alt": alt, "shift": shift,
                                 "key": key}
        self.config["auto_speak"] = self.auto_speak_var.get()
        self.config["close_to_tray"] = self.close_tray_var.get()
        save_config(self.config)
        self.hotkeys.request_reload()
        self._set_idle_status()
        self.settings_win.destroy()

    # ---- 学习记录窗口

    def show_history(self):
        if self.history_win is not None and self.history_win.winfo_exists():
            self.history_win.deiconify()
            self.history_win.lift()
            self._reload_history()
            return
        win = tk.Toplevel(self.root)
        self.history_win = win
        win.title("学习记录")
        win.configure(bg=PAGE)
        win.geometry("680x440")
        win.attributes("-topmost", True)

        head = tk.Frame(win, bg=PAGE)
        head.pack(fill="x", padx=16, pady=(12, 6))
        tk.Label(head, text="学习记录", bg=PAGE, fg=TXT,
                 font=(FONT, 14, "bold")).pack(side="left")
        self.hist_count_label = tk.Label(head, text="", bg=PAGE, fg=SUB,
                                         font=(FONT, 9))
        self.hist_count_label.pack(side="left", padx=(10, 0), pady=(4, 0))
        tk.Button(head, text="清空", command=self._clear_history,
                  bg=PAGE, fg=RED, bd=0, font=(FONT, 9),
                  activebackground=PAGE, cursor="hand2").pack(side="right")
        tk.Button(head, text="刷新", command=self._reload_history,
                  bg=PAGE, fg=BLUE, bd=0, font=(FONT, 9),
                  activebackground=PAGE, cursor="hand2").pack(
                      side="right", padx=(0, 10))

        style = ttk.Style(win)
        style.configure("Hist.Treeview", background=CARD,
                        fieldbackground=CARD, foreground=TXT,
                        rowheight=28, font=(FONT, 9), borderwidth=0)
        style.configure("Hist.Treeview.Heading", background=PAGE,
                        foreground=SUB, font=(FONT, 9), relief="flat")
        style.map("Hist.Treeview",
                  background=[("selected", "#d8e6f7")],
                  foreground=[("selected", TXT)])

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=16, pady=(0, 14))
        self.hist_trees = {}
        for kind, title in (("句", "句子翻译"), ("词", "单词查询")):
            frame = tk.Frame(nb, bg=PAGE)
            nb.add(frame, text="  {}  ".format(title))
            cols = ("time", "lang", "src", "dst")
            tree = ttk.Treeview(frame, columns=cols, show="headings",
                                style="Hist.Treeview")
            tree.heading("time", text="时间")
            tree.heading("lang", text="语言")
            tree.heading("src", text="原文")
            tree.heading("dst", text="译文")
            tree.column("time", width=120, anchor="w", stretch=False)
            tree.column("lang", width=64, anchor="w", stretch=False)
            tree.column("src", width=210, anchor="w")
            tree.column("dst", width=230, anchor="w")
            sb = ttk.Scrollbar(frame, orient="vertical",
                               command=tree.yview)
            tree.configure(yscrollcommand=sb.set)
            tree.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            self.hist_trees[kind] = tree
        self._reload_history()

    def _reload_history(self):
        for tree in self.hist_trees.values():
            tree.delete(*tree.get_children())
        counts = {"句": 0, "词": 0}
        rows = []
        try:
            with open(HISTORY_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) == 5:
                        rows.append(parts)
                    elif len(parts) == 4:   # 旧格式,按内容判断类型
                        t, lang, src, dst = parts
                        kind = "词" if is_single_word(src) else "句"
                        rows.append((t, lang, kind, src, dst))
        except Exception:
            pass
        rows.reverse()  # 最新在上
        for t, lang, kind, src, dst in rows[:2000]:
            tree = self.hist_trees.get(kind, self.hist_trees["句"])
            counts[kind if kind in counts else "句"] += 1
            tree.insert("", "end",
                        values=(t, LANG_NAME.get(lang, lang), src, dst))
        self.hist_count_label.config(
            text="句子 {} 条 · 单词 {} 条".format(counts["句"], counts["词"]))

    def _clear_history(self):
        if not messagebox.askyesno("清空记录", "确定要清空全部学习记录吗?",
                                   parent=self.history_win):
            return
        try:
            open(HISTORY_PATH, "w", encoding="utf-8").close()
        except Exception:
            pass
        self._reload_history()

    # ---- 队列消费

    def _poll_queue(self):
        try:
            while True:
                item = self.ui_queue.get_nowait()
                kind = item[0]
                if kind == "busy":
                    self.src_label.config(text=item[1])
                    self.status.config(text="查询中…")
                elif kind == "result":
                    d = item[1]
                    self._close_word_popup()
                    if self.root.state() == "withdrawn":
                        self.show_window()   # 藏在托盘时来了翻译结果,自动现身
                    self.dst_lang = d.get("dst_lang")
                    self.src_label.config(text=d["src"])
                    self._set_dst(d["dst"])
                    if d["detail"]:
                        self.detail_label.config(text=d["detail"])
                        self.detail_label.pack(fill="x", pady=(4, 0))
                    else:
                        self.detail_label.pack_forget()
                    self.speak_payload = (d["speak_text"], d["speak_lang"])
                    self._set_idle_status()
                elif kind == "word_inline":
                    self._show_word_popup(item[1])
                    self._set_idle_status()
                elif kind == "play":
                    self._play_audio(item[1])
                elif kind == "error":
                    self.status.config(text=item[1])
                elif kind == "hotkey_status":
                    if item[1]:
                        self._set_idle_status()
                    else:
                        self.status.config(
                            text="快捷键注册失败(可能被占用),请到设置更换")
                elif kind == "tray_show":
                    self.show_window()
                elif kind == "tray_quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        # 播放状态 → 按钮图标: 播放中⏸ / 已暂停▶ / 其它🔊
        mode = mci_mode()
        if mode != self._last_mci_mode:
            self._last_mci_mode = mode
            icon = {"playing": "⏸", "paused": "▶"}.get(mode, "🔊")
            self.speak_btn.config(text=icon)
        self.root.after(120, self._poll_queue)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    # 崩溃日志: 任何未捕获异常和底层崩溃都写入 error.log
    _logf = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    faulthandler.enable(_logf)

    def _log_exc(etype, value, tb):
        try:
            _logf.write("\n[{}] uncaught exception:\n".format(
                datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            traceback.print_exception(etype, value, tb, file=_logf)
        except Exception:
            pass

    sys.excepthook = _log_exc
    threading.excepthook = lambda a: _log_exc(
        a.exc_type, a.exc_value, a.exc_traceback)
    tk.Tk.report_callback_exception = (
        lambda self, e, v, t: _log_exc(e, v, t))

    # 单实例保护
    kernel32.CreateMutexW(None, False, "lang_ime_312_single_instance")
    if kernel32.GetLastError() == 183:      # ERROR_ALREADY_EXISTS
        user32.MessageBoxW(None, "语言学习输入法已经在运行中了。",
                           "语言学习输入法", 0x40)
        sys.exit(0)

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    App().run()
