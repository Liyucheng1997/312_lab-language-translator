# -*- coding: utf-8 -*-
"""朗读。MCI 必须在有消息循环的主线程里播放。"""
import ctypes
import os
import tempfile

_mci = ctypes.windll.winmm.mciSendStringW
_n = 0


def play(data):
    global _n
    stop()
    _n = (_n + 1) % 4                   # 轮换文件名,避开上一段还没释放的文件
    path = os.path.join(tempfile.gettempdir(), "langime_tts%d.mp3" % _n)
    with open(path, "wb") as f:
        f.write(data)
    _mci('open "%s" type mpegvideo alias langime' % path, None, 0, None)
    _mci("play langime", None, 0, None)


def stop():
    _mci("close langime", None, 0, None)
