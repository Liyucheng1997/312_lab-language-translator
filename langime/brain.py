# -*- coding: utf-8 -*-
"""把输入法内核发来的零碎事件拼成句子,决定什么时候翻译、显示、记录。

全部状态只在主线程里改;翻译在线程池里跑,结果经 post 回到主线程。
card 需要实现: show(mode, zh, tr, chips, hint) / hide_later(秒) / hide()
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Timeout

from . import store
from .translate import clean_gloss
from .words import CJK, speakable

SENTENCE_END = "。！？!?…\n"
TYPING_DELAY = 0.35       # 打字停顿这么久才去翻译,免得每个键都发请求
COMMIT_DELAY = 0.8        # 上屏后没有继续打,才翻译整句
IDLE_CLOSE = 12.0         # 停这么久就算一句话结束
MAX_LEN = 300


class Brain:
    def __init__(self, cfg, glossary, translator, db, card, post,
                 speak=lambda text: None, foreground=lambda: (0, "")):
        self.cfg, self.glossary, self.tr = cfg, glossary, translator
        self.db, self.card, self.post = db, card, post
        self.speak, self.foreground = speak, foreground
        self.pool = ThreadPoolExecutor(4)
        self.paused = False
        self.buffer = ""          # 这句话已经上屏的部分
        self.hwnd = 0
        self.composing = ""
        self.last_commit = 0.0
        self.due = None           # (时间, 文字, 模式)
        self.seq = 0

    # ---- 是否工作

    def active(self):
        if self.paused or not self.cfg["live_card"]:
            return False
        skip = {a.lower() for a in self.cfg["skip_apps"]}
        return not skip or self.foreground()[1].lower() not in skip

    # ---- 内核事件

    def on_event(self, kind, text):
        if not self.active():
            self.buffer = self.composing = ""
            self.due = None
            return
        if kind == "C":
            self._composing(text)
        elif kind == "X":
            self.composing = ""
            if self.due and self.due[2] == "typing":
                self.due = None
            if not self.buffer:
                self.card.hide_later(1.0)
        elif kind == "M":
            self._commit(text)
        elif kind == "D":
            if self.buffer:
                self._commit(text)
        elif kind == "F":
            zh, _, tr = text.partition(" => ")
            self.composing, self.due = "", None
            self.seq += 1
            self.close()
            self._record(zh, tr)
            self.card.show("done", zh, tr, self.glossary.split(zh), "")
        elif kind == "K":
            self._key(text)

    def _composing(self, text):
        self.composing = text
        if not CJK.search(text) or len(text) > MAX_LEN:
            self.due = None
            return
        known = self.glossary.get(text)
        self.seq += 1
        if known:
            self.due = None
            self.card.show("typing", text, known, [], "Tab 上屏")
        else:
            done = self.tr.cached(text, self.cfg["target_lang"])
            if done:
                self.due = None
                self.card.show("typing", text, done, [], "Tab 上屏")
            else:
                self.due = (time.monotonic() + TYPING_DELAY, text, "typing")

    def _commit(self, text):
        self.composing = ""
        hwnd = self.foreground()[0]
        if hwnd != self.hwnd:
            self.close()
            self.hwnd = hwnd
        self.buffer = (self.buffer + text)[-MAX_LEN:]
        self.last_commit = time.monotonic()
        if text and text[-1] in SENTENCE_END:
            self._translate_sentence()
            self.close()
        elif CJK.search(self.buffer):
            self.due = (time.monotonic() + COMMIT_DELAY, self.buffer, "sentence")

    def _key(self, name):
        if name == "BackSpace":
            self.buffer = self.buffer[:-1]
        elif name in ("Return", "KP_Enter"):
            self.close()
        elif name == "Escape":
            self.due = None
            self.card.hide()

    def tick(self):
        """主循环定时调用。"""
        now = time.monotonic()
        if self.due and now >= self.due[0]:
            _, text, mode = self.due
            self.due = None
            if mode == "sentence":
                self._translate_sentence()
            else:
                self._request(text, mode)
        if (self.buffer and not self.composing
                and now - self.last_commit > IDLE_CLOSE):
            self.close()

    # ---- 翻译

    def _translate_sentence(self):
        text = self.buffer.strip()
        self.due = None
        if CJK.search(text):
            self._request(text, "sentence")

    def _request(self, text, mode):
        self.seq += 1
        seq, lang = self.seq, self.cfg["target_lang"]
        # 句子只有一个词时,词库的译法(带冠词)比机翻好
        bare = re.sub(r"[^\u4e00-\u9fff]", "", text)
        known = self.glossary.get(bare) if len(bare) == len(text) else None
        if known:
            self._show(seq, mode, text, known)
            return
        if not self.tr.cached(text, lang):     # 整句还在路上,先看拆词
            self.card.show("wait", text, "…", self.glossary.split(text), "")

        def work():
            res = self.tr.translate(text, lang)
            if res and re.fullmatch(r"[\u4e00-\u9fff]{1,4}", text):
                res = clean_gloss(res, lang) or res     # 单词不要句首大写
            self.post(lambda: self._show(seq, mode, text, res))
        self.pool.submit(work)

    def _show(self, seq, mode, text, res):
        if seq != self.seq:
            return                         # 已经有更新的内容了
        if not res:
            self.card.show("error", text, "", self.glossary.split(text),
                           "整句翻译没连上,先看单词")
            return
        if mode == "typing":
            self.card.show("typing", text, res, self.glossary.split(text),
                           "Tab 上屏")
        else:
            self.card.show("done", text, res, self.glossary.split(text), "")
            if self.cfg["auto_speak"] and not self.buffer:
                self.speak(speakable(res))

    def ask(self, text):
        """用户按了 Tab,要当前文字的外语。在管道线程里调用。"""
        known = self.glossary.get(text)
        if known:
            return speakable(known)
        fut = self.pool.submit(self.tr.translate, text,
                               self.cfg["target_lang"])
        try:
            return fut.result(timeout=0.8)
        except Timeout:
            return None

    # ---- 记录

    def close(self):
        """一句话结束:存进学习记录,下次从头拼。"""
        text, self.buffer = self.buffer.strip(), ""
        if self.due and self.due[2] == "sentence":
            self.due = None
            if text:
                self.buffer = text
                self._translate_sentence()
                self.buffer = ""
        if len("".join(CJK.findall(text))) < 1:
            return
        lang = self.cfg["target_lang"]

        def work():
            res = self.glossary.get(text) or self.tr.translate(text, lang)
            if res:
                self.post(lambda: self._record(text, res))
        self.pool.submit(work)

    def _record(self, zh, tr):
        lang = self.cfg["target_lang"]
        pairs = self.glossary.split(zh)
        store.add_words(self.db, lang, pairs)
        if len("".join(CJK.findall(zh))) >= 3 and self.glossary.get(zh) \
                is None:
            store.add_sentence(self.db, lang, zh, tr)
