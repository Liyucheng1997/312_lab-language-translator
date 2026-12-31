# -*- coding: utf-8 -*-
"""学习记录(sqlite)。主程序写,记录窗口读。"""
import datetime
import os
import sqlite3

from . import config


def connect():
    db = sqlite3.connect(config.DB_PATH, timeout=5)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sentences(
            id INTEGER PRIMARY KEY, ts TEXT, lang TEXT, zh TEXT, tr TEXT);
        CREATE TABLE IF NOT EXISTS words(
            lang TEXT, zh TEXT, tr TEXT, n INTEGER, ts TEXT,
            PRIMARY KEY(lang, zh));
    """)
    return db


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def add_sentence(db, lang, zh, tr):
    row = db.execute("SELECT zh FROM sentences WHERE lang=? "
                     "ORDER BY id DESC LIMIT 1", (lang,)).fetchone()
    if row and row[0] == zh:
        return
    db.execute("INSERT INTO sentences(ts,lang,zh,tr) VALUES(?,?,?,?)",
               (_now(), lang, zh, tr))
    db.commit()


def add_words(db, lang, pairs):
    db.executemany(
        "INSERT INTO words VALUES(?,?,?,1,?) ON CONFLICT(lang,zh) DO UPDATE "
        "SET n=n+1, tr=excluded.tr, ts=excluded.ts",
        [(lang, zh, tr, _now()) for zh, tr in pairs])
    db.commit()


def import_old(db):
    """把旧版 history.tsv 收进来,只做一次。"""
    for d in (config.USER_DIR, config.RES_DIR):
        path = os.path.join(d, "history.tsv")
        done = os.path.join(config.USER_DIR, "history.imported")
        if not os.path.exists(path) or os.path.exists(done):
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) == 4:
                    p.insert(2, "句" if len(p[2]) > 6 else "词")
                if len(p) != 5:
                    continue
                ts, lang, kind, src, dst = p
                if not any("\u4e00" <= c <= "\u9fff" for c in src):
                    src, dst = dst, src
                if kind == "词":
                    db.execute("INSERT OR IGNORE INTO words "
                               "VALUES(?,?,?,1,?)", (lang, src, dst, ts))
                else:
                    db.execute("INSERT INTO sentences(ts,lang,zh,tr) "
                               "VALUES(?,?,?,?)", (ts, lang, src, dst))
        db.commit()
        open(done, "w").close()
