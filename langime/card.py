# -*- coding: utf-8 -*-
"""跟在候选窗旁边的学习卡片。不抢焦点,打字时完全不用管它。"""
import re
import time
import tkinter as tk
from tkinter import font as tkfont

from . import winutil as wu
from .words import speakable

LIGHT = dict(bg="#ffffff", text="#1d1d1f", sub="#6e6e73", weak="#86868b",
             fill="#f0f0f3", hover="#e2e2e7", blue="#0071e3",
             tint="#e8f2fd", red="#d70015")
DARK = dict(bg="#1c1c1e", text="#f5f5f7", sub="#a1a1a6", weak="#8e8e93",
            fill="#2c2c2e", hover="#3a3a3c", blue="#409cff",
            tint="#12304d", red="#ff453a")
ZH_FONT = "Microsoft YaHei UI"
FOREIGN = "Segoe UI Variable Display Semib"


class Card:
    """app 提供: cfg, speak(text), lookup(word, 回调), copy(text), save_pos(pos)"""

    def __init__(self, root, app):
        self.root, self.app = root, app
        self.c = DARK if wu.dark_mode() else LIGHT
        self.scale = root.winfo_fpixels("1i") / 96.0
        self.width = int(360 * self.scale)
        self.visible = False
        self.mode = ""
        self.zh = self.tr = ""
        self.hide_at = None
        self.anchor = None
        self._xy = None
        self.drag = None
        self.hover = False

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)   # Tk 会按自己的记录改回置顶状态
        self.win.geometry("+-9000+-9000")
        self.win.configure(bg=self.c["bg"])
        self._build()
        # 先在屏幕外画一次,之后只用 SetWindowPos 显示/隐藏;
        # Tk 的 withdraw/deiconify 会把焦点从用户的输入框抢走
        self.win.update()
        self.hwnd = wu.user32.GetAncestor(self.win.winfo_id(), 2)
        wu.make_floating(self.hwnd, self.c is DARK)
        wu.hide(self.hwnd)

    # ---- 搭界面

    def px(self, n):
        return int(n * self.scale)

    def _label(self, parent, size, color, bold=False, **kw):
        return tk.Label(parent, bg=self.c["bg"], fg=self.c[color],
                        font=(ZH_FONT, size, "bold" if bold else "normal"),
                        bd=0, **kw)

    def _button(self, parent, text, command, primary=False):
        bg = self.c["blue"] if primary else self.c["fill"]
        fg = "#ffffff" if primary else self.c["text"]
        b = tk.Label(parent, text=text, bg=bg, fg=fg, font=(ZH_FONT, 10),
                     padx=self.px(14), pady=self.px(5), cursor="hand2")
        b.bind("<Button-1>", lambda e: command())
        if not primary:
            b.bind("<Enter>", lambda e: b.config(bg=self.c["hover"]))
            b.bind("<Leave>", lambda e: b.config(bg=bg))
        return b

    def _build(self):
        c, px = self.c, self.px
        body = tk.Frame(self.win, bg=c["bg"])
        body.pack(fill="both", expand=True, padx=px(16), pady=px(12))
        inner = self.width - 2 * px(16)

        self.zh_label = self._label(body, 10, "sub", anchor="w",
                                    justify="left", wraplength=inner)
        self.zh_label.pack(fill="x")

        self.font = tkfont.Font(self.win, (FOREIGN, 17))
        self.tr_text = tk.Text(
            body, bg=c["bg"], fg=c["text"], font=self.font, bd=0,
            highlightthickness=0, wrap="word", height=1, width=1,
            cursor="hand2", padx=0, pady=0, takefocus=0,
            spacing3=px(2))
        self.tr_text.pack(fill="x", pady=(px(3), 0))
        self.tr_text.tag_config("hot", foreground=c["blue"])
        self.tr_text.bind("<Motion>", self._tr_hover)
        self.tr_text.bind("<Leave>",
                          lambda e: self.tr_text.tag_remove("hot", "1.0",
                                                            "end"))
        self.tr_text.bind("<Button-1>", self._tr_click)
        self.tr_text.bind("<B1-Motion>", lambda e: "break")

        self.chips = tk.Frame(body, bg=c["bg"])
        self.detail = self._label(body, 10, "sub", anchor="w",
                                  justify="left", wraplength=inner)
        self.hint = self._label(body, 9, "weak", anchor="w")

        self.bar = tk.Frame(body, bg=c["bg"])
        self.say_btn = self._button(self.bar, "朗读", self._say, True)
        self.say_btn.pack(side="left")
        self.copy_btn = self._button(self.bar, "复制", self._copy)
        self.copy_btn.pack(side="left", padx=(px(8), 0))
        self._button(self.bar, "关闭", self.hide).pack(side="right")
        self._button(self.bar, "记录", self.app.open_panel).pack(
            side="right", padx=(0, px(8)))

        for w in (self.win, body, self.zh_label, self.chips, self.detail,
                  self.hint, self.bar):
            w.bind("<Button-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<ButtonRelease-1>", self._drag_end)
            w.bind("<Button-3>", self._menu)
        self.win.bind("<Enter>", lambda e: setattr(self, "hover", True))
        self.win.bind("<Leave>", self._leave)

    # ---- 给 Brain 用的接口

    def show(self, mode, zh, tr, chips, hint):
        self.mode, self.zh, self.tr = mode, zh, tr
        self.zh_label.config(text=zh)
        t = self.tr_text
        t.config(state="normal")
        t.delete("1.0", "end")
        t.insert("1.0", tr)
        t.config(state="disabled",
                 fg=self.c["blue" if mode in ("typing", "wait") else "text"])

        for w in (self.chips, self.detail, self.hint, self.bar):
            w.pack_forget()
        px = self.px
        if chips:
            self._fill_chips(chips[:8])
            self.chips.pack(fill="x", pady=(px(8), 0))
        if hint:
            self.hint.config(text=hint,
                             fg=self.c["red" if mode == "error" else "weak"])
            self.hint.pack(fill="x", pady=(px(6), 0))
        if mode in ("done", "lookup"):
            self.copy_btn.config(text="复制")
            self.bar.pack(fill="x", pady=(px(12), 0))
        self._refit()
        self.hide_at = None
        if mode == "wait":
            self.hide_later(12)
        elif mode != "typing":
            self.hide_later(self.app.cfg["card_seconds"]
                            * (3 if mode == "lookup" else 1))

    def show_detail(self, text):
        self.detail.config(text=text)
        self.detail.pack(fill="x", pady=(self.px(8), 0))
        if self.bar.winfo_manager():
            self.bar.pack_forget()
            self.bar.pack(fill="x", pady=(self.px(12), 0))
        self._refit()
        self.hide_later(self.app.cfg["card_seconds"] * 3)

    def hide_later(self, seconds=None):
        if seconds is None:
            seconds = self.app.cfg["card_seconds"]
        self.hide_at = time.monotonic() + seconds

    def hide(self):
        self.hide_at = None
        self.visible = False
        self.anchor = None
        wu.hide(self.hwnd)

    def tick(self):
        """主循环定时调用:跟着候选窗走,到点收起。"""
        if not self.visible:
            return
        if self.mode in ("typing", "wait") and not self.app.cfg["card_pos"]:
            self._place()
        if self.hide_at and not self.hover \
                and time.monotonic() > self.hide_at:
            self.hide()

    # ---- 布局

    def _refit(self):
        self.tr_text.config(height=min(8, self._lines(self.tr)))
        self.win.update_idletasks()
        self.height = self.win.winfo_reqheight()
        self.win.geometry("%dx%d" % (self.width, self.height))
        self.win.update_idletasks()
        self._xy = None                    # 每次有新内容都重新置顶
        self._place()

    def _lines(self, text):
        """译文要折成几行。自己按字宽算:窗口隐藏时 Tk 的行数不准。"""
        limit = self.width - 2 * self.px(16) - 2
        rows = 1
        used = 0
        for word in re.findall(r"[^\s\u0e00-\u9fff\uac00-\ud7af]+\s*"
                               r"|\s+|.", text):
            w = self.font.measure(word)
            if used and used + self.font.measure(word.rstrip()) > limit:
                rows, used = rows + 1, 0
            used += w
        return rows

    def _place(self):
        size = (self.width, self.height)
        pos = self.app.cfg["card_pos"]
        if pos:
            l, t, r, b = wu.work_area(*pos)
            xy = (max(l, min(pos[0], r - size[0])),
                  max(t, min(pos[1], b - size[1])))
        else:
            if self.mode in ("typing", "wait", "lookup") or not self.anchor:
                rect = wu.candidate_rect() if self.mode != "lookup" else None
                if rect:
                    self.anchor = rect
                elif not self.anchor or self.mode == "lookup":
                    p = self.root.winfo_pointerxy()
                    self.anchor = ((wu.caret_rect() if self.mode != "lookup"
                                    else None)
                                   or (p[0], p[1] - 10, p[0], p[1] + 16))
            xy = wu.place_beside(self.anchor, size,
                                 wu.work_area(*self.anchor[:2]))
        if not self.visible or xy != self._xy:
            self._xy = xy
            wu.show_at(self.hwnd, *xy)
        self.visible = True

    def _fill_chips(self, pairs):
        for w in self.chips.winfo_children():
            w.destroy()
        px, limit = self.px, self.width - 2 * self.px(16)
        row, used = None, limit + 1
        for zh, tr in pairs:
            chip = tk.Frame(self.chips, bg=self.c["tint"], cursor="hand2")
            for text, color, font in (
                    (tr, "blue", ("Segoe UI Semibold", 10)),
                    (zh, "sub", (ZH_FONT, 9))):
                tk.Label(chip, text=text, bg=self.c["tint"],
                         fg=self.c[color], font=font, bd=0).pack(
                             side="left", padx=(px(8), px(2)) if
                             color == "blue" else (px(2), px(8)),
                             pady=px(3))
            chip.update_idletasks()
            need = chip.winfo_reqwidth() + px(6)
            if used + need > limit + px(6):
                row = tk.Frame(self.chips, bg=self.c["bg"])
                row.pack(fill="x", pady=(0, px(5)))
                used = 0
            used += need
            chip.pack(in_=row, side="left", padx=(0, px(6)))
            chip.lift()
            for w in (chip, *chip.winfo_children()):
                w.bind("<Button-1>", lambda e, t=tr, z=zh:
                       self._word(t, z))

    # ---- 点击

    def _word_at(self, e):
        t = self.tr_text
        i = t.index("@%d,%d" % (e.x, e.y))
        a, b = t.index(i + " wordstart"), t.index(i + " wordend")
        word = t.get(a, b).strip()
        return (a, b, word) if re.search(r"[^\W\d_]", word) else None

    def _tr_hover(self, e):
        self.tr_text.tag_remove("hot", "1.0", "end")
        hit = self._word_at(e)
        if hit:
            self.tr_text.tag_add("hot", hit[0], hit[1])

    def _tr_click(self, e):
        hit = self._word_at(e)
        if hit:
            self._word(hit[2])
        return "break"

    def _word(self, word, zh=""):
        word, sentence = speakable(word), self.zh
        self.app.speak(word)

        def show(text):
            if self.visible and self.zh == sentence:   # 没有换成别的内容
                self.show_detail(text)
        self.app.lookup(word, zh, show)

    def _say(self):
        self.app.speak(speakable(self.tr))
        self.hide_later()

    def _copy(self):
        self.app.copy(speakable(self.tr))
        self.copy_btn.config(text="已复制")
        self.hide_later()

    def _leave(self, e):
        if not self._xy:
            return
        x, y = self.root.winfo_pointerxy()
        r = self._xy + (self._xy[0] + self.width, self._xy[1] + self.height)
        self.hover = r[0] <= x < r[2] and r[1] <= y < r[3]
        if not self.hover and self.hide_at:
            self.hide_at = max(self.hide_at, time.monotonic() + 1.5)

    # ---- 拖动:拖到哪就固定在哪,右键可恢复跟随

    def _drag_start(self, e):
        self.drag = (e.x_root - self._xy[0], e.y_root - self._xy[1], False)

    def _drag_move(self, e):
        if not self.drag:
            return
        x, y = e.x_root - self.drag[0], e.y_root - self.drag[1]
        if not self.drag[2] and abs(x - self._xy[0]) \
                + abs(y - self._xy[1]) < 6:
            return
        self.drag = (*self.drag[:2], True)
        self._xy = (x, y)
        wu.show_at(self.hwnd, x, y)

    def _drag_end(self, e):
        if self.drag and self.drag[2]:
            self.app.save_pos(list(self._xy))
        self.drag = None

    def _menu(self, e):
        m = tk.Menu(self.win, tearoff=0, font=(ZH_FONT, 10))
        if self.app.cfg["card_pos"]:
            m.add_command(label="恢复跟随候选框", command=self._follow)
        m.add_command(label="学习记录和设置", command=self.app.open_panel)
        m.add_command(label="关闭卡片", command=self.hide)
        m.tk_popup(e.x_root, e.y_root)

    def _follow(self):
        self.app.save_pos(None)
        self.hide()
