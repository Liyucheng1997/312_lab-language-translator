# -*- coding: utf-8 -*-
"""学习记录和设置窗口(单独进程,用系统自带的 WebView2)。"""
import os

import webview

from . import config, link, store, winutil
from .words import Glossary, load_file

KEYS = ["F%d" % i for i in range(1, 13)] + list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") \
    + list("0123456789")


class Api:
    def _q(self, sql, *args):
        db = store.connect()
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()

    def settings(self):
        return {"cfg": config.load(), "langs": config.LANGUAGES,
                "keys": KEYS, "dark": winutil.dark_mode()}

    def save(self, patch):
        config.update(patch)
        link.send_control("reload")

    def sentences(self, q=""):
        like = "%" + q.strip() + "%"
        return self._q("SELECT zh, tr FROM sentences WHERE lang=? AND "
                       "(zh LIKE ? OR tr LIKE ?) ORDER BY id DESC LIMIT 300",
                       config.load()["target_lang"], like, like)

    def words(self, q=""):
        like = "%" + q.strip() + "%"
        return self._q("SELECT zh, tr FROM words WHERE lang=? AND "
                       "(zh LIKE ? OR tr LIKE ?) ORDER BY n DESC, ts DESC "
                       "LIMIT 300", config.load()["target_lang"], like, like)

    def clear(self):
        db = store.connect()
        db.execute("DELETE FROM sentences WHERE lang=?",
                   (config.load()["target_lang"],))
        db.commit()
        db.close()

    def fix(self, zh, tr):
        """用户改了某个词的译法:以后候选词和卡片都用新的。"""
        lang = config.load()["target_lang"]
        path = Glossary.user_path(lang)
        mine = load_file(path)
        mine[zh] = tr.replace("\t", " ")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.writelines("%s\t%s\n" % kv for kv in mine.items())
        db = store.connect()
        db.execute("UPDATE words SET tr=? WHERE lang=? AND zh=?",
                   (mine[zh], lang, zh))
        db.commit()
        db.close()
        link.send_control("glossary")

    def speak(self, text):
        link.send_control("speak", text)


def run():
    webview.create_window(
        "语言学习输入法", os.path.join(config.RES_DIR, "panel", "index.html"),
        js_api=Api(), width=860, height=620, min_size=(520, 420),
        background_color="#000000" if winutil.dark_mode() else "#f5f5f7")
    webview.start(icon=os.path.join(config.RES_DIR, "icon.ico"))
