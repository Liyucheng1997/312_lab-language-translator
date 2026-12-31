# -*- coding: utf-8 -*-
"""不联网、不碰键盘鼠标的测试: python -m unittest discover tests"""
import os
import sys
import tempfile
import threading
import time
import unittest

TMP = tempfile.mkdtemp()
os.environ["LANGIME_USER_DIR"] = os.path.join(TMP, "user")
os.environ["LANGIME_RIME_DIR"] = os.path.join(TMP, "rime")
os.makedirs(os.environ["LANGIME_RIME_DIR"])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langime import config, store, translate, winutil     # noqa: E402
from langime.brain import Brain                           # noqa: E402
from langime.words import Glossary, speakable             # noqa: E402


class FakeCard:
    def __init__(self):
        self.log = []

    def show(self, mode, zh, tr, chips, hint):
        self.log.append((mode, zh, tr))

    def hide_later(self, s=None):
        pass

    def hide(self):
        self.log.append(("hide",))


class FakeTr:
    def __init__(self):
        self.calls, self.delay, self.cache = [], 0, {}

    def cached(self, text, lang):
        return self.cache.get(text)

    def translate(self, text, target, source="zh-CN"):
        self.calls.append(text)
        time.sleep(self.delay)
        self.cache[text] = "IT(%s)" % text
        return self.cache[text]


class BrainTest(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(config.DEFAULTS)
        self.db = store.connect()
        self.db.execute("DELETE FROM sentences")
        self.db.execute("DELETE FROM words")
        self.db.commit()
        self.addCleanup(self.db.close)
        self.card, self.tr, self.q = FakeCard(), FakeTr(), []
        self.win = [1, "WeChat.exe"]
        self.b = Brain(self.cfg, Glossary("it"), self.tr, self.db, self.card,
                       self.q.append, foreground=lambda: tuple(self.win))

    def run_for(self, sec):
        end = time.monotonic() + sec
        while time.monotonic() < end:
            self.b.tick()
            while self.q:
                self.q.pop(0)()
            time.sleep(0.005)

    def sentences(self):
        return self.db.execute("SELECT zh,tr FROM sentences").fetchall()

    def test_word_needs_no_network(self):
        self.b.on_event("C", "苹果")
        self.assertEqual(self.card.log[-1], ("typing", "苹果", "la mela"))
        self.run_for(0.4)
        self.assertEqual(self.tr.calls, [])

    def test_fast_typing_sends_one_request(self):
        for t in ("今天天", "今天天气很", "今天天气很好啊"):
            self.b.on_event("C", t)
            self.run_for(0.05)
        self.run_for(0.7)
        self.assertEqual(self.tr.calls, ["今天天气很好啊"])

    def test_pieces_become_one_sentence(self):
        for t in ("今天天气很好", "，", "我们去海边吧"):
            self.b.on_event("C", t)
            self.b.on_event("M", t)
            self.b.on_event("X", "")
        self.b.on_event("M", "。")
        self.run_for(0.4)
        s = "今天天气很好，我们去海边吧。"
        self.assertEqual(self.card.log[-1][:2], ("done", s))
        self.assertEqual(self.sentences(), [(s, "IT(%s)" % s)])
        words = {r[0] for r in self.db.execute("SELECT zh FROM words")}
        self.assertLessEqual({"今天", "天气", "海边"}, words)

    def test_enter_and_backspace(self):
        self.b.on_event("M", "我们走吧呀")
        self.b.on_event("K", "BackSpace")
        self.b.on_event("K", "Return")
        self.run_for(0.4)
        self.assertEqual([z for z, _ in self.sentences()], ["我们走吧"])

    def test_other_window_starts_new_sentence(self):
        self.b.on_event("M", "这是第一句话")
        self.win[0] = 2
        self.b.on_event("M", "这是第二句话")
        self.b.on_event("K", "Return")
        self.run_for(0.4)
        self.assertEqual({z for z, _ in self.sentences()},
                         {"这是第一句话", "这是第二句话"})

    def test_late_result_does_not_overwrite(self):
        self.tr.delay = 0.3
        self.b.on_event("C", "今天天气真不错呀")
        self.run_for(0.5)
        self.b.on_event("C", "苹果")
        self.run_for(0.5)
        self.assertEqual(self.card.log[-1][1], "苹果")

    def test_paused_and_skipped_apps_send_nothing(self):
        self.cfg["skip_apps"] = ["wechat.EXE"]
        self.b.on_event("C", "这是我的秘密内容")
        self.b.on_event("M", "这是我的秘密内容。")
        self.cfg["skip_apps"] = []
        self.b.paused = True
        self.b.on_event("M", "这也是秘密内容。")
        self.run_for(0.5)
        self.assertEqual((self.tr.calls, self.card.log), ([], []))

    def test_ask_answers_in_time(self):
        self.assertEqual(self.b.ask("苹果"), "la mela")
        self.tr.delay = 2
        t = time.monotonic()
        self.assertIsNone(self.b.ask("这句话翻译得很慢"))
        self.assertLess(time.monotonic() - t, 1.0)

    def test_tab_commit_is_recorded(self):
        self.b.on_event("F", "我们明天见面吧 => Vediamoci domani")
        self.assertEqual(self.sentences(),
                         [("我们明天见面吧", "Vediamoci domani")])


class SmallParts(unittest.TestCase):
    def test_glossary_publish(self):
        g = Glossary("it")
        g.publish()
        path = os.path.join(config.RIME_DIR, "langime", "glossary.txt")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("#it "))
        self.assertIn("\n图书馆\tla biblioteca\n", text)

    def test_placement_stays_on_screen(self):
        area = (0, 0, 1920, 1040)
        for anchor in ((100, 100, 300, 300), (1800, 900, 1915, 1035),
                       (0, 0, 200, 1040), (1700, 10, 1920, 1030)):
            x, y = winutil.place_beside(anchor, (360, 200), area)
            self.assertTrue(0 <= x <= 1920 - 360 and 0 <= y <= 1040 - 200,
                            (anchor, x, y))
            ax1, ay1, ax2, ay2 = anchor
            self.assertTrue(x >= ax2 or x + 360 <= ax1 or y >= ay2
                            or y + 200 <= ay1, ("盖住候选窗", anchor, x, y))

    def test_clean_gloss(self):
        self.assertEqual(translate.clean_gloss("Biblioteca.", "it"),
                         "biblioteca")
        self.assertEqual(translate.clean_gloss("WeChat", "it"), "WeChat")
        self.assertEqual(translate.clean_gloss("Haus", "de"), "Haus")

    def test_parallel_setting_changes_are_all_kept(self):
        want = {"card_seconds": 10, "auto_speak": True, "gloss": False,
                "skip_apps": ["a.exe"], "deepl_key": "k", "live_card": False}
        ts = [threading.Thread(target=config.update, args=({k: v},))
              for k, v in want.items()]
        [t.start() for t in ts]
        [t.join() for t in ts]
        got = config.load()
        self.assertEqual({k: got[k] for k in want}, want)

    def test_speakable(self):
        self.assertEqual(speakable("école (f)"), "école")

    def test_source_fallback(self):
        t = translate.Translator()

        def limited(*a):
            raise translate.RateLimited()
        t.sources = lambda: [("a", limited), ("b", lambda *a: "ok")]
        self.assertEqual(t.translate("你好吗", "it"), "ok")
        self.assertGreater(t._resting["a"], time.time() + 60)

    def test_slow_source_is_overtaken(self):
        t = translate.Translator()
        t.sources = lambda: [("a", lambda *a: time.sleep(4) or "slow"),
                             ("b", lambda *a: "fast")]
        start = time.monotonic()
        self.assertEqual(t.translate("你好吗", "it"), "fast")
        self.assertLess(time.monotonic() - start, 2.5)

    def test_same_sentence_is_asked_once(self):
        t, calls = translate.Translator(), []

        def ask(*a):
            calls.append(a)
            time.sleep(0.2)
            return "ciao"
        t.sources = lambda: [("a", ask)]
        got = []
        ts = [threading.Thread(target=lambda: got.append(
            t.translate("你好吗", "it"))) for _ in range(5)]
        [x.start() for x in ts]
        [x.join() for x in ts]
        self.assertEqual((len(calls), got), (1, ["ciao"] * 5))

    def test_cache_survives_restart(self):
        path = os.path.join(TMP, "cache.db")
        t = translate.Translator(db_path=path)
        t.sources = lambda: [("a", lambda *a: "ciao")]
        t.translate("你好吗", "it")
        t2 = translate.Translator(db_path=path)
        t2.sources = lambda: []
        self.assertEqual(t2.translate("你好吗", "it"), "ciao")


if __name__ == "__main__":
    unittest.main()
