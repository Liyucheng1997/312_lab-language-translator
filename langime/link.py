# -*- coding: utf-8 -*-
"""和输入法内核(rime/lua/langime_*.lua)之间的命名管道。"""
import threading
import time
import _winapi

EVENTS = r"\\.\pipe\langime-events"
ASK = r"\\.\pipe\langime-ask"
CONTROL = r"\\.\pipe\langime-control"
MAX_INSTANCES = 8


def _serve(name, on_client):
    def loop():
        while True:
            try:
                h = _winapi.CreateNamedPipe(
                    name, _winapi.PIPE_ACCESS_DUPLEX, _winapi.PIPE_WAIT,
                    MAX_INSTANCES, 65536, 65536, 0, _winapi.NULL)
            except OSError:
                time.sleep(1)
                continue
            try:
                try:
                    _winapi.ConnectNamedPipe(h)
                except OSError as e:
                    if e.winerror != 535:         # 535 = 客户端已经连上
                        raise
                on_client(h)
            except OSError:
                pass
            finally:
                _winapi.CloseHandle(h)
    # 两个线程轮流等连接,一个正忙时另一个能立即接上
    for _ in range(2):
        threading.Thread(target=loop, daemon=True).start()


def _lines(h):
    buf = b""
    while True:
        data, _ = _winapi.ReadFile(h, 4096)
        if not data:
            return
        buf += data
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            yield line.decode("utf-8", "replace").rstrip("\r")


def listen_events(callback, name=EVENTS):
    def client(h):
        for line in _lines(h):
            kind, _, text = line.partition("\t")
            callback(kind, text)
    _serve(name, client)


def listen_ask(answer):
    """answer(中文) -> 译文;必须在一秒内返回,否则会卡住用户打字。"""
    def client(h):
        for line in _lines(h):
            reply = (answer(line) or "").replace("\n", " ")
            _winapi.WriteFile(h, (reply + "\n").encode("utf-8"))
            return_after_read(h)
            return

    def return_after_read(h):
        try:
            _winapi.ReadFile(h, 1)     # 等对方读完关闭,免得回复被丢弃
        except OSError:
            pass
    _serve(ASK, client)


def send_control(kind, text=""):
    """记录/设置窗口 → 主程序。主程序没开时返回 False。"""
    try:
        with open(CONTROL, "r+b", buffering=0) as f:
            f.write(("%s\t%s\n" % (kind, text)).encode("utf-8"))
        return True
    except OSError:
        return False
