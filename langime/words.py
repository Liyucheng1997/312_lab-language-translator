# -*- coding: utf-8 -*-
"""本地词库:中文词 → 外语。候选标注和句子拆词都用它,不联网。"""
import os
import re

from . import config

CJK = re.compile(r"[\u4e00-\u9fff]+")
GENDER = re.compile(r" \([mfn]\)$")
# 拆词讲解时跳过的虚词和代词,只留值得学的词
SKIP = set("的 了 是 我 你 他 她 它 在 和 就 都 也 不 有 这 那 个 一 吗 呢 吧 啊 "
           "把 被 给 到 去 来 要 会 很 还 又 再 说 对 得 地 着 过 上 下 里 我们 "
           "你们 他们 一个 这个 那个 没有 就是 什么 怎么 可以 还是 不是".split())


def load_file(path):
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                p = line.rstrip("\r\n").split("\t")
                if len(p) >= 2 and p[1] and not line.startswith("#"):
                    out[p[0]] = p[1]
    except OSError:
        pass
    return out


class Glossary:
    def __init__(self, lang):
        self.lang = lang
        d = os.path.join(config.RES_DIR, "data")
        self.words = load_file(os.path.join(d, "glossary_%s.txt" % lang))
        self.words.update(load_file(
            os.path.join(d, "curated_%s.txt" % lang)))
        # 用户自己改过的译法,优先级最高
        self.words.update(load_file(self.user_path(lang)))
        self.maxlen = max((len(w) for w in self.words), default=1)

    @staticmethod
    def user_path(lang):
        return os.path.join(config.USER_DIR, "my_words_%s.txt" % lang)

    def get(self, zh):
        return self.words.get(zh)

    def publish(self, enabled=True):
        """写给输入法内核;首行变化时内核会自动重新读取。"""
        folder = os.path.join(config.RIME_DIR, "langime")
        if not os.path.isdir(config.RIME_DIR):
            return False
        os.makedirs(folder, exist_ok=True)
        words = self.words if enabled else {}
        body = "".join("%s\t%s\n" % kv for kv in words.items())
        head = "#%s %d %08x\n" % (self.lang, len(words),
                                  hash(body) & 0xffffffff)
        path = os.path.join(folder, "glossary.txt")
        with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            f.write(head + body)
        os.replace(path + ".tmp", path)
        return True

    def split(self, text):
        """把中文句子拆成词库里有的词,返回 [(中文, 外语)],按出现顺序去重。"""
        out, seen = [], set()
        for run in CJK.findall(text):
            for w in self._segment(run):
                tr = self.words.get(w)
                if tr and w not in SKIP and w not in seen:
                    seen.add(w)
                    out.append((w, tr))
        if any(len(w) > 1 for w, _ in out):      # 有词就不讲单字
            out = [x for x in out if len(x[0]) > 1]
        return out

    def _segment(self, run):
        n = len(run)
        best = [(0, 0)] * (n + 1)                # (代价, 词长)
        for i in range(n - 1, -1, -1):
            best[i] = (best[i + 1][0] + 1.6, 1)
            for k in range(1, min(self.maxlen, n - i) + 1):
                if run[i:i + k] in self.words:
                    cost = best[i + k][0] + (1.2 if k == 1 else 1.0)
                    if cost <= best[i][0]:
                        best[i] = (cost, k)
        i, res = 0, []
        while i < n:
            res.append(run[i:i + best[i][1]])
            i += best[i][1]
        return res


def speakable(tr):
    return GENDER.sub("", tr)
