# -*- coding: utf-8 -*-
"""在线翻译、词典、语音。只在这里访问网络。"""
import html
import re
import sqlite3
import threading
import time
from concurrent.futures import (FIRST_COMPLETED, Future,
                                ThreadPoolExecutor, wait)

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"}
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
TAG_RE = re.compile(r"<[^>]+>")
COOLDOWN = 600          # 某个来源被限流后,歇这么多秒再试
HEDGE = 1.5             # 一个来源这么久没回话,就同时去问下一个

_session = requests.Session()
_session.headers.update(UA)


class RateLimited(Exception):
    pass


def _gtx(text, target, source):
    r = _session.post(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": source, "tl": target, "dt": "t"},
        data={"q": text}, timeout=(3, 5), allow_redirects=False)
    if r.status_code in (302, 429):         # 302 = 跳去人机验证页
        raise RateLimited()
    r.raise_for_status()
    return "".join(seg[0] for seg in r.json()[0] if seg and seg[0])


DEEPL_CODES = {"en": "EN-US", "pt": "PT-PT", "zh-CN": "ZH"}


def _deepl(text, target, source, key):
    """用户自己的 DeepL 密钥(免费版以 :fx 结尾)。"""
    host = "api-free" if key.endswith(":fx") else "api"
    body = {"text": [text],
            "target_lang": DEEPL_CODES.get(target, target.upper())}
    if source != "auto":
        body["source_lang"] = source[:2].upper()
    r = _session.post("https://%s.deepl.com/v2/translate" % host, json=body,
                      headers={"Authorization": "DeepL-Auth-Key " + key},
                      timeout=8)
    if r.status_code in (403, 429, 456):    # 密钥不对 / 太快 / 额度用完
        raise RateLimited()
    r.raise_for_status()
    return r.json()["translations"][0]["text"]


def _mymemory(text, target, source):
    if source == "auto":
        source = "zh-CN" if CJK_RE.search(text) else "en"
    if source == target or len(text.encode("utf-8")) > 500:
        return None
    r = _session.get("https://api.mymemory.translated.net/get",
                     params={"q": text, "langpair": source + "|" + target},
                     timeout=9)
    if r.status_code == 429:
        raise RateLimited()
    d = r.json()
    if d.get("quotaFinished"):
        raise RateLimited()
    t = (d.get("responseData") or {}).get("translatedText")
    # 默认返回的可能是网友存过的近似句子;有机器翻译结果就用它,更忠实
    for m in d.get("matches") or []:
        if m.get("created-by") == "MT!" and m.get("segment") == text:
            t = m.get("translation") or t
    return None if not t or "MYMEMORY WARNING" in t else html.unescape(t)


class Translator:
    """依次问几个来源,谁先答用谁;结果长期缓存,同一句话不会问第二次。"""

    def __init__(self, cfg=None, db_path=None):
        self.cfg = cfg if cfg is not None else {}
        self._cache = {}
        self._resting = {}
        self._best = None
        self._asking = {}
        self._pool = ThreadPoolExecutor(8)
        self._db = None
        if db_path:
            self._db = sqlite3.connect(db_path, timeout=5,
                                       check_same_thread=False)
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS translations(src TEXT, tgt TEXT, "
                "text TEXT, result TEXT, PRIMARY KEY(src, tgt, text))")
        self._lock = threading.Lock()

    def sources(self):
        key = (self.cfg.get("deepl_key") or "").strip()
        if key and self.cfg.get("target_lang") != "th":   # DeepL 不一定有泰语
            yield "deepl", lambda *a: _deepl(*a, key)
        yield "google", _gtx
        yield "mymemory", _mymemory

    def cached(self, text, target, source="zh-CN"):
        key = (source, target, text)
        hit = self._cache.get(key)
        if hit is None and self._db:
            with self._lock:
                row = self._db.execute(
                    "SELECT result FROM translations WHERE src=? AND tgt=? "
                    "AND text=?", key).fetchone()
            if row:
                hit = self._cache[key] = row[0]
        return hit

    def translate(self, text, target, source="zh-CN"):
        hit = self.cached(text, target, source)
        if hit:
            return hit
        key = (source, target, text)
        with self._lock:                  # 同一句正在问,就等那一次的结果
            mine = key not in self._asking
            fut = self._asking.setdefault(key, Future())
        if not mine:
            return fut.result()
        res = None
        try:
            res = self._ask_sources(text, target, source)
            if res:
                self._remember(key, res)
        finally:
            with self._lock:
                del self._asking[key]
            fut.set_result(res)
        return res

    def _ask_sources(self, text, target, source):
        waiting = set()
        # 上次答得上来的排前面;自己填的密钥永远第一
        order = sorted(self.sources(),
                       key=lambda s: (s[0] != "deepl", s[0] != self._best))
        for name, fn in order:
            if self._resting.get(name, 0) > time.time():
                continue
            waiting.add(self._pool.submit(self._one, name, fn, text, target,
                                          source))
            res, waiting = self._first(waiting, HEDGE)
            if res:
                break
        else:
            res, _ = self._first(waiting, 9)
        return res

    @staticmethod
    def _first(futures, timeout):
        """等到第一个有用的结果;返回 (结果, 还没答的)。"""
        end = time.monotonic() + timeout
        while futures:
            done, futures = wait(futures, max(0, end - time.monotonic()),
                                 FIRST_COMPLETED)
            for f in done:
                if f.result():
                    return f.result(), futures
            if not done:
                break
        return None, futures

    def _one(self, name, fn, *args):
        try:
            res = (fn(*args) or "").strip()
            if res:
                self._best = name
            return res or None
        except RateLimited:
            self._resting[name] = time.time() + COOLDOWN
        except Exception:
            self._resting[name] = time.time() + 20
        return None

    def _remember(self, key, res):
        if len(self._cache) > 3000:
            self._cache.clear()
        self._cache[key] = res
        if self._db:
            with self._lock:
                self._db.execute("INSERT OR REPLACE INTO translations "
                                 "VALUES(?,?,?,?)", (*key, res))
                self._db.commit()


def translate_lines(lines, target, source="zh-CN"):
    """一次翻译多行,返回等长列表。行数对不上就对半拆开重试。"""
    if not lines:
        return []
    out = (_gtx("\n".join(lines), target, source) or "").split("\n")
    if len(out) == len(lines):
        return [clean_gloss(s, target) for s in out]
    if len(lines) == 1:
        return [clean_gloss(" ".join(out), target)]
    mid = len(lines) // 2
    return (translate_lines(lines[:mid], target, source)
            + translate_lines(lines[mid:], target, source))


def clean_gloss(s, target):
    s = s.strip().strip(".。!?！？;；,，\"“”«»").strip()
    if not s or CJK_RE.search(s) and target not in ("ja", "zh-CN"):
        return ""
    # 机翻把单词当句首处理,常多出一个大写;德语名词本来就大写,不动
    first = s.split()[0]
    if (target not in ("de", "zh-CN") and first[1:].islower()
            and not any(w[:1].isupper() for w in s.split()[1:])):
        s = s[0].lower() + s[1:]
    return s if len(s) <= 40 else ""


# ---------------------------------------------------------------- 词典

YOUDAO_BLOCKS = {"en": "ec", "fr": "fc", "ja": "jc", "ko": "kc"}


def dict_lookup(word, lang):
    """返回 (音标, 释义列表, 例句列表 [(外语, 中文)])。查不到就是空的。"""
    try:
        if lang in YOUDAO_BLOCKS:
            return _youdao(word, lang)
        return _wiktionary(word, lang)
    except Exception:
        return None, [], []


def _youdao(word, lang):
    params = {"q": word}
    if lang != "en":
        params["le"] = lang
    d = _session.get("https://dict.youdao.com/jsonapi", params=params,
                     timeout=6).json()
    phonetic, defs, examples = None, [], []
    entry = ((d.get(YOUDAO_BLOCKS[lang]) or {}).get("word") or [{}])[0]
    ph = [entry[k] for k in ("usphone", "ukphone", "phone") if entry.get(k)]
    if ph:
        phonetic = "/%s/" % ph[0]
    for tr in entry.get("trs", [])[:5]:
        senses = []
        for t in tr.get("tr", []):
            try:
                senses.append(t["l"]["i"][0])
            except (KeyError, IndexError, TypeError):
                pass
        if senses:
            defs.append((tr.get("pos", "") + " " + "；".join(senses)).strip())
    pairs = (d.get("blng_sents_part") or {}).get("sentence-pair") or []
    for sp in pairs[:2]:
        s, t = sp.get("sentence"), sp.get("sentence-translation")
        if s and t:
            examples.append((TAG_RE.sub("", s), TAG_RE.sub("", t)))
    return phonetic, defs, examples


def _wiktionary(word, lang):
    defs, examples = [], []
    for w in dict.fromkeys((word, word.lower())):
        r = _session.get(
            "https://en.wiktionary.org/api/rest_v1/page/definition/"
            + requests.utils.quote(w, safe=""), timeout=6)
        if r.status_code != 200:
            continue
        for grp in r.json().get(lang, [])[:3]:
            pos = grp.get("partOfSpeech", "")
            for df in grp.get("definitions", [])[:2]:
                txt = html.unescape(
                    TAG_RE.sub("", df.get("definition", ""))).strip()
                if txt and len(defs) < 4:
                    defs.append(("%s. %s" % (pos, txt)) if pos else txt)
                for ex in (df.get("parsedExamples") or [])[:1]:
                    s = TAG_RE.sub("", ex.get("example", "")).strip()
                    t = TAG_RE.sub("", ex.get("translation", "")).strip()
                    if s and len(examples) < 2:
                        examples.append((html.unescape(s), html.unescape(t)))
        if defs:
            break
    return None, defs, examples
