# -*- coding: utf-8 -*-
"""主程序:托盘常驻,连接输入法内核和学习卡片。"""
import ctypes
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk

import pystray
from PIL import Image

from . import audio, config, grab, link, store, translate, voice, winutil
from .brain import Brain
from .card import Card
from .words import CJK, Glossary, speakable


class App:
    def __init__(self):
        self.cfg = config.load()
        self.q = queue.Queue()
        before = winutil.user32.GetForegroundWindow()
        self.root = tk.Tk()
        self.root.withdraw()
        self.db = store.connect()
        store.import_old(self.db)
        self.tr = translate.Translator(self.cfg, config.DB_PATH)
        self.glossary = Glossary(self.cfg["target_lang"])
        self.card = Card(self.root, self)
        winutil.user32.SetForegroundWindow(before)   # Tk 启动会抢焦点,还回去
        self.brain = Brain(self.cfg, self.glossary, self.tr, self.db,
                           self.card, self.post, self.speak,
                           winutil.foreground)
        self.glossary.publish(self.cfg["gloss"])
        self.panel = None

        link.listen_events(
            lambda k, t: self.post(lambda: self.brain.on_event(k, t)))
        link.listen_ask(self.brain.ask)
        link.listen_events(
            lambda k, t: self.post(lambda: self._control(k, t)),
            link.CONTROL)
        self.hotkey = grab.Hotkey(
            self.cfg["hotkey"],
            lambda text: self.post(lambda: self.lookup_text(text)),
            lambda ok: self.post(lambda: self._hotkey_status(ok)))
        self.hotkey.start()
        self._start_tray()
        self._tick()

    # ---- 主循环

    def post(self, fn):
        self.q.put(fn)

    def _tick(self):
        try:
            while True:
                self._guard(self.q.get_nowait())
        except queue.Empty:
            pass
        self._guard(self.brain.tick)
        self._guard(self.card.tick)
        self.root.after(15 if self.card.visible else 30, self._tick)

    @staticmethod
    def _guard(fn):
        try:
            fn()
        except Exception:                     # 一次出错不能让整个循环停掉
            sys.excepthook(*sys.exc_info())

    # ---- 给卡片用

    def save_pos(self, pos):
        self.cfg["card_pos"] = pos
        config.update({"card_pos": pos})

    def speak(self, text):
        lang = self.cfg["target_lang"]

        def work():
            data = voice.fetch(text, lang)
            if data:
                self.post(lambda: audio.play(data))
        if text:
            threading.Thread(target=work, daemon=True).start()

    def copy(self, text):
        grab.clip_set(text)

    def lookup(self, word, zh, show):
        """查一个外语词。中文意思和词典同时查,先到的先显示。"""
        lang = self.cfg["target_lang"]
        got = {"zh": zh, "dict": (None, [], [])}

        def render():
            ph, defs, examples = got["dict"]
            lines = ["  ".join(x for x in (word, ph, got["zh"]) if x)]
            lines += defs[:3]
            for s, t in examples[:1]:
                lines.append("例  " + s + (("\n      " + t) if t else ""))
            show("\n".join(lines))

        def part(name, fn):
            def work():
                got[name] = fn() or got[name]
                self.post(render)
            threading.Thread(target=work, daemon=True).start()

        render()
        if not zh:
            part("zh", lambda: self.tr.translate(word, "zh-CN", lang))
        # 去掉冠词再查词典: la mela → mela, l'acqua → acqua
        bare = re.split(r"[ '’]", word)[-1]
        part("dict", lambda: translate.dict_lookup(bare, lang))

    # ---- 选中文字查词

    def lookup_text(self, text):
        if not text:
            self.card.show("error", "没有取到选中的文字", "", [],
                           "先选中文字,再按 "
                           + grab.hotkey_label(self.cfg["hotkey"]))
            return
        text = text[:500]
        lang = self.cfg["target_lang"]
        zh = bool(CJK.search(text)) and lang != "ja"
        self.brain.seq += 1

        def work():
            res = (self.glossary.get(text) if zh else None) or \
                self.tr.translate(text, lang if zh else "zh-CN",
                                  "zh-CN" if zh else "auto")

            def done():
                if not res:
                    self.card.show("error", text, "", [],
                                   "翻译没连上,稍后再试")
                    return
                a, b = (text, res) if zh else (res, text)
                self.card.show("lookup", a, b, self.glossary.split(a), "")
                self.speak(speakable(b))
                self.brain._record(a, b)
            self.post(done)
        threading.Thread(target=work, daemon=True).start()

    def _hotkey_status(self, ok):
        if not ok and self.tray:
            self.tray.notify("快捷键 %s 被别的程序占用了,请在设置里换一个"
                             % grab.hotkey_label(self.cfg["hotkey"]))

    # ---- 记录/设置窗口(单独的进程)

    def open_panel(self):
        if self.panel and self.panel.poll() is None:
            hwnd = winutil.user32.FindWindowW(None, "语言学习输入法")
            if hwnd:
                winutil.user32.ShowWindow(hwnd, 9)
                winutil.user32.SetForegroundWindow(hwnd)
            return
        cmd = [sys.executable, "--panel"] if config.FROZEN else \
            [sys.executable, os.path.join(config.RES_DIR, "main.py"),
             "--panel"]
        self.panel = subprocess.Popen(cmd)

    def _control(self, kind, text):
        if kind == "panel":
            self.open_panel()
        elif kind == "reload":
            old = dict(self.cfg)
            self.cfg.update(config.load())
            if (old["target_lang"], old["gloss"]) != \
                    (self.cfg["target_lang"], self.cfg["gloss"]):
                self._load_glossary()
            if old["hotkey"] != self.cfg["hotkey"]:
                self.hotkey.change(self.cfg["hotkey"])
        elif kind == "glossary":
            self._load_glossary()
        elif kind == "speak":
            self.speak(speakable(text))

    def _load_glossary(self):
        self.brain.buffer = ""
        self.glossary = Glossary(self.cfg["target_lang"])
        self.brain.glossary = self.glossary
        self.glossary.publish(self.cfg["gloss"])

    # ---- 托盘

    def _start_tray(self):
        item = pystray.MenuItem
        self.tray = pystray.Icon(
            "langime", Image.open(os.path.join(config.RES_DIR, "icon.ico")),
            "语言学习输入法", pystray.Menu(
                item("学习记录和设置", lambda: self.post(self.open_panel),
                     default=True),
                item("暂停学习卡片", lambda: self.post(self._pause),
                     checked=lambda _: self.brain.paused),
                item("退出", lambda: self.post(self.quit))))
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _pause(self):
        self.brain.paused = not self.brain.paused
        self.card.hide()

    def quit(self):
        self.tray.stop()
        if self.panel and self.panel.poll() is None:
            self.panel.terminate()
        self.db.close()
        self.root.destroy()
        os._exit(0)             # 不等还没回来的网络请求

    def run(self):
        self.root.mainloop()


def run():
    # 单实例:已经在运行就只把记录窗口叫出来
    ctypes.windll.kernel32.CreateMutexW(None, False, "LangIME_Single")
    if ctypes.windll.kernel32.GetLastError() == 183:
        link.send_control("panel")
        return
    App().run()
