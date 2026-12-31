# -*- coding: utf-8 -*-
"""生成「中文词 → 外语」本地词库 data/glossary_<语言>.txt。

    python tools/build_glossary.py <雾凇词库目录 cn_dicts> <缓存目录>

为什么不直接机翻单词: 单词没有上下文,机翻会经英语选错义项
(招标→tender→tenero"嫩的"、债券→bond→legame"纽带")。所以:
  1. 按词频取常用中文词,用 Google 得到对应的英语词头;
  2. 批量读英文维基词典的翻译表 —— 表是按义项对齐的,同一义项下的中文和
     意大利语才算一对,还带阴阳性,可以配冠词;
  3. 维基词典没有的词留空,宁缺毋错(英语例外,中译英不经过第三种语言);
  4. data/curated_<语言>.txt 里手工写的优先级最高。
维基词典内容以 CC BY-SA 4.0 授权。各步都有缓存,可中断续跑。
"""
import json
import os
import re
import sys
import time
from collections import defaultdict

import requests
from opencc import OpenCC

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from langime.translate import translate_lines, RateLimited   # noqa: E402

LANGS = ["it", "en", "es", "fr", "de", "pt", "ja", "ko", "ru", "th"]
WORDS, CHARS, HEADS = 14000, 1800, 6000
API = "https://en.wiktionary.org/w/api.php"
UA = {"User-Agent": "LangGlossaryBuilder/1.0 "
                    "(offline vocabulary for language learners)"}
t2s = OpenCC("t2s")


def top_words(dict_dir):
    seen = {}
    for name, limit, cap in (("8105.dict.yaml", 1, CHARS),
                             ("base.dict.yaml", 4, WORDS)):
        rows, body = [], False
        for line in open(os.path.join(dict_dir, name), encoding="utf-8"):
            line = line.rstrip("\n")
            if line == "...":
                body = True
                continue
            p = line.split("\t")
            if (body and len(p) >= 3 and p[2].isdigit()
                    and len(p[0]) <= limit
                    and re.fullmatch(r"[\u4e00-\u9fff]+", p[0])):
                rows.append((int(p[2]), p[0]))
        for w, t in sorted(rows, reverse=True):
            if cap <= 0:
                break
            if t not in seen:
                seen[t] = w
                cap -= 1
    return seen


def mt(words, lang, cache_dir):
    """机翻一批词,带缓存。"""
    path = os.path.join(cache_dir, "mt_%s.json" % lang)
    cache = json.load(open(path, encoding="utf-8")) \
        if os.path.exists(path) else {}
    todo = [w for w in words if w not in cache]
    wait, i = 0.6, 0
    while i < len(todo):
        batch = todo[i:i + 180]
        try:
            res = translate_lines(batch, lang)
        except RateLimited:
            wait *= 3
            if wait > 60:
                print(lang, "一直被限流,先用已有的", flush=True)
                break
            time.sleep(wait)
            continue
        except requests.RequestException:
            time.sleep(3)
            continue
        cache.update(zip(batch, res))
        i += len(batch)
        json.dump(cache, open(path, "w", encoding="utf-8"),
                  ensure_ascii=False)
        time.sleep(wait)
    print("机翻", lang, len(cache), flush=True)
    return cache


T_RE = re.compile(r"\{\{t{1,2}\+?(?:-check|-simple)?\|([a-z\-]+)\|([^{}]*)\}\}")
BLOCK_RE = re.compile(r"\{\{trans-top(.*?)\{\{trans-bottom", re.S)


def parse_page(title, text):
    head = title.split("/")[0]
    for block in BLOCK_RE.findall(text):
        zh, tr = [], defaultdict(list)
        for lang, rest in T_RE.findall(block):
            parts = rest.split("|")
            term = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1",
                          parts[0]).strip()
            if not term:
                continue
            if lang in ("cmn", "zh"):
                s = t2s.convert(term)
                if re.fullmatch(r"[\u4e00-\u9fff]{1,6}", s) and s not in zh:
                    zh.append(s)
            elif lang in LANGS:
                g = "".join(sorted(p for p in parts[1:]
                                   if p in ("m", "f", "n", "m-p", "f-p")))
                tr[lang].append([term, g])
        if zh:
            tr["en"] = [[head, ""]]
            yield {"zh": zh, "tr": tr}


def fetch(titles):
    """取一批页面的翻译表;返回 (表, 需要另取的子页)。遵守服务器的限流要求。"""
    for attempt in range(8):
        try:
            r = requests.get(API, params={
                "action": "query", "prop": "revisions", "rvprop": "content",
                "rvslots": "main", "titles": "|".join(titles),
                "format": "json", "formatversion": 2, "maxlag": 5},
                headers=UA, timeout=90)
            if r.status_code == 429 or "error" in r.text[:12]:
                time.sleep(int(r.headers.get("retry-after") or 10) + 2)
                continue
            tables, more = [], []
            for p in r.json()["query"]["pages"]:
                if p.get("revisions"):
                    txt = p["revisions"][0]["slots"]["main"]["content"]
                    tables.extend(parse_page(p["title"], txt))
                    if "see translation subpage" in txt:   # 常用词放在子页
                        more.append(p["title"] + "/translations")
            return tables, more
        except (requests.RequestException, ValueError, KeyError):
            time.sleep(5)
    return None, []


def wiktionary(heads, cache_dir):
    path = os.path.join(cache_dir, "wikt.jsonl")
    done, tables, todo = set(), [], []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            d = json.loads(line)
            done.update(d["titles"])
            tables.extend(d["tables"])
            todo.extend(d.get("more", []))
    todo = [t for t in todo + heads if t not in done]
    print("维基词典待取", len(todo), "页", flush=True)
    with open(path, "a", encoding="utf-8") as f:
        while todo:
            batch, todo = todo[:50], todo[50:]
            tb, more = fetch(batch)
            if tb is None:
                print("取不到,先用已有的;稍后可续跑", flush=True)
                break
            f.write(json.dumps({"titles": batch, "tables": tb, "more": more},
                               ensure_ascii=False) + "\n")
            f.flush()
            tables.extend(tb)
            todo = more + todo
            print("  剩余", len(todo), flush=True)
            time.sleep(2)
    print("翻译表", len(tables), flush=True)
    return tables


# ---------------------------------------------------------------- 冠词

def with_article(term, g, lang):
    """单个名词带上定冠词,顺便记住阴阳性。"""
    if not g or " " in term or term[:1].isupper() and lang != "de":
        return term
    low = term.lower()
    vowel = low[0] in "aeiouàèéìòùâêîôûáíóú"
    if lang == "it":
        lo = bool(re.match(r"(s[^aeiou]|z|gn|ps|pn|x|y|i[aeou])", low))
        if g == "m":
            return ("lo " if lo else "l'" if vowel else "il ") + term
        if g == "f":
            return ("l'" if vowel else "la ") + term
        if g == "m-p":
            return ("gli " if lo or vowel else "i ") + term
        if g == "f-p":
            return "le " + term
    elif lang == "es" and g in ("m", "f"):
        el = g == "m" or re.match(r"(agua|águila|alma|área|arma|hambre|aula)$",
                                  low)
        return ("el " if el else "la ") + term
    elif lang == "pt" and g in ("m", "f"):
        return ("o " if g == "m" else "a ") + term
    elif lang == "fr" and g in ("m", "f"):
        if vowel or low[0] == "h":
            return term + " (%s)" % g
        return ("le " if g == "m" else "la ") + term
    elif lang == "de" and g in ("m", "f", "n") and term[:1].isupper():
        return {"m": "der ", "f": "die ", "n": "das "}[g] + term
    return term


def norm(s):
    return re.sub(r"^(il |lo |la |l'|i |gli |le |el |los |las |the |to |a |an "
                  r"|der |die |das |o |os |as )", "", s.lower()).strip()


def main():
    dict_dir, cache = sys.argv[1], sys.argv[2]
    os.makedirs(cache, exist_ok=True)
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    freq = top_words(dict_dir)
    words = sorted(freq, key=lambda t: -freq[t])
    en = mt(words, "en", cache)
    heads = {}
    for w in words:
        h = norm(en.get(w) or "")
        if h and re.fullmatch(r"[a-z][a-z'\- ]{0,24}", h) \
                and h.count(" ") <= 2:
            heads[h] = 1
            if (en.get(w) or "")[:1].isupper() or freq[w] and len(w) > 1:
                heads.setdefault(h.capitalize(), 1) if w[-1] in \
                    "国洲京海市省州岛人语文月日节教江河山" else None
    tables = wiktionary(list(heads)[:HEADS], cache)
    for lang in LANGS:
        out = merge(lang, tables, en, freq)
        path = os.path.join(ROOT, "data", "glossary_%s.txt" % lang)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# 中文→%s  译文来自英文维基词典翻译表 (CC BY-SA 4.0)\n" % lang)
            f.writelines("%s\t%s\n" % (z, out[z]) for z in
                         sorted(out, key=lambda z: -freq.get(z, 0)))
        print(lang, len(out), flush=True)


def is_noun(tr):
    """德语名词首字母大写,拿同一义项下的德语来判断是不是名词。"""
    de = [t for t, _ in tr.get("de", []) if t[:1].isalpha()]
    return bool(de) and all(t[0].isupper() for t in de)


def merge(lang, tables, en, freq):
    score = defaultdict(lambda: defaultdict(float))
    for tb in tables:
        terms = tb["tr"].get(lang) or []
        head = tb["tr"]["en"][0][0].lower()
        noun = is_noun(tb["tr"])
        for zi, zh in enumerate(tb["zh"]):
            # 这个中文词的英语对应正好是这一页的词头,说明义项最贴近
            near = 3.0 if norm(en.get(zh) or "") == head else 1.0
            for ti, (term, g) in enumerate(terms):
                if len(term) > 32 or term[0] in "-—" or CJK_LEFT.search(term) and lang != "ja":
                    continue
                show = with_article(term, g, lang) if noun else term
                score[zh][show] += near / (1 + zi) / (1 + ti)
    out = {}
    for zh, cand in score.items():
        best = max(cand, key=cand.get)
        # 词频表里没有的多半是生僻词,证据又弱就不要
        if zh in freq or cand[best] >= 1:
            out[zh] = best
    if lang == "en":             # 中→英没有经过第三种语言,机翻可以直接补
        for zh, t in en.items():
            if t and len(t) <= 28 and zh not in out:
                out[zh] = t
    return out


CJK_LEFT = re.compile(r"[\u4e00-\u9fff{}\[\]=<>]")


if __name__ == "__main__":
    main()
