# -*- coding: utf-8 -*-
"""路径与设置。"""
import json
import os
import sys
import threading
import time

FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    USER_DIR = os.path.join(os.environ["LOCALAPPDATA"], "LangIME")
else:
    RES_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    USER_DIR = os.path.join(RES_DIR, "userdata")
USER_DIR = os.environ.get("LANGIME_USER_DIR", USER_DIR)
RIME_DIR = os.environ.get(
    "LANGIME_RIME_DIR", os.path.join(os.environ.get("APPDATA", ""), "Rime"))
os.makedirs(USER_DIR, exist_ok=True)

CONFIG_PATH = os.path.join(USER_DIR, "config.json")
DB_PATH = os.path.join(USER_DIR, "study.db")
LOG_PATH = os.path.join(USER_DIR, "error.log")

LANGUAGES = [("it", "意大利语"), ("en", "英语"), ("es", "西班牙语"),
             ("fr", "法语"), ("de", "德语"), ("pt", "葡萄牙语"),
             ("ja", "日语"), ("ko", "韩语"), ("ru", "俄语"), ("th", "泰语")]
LANG_NAME = dict(LANGUAGES)

DEFAULTS = {
    "target_lang": "it",
    "gloss": True,            # 候选词旁标外语
    "live_card": True,        # 打字时显示学习卡片(整句会发给在线翻译)
    "auto_speak": False,      # 打完一句自动朗读
    "card_seconds": 6,        # 打完后卡片停留多久
    "card_pos": None,         # None=跟随候选框, [x, y]=固定位置
    "hotkey": {"ctrl": False, "alt": False, "shift": False, "key": "F9"},
    "deepl_key": "",          # 可选,填了就优先用 DeepL
    "skip_apps": [],          # 这些程序里不翻译,如 ["KeePass.exe"]
}


_lock = threading.RLock()


def _retry(fn):
    """另一个进程正好在写时会短暂被拒,稍等再试。"""
    for _ in range(20):
        try:
            return fn()
        except PermissionError:
            time.sleep(0.02)
    return fn()


def _read():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def load():
    cfg = dict(DEFAULTS)
    try:
        cfg.update({k: v for k, v in _retry(_read).items() if k in DEFAULTS})
    except (FileNotFoundError, ValueError):
        pass
    return cfg


def update(patch):
    """只改 patch 里的几项,其余保持文件里的现状;返回完整设置。"""
    with _lock:
        cfg = load()
        cfg.update({k: v for k, v in patch.items() if k in DEFAULTS})
        tmp = "%s.%d.tmp" % (CONFIG_PATH, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        _retry(lambda: os.replace(tmp, CONFIG_PATH))
        return cfg
