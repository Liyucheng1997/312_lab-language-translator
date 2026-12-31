# -*- coding: utf-8 -*-
"""外语发音。先用 Edge 的神经网络语音,不行再用 Google;读过的存在本地。"""
import asyncio
import hashlib
import os
import re

import requests

from . import config
from .translate import UA

VOICES = {"it": "it-IT-ElsaNeural", "en": "en-US-AriaNeural",
          "es": "es-ES-ElviraNeural", "fr": "fr-FR-DeniseNeural",
          "de": "de-DE-KatjaNeural", "pt": "pt-PT-RaquelNeural",
          "ja": "ja-JP-NanamiNeural", "ko": "ko-KR-SunHiNeural",
          "ru": "ru-RU-SvetlanaNeural", "th": "th-TH-PremwadeeNeural"}
CACHE = os.path.join(config.USER_DIR, "voice")
KEEP = 800


def fetch(text, lang):
    """返回 mp3 字节;失败返回 None。"""
    name = hashlib.sha1((lang + text).encode("utf-8")).hexdigest() + ".mp3"
    path = os.path.join(CACHE, name)
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        pass
    data = _edge(text, lang) or _google(text, lang)
    if data:
        os.makedirs(CACHE, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        _trim()
    return data


def _trim():
    files = [e for e in os.scandir(CACHE) if e.name.endswith(".mp3")]
    if len(files) > KEEP:
        files.sort(key=lambda e: e.stat().st_mtime)
        for e in files[:KEEP // 4]:
            os.remove(e.path)


def _edge(text, lang):
    try:
        import edge_tts

        async def run():
            out = b""
            async for part in edge_tts.Communicate(
                    text, VOICES[lang], rate="-8%").stream():
                if part["type"] == "audio":
                    out += part["data"]
            return out
        return asyncio.run(asyncio.wait_for(run(), 6)) or None
    except Exception:
        return None


def _tts_chunks(text, limit=180):
    parts = re.split(r"(?<=[。！？!?；;.,，\n])", text)
    chunks, cur = [], ""
    for p in parts:
        if len(cur) + len(p) > limit:
            if cur:
                chunks.append(cur)
            while len(p) > limit:
                chunks.append(p[:limit])
                p = p[limit:]
            cur = p
        else:
            cur += p
    chunks.append(cur)
    return [c for c in chunks if c.strip()][:10]


def _google(text, lang):
    audio = b""
    try:
        for chunk in _tts_chunks(text):
            r = requests.get(
                "https://translate.google.com/translate_tts",
                params={"ie": "UTF-8", "q": chunk, "tl": lang,
                        "client": "tw-ob"}, headers=UA, timeout=6)
            if r.status_code != 200 or not r.content:
                return None
            audio += r.content
    except Exception:
        return None
    return audio or None
