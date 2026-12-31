# -*- coding: utf-8 -*-
"""语言学习输入法:打中文的同时学外语。

    python main.py            托盘常驻,配合小狼毫输入法工作
    python main.py --panel    学习记录和设置窗口
"""
import datetime
import sys
import threading
import traceback

from langime import config


def log_error(etype, value, tb):
    try:
        with open(config.LOG_PATH, "a", encoding="utf-8") as f:
            f.write("\n[%s]\n" % datetime.datetime.now())
            traceback.print_exception(etype, value, tb, file=f)
    except OSError:
        pass


if __name__ == "__main__":
    sys.excepthook = log_error
    threading.excepthook = lambda a: log_error(
        a.exc_type, a.exc_value, a.exc_traceback)
    if "--panel" in sys.argv:
        from langime.panel import run
    else:
        from langime.app import run
    run()
