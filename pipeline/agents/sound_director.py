"""sound_director：ホスト発話から動的に効果音キューを提案する役。

ホストの反応文に `play_sfx(tag, intensity)` 形式のツールコール風キューを埋め込める。
この役がコンテキストから候補を決め、judge のレート制限を経て採用する。
BGM／商用曲の自動再生はしない（Spotify 方針・自作音のみ）。
"""
from __future__ import annotations

import json
import re
from typing import List, Optional

from narrator.sound_library import SoundLibrary

from . import load_prompt

PLAY_SFX_RE = re.compile(
    r"play_sfx\(\s*['\"]?([a-zA-Z0-9_\u3040-\u30ff\u4e00-\u9fff]+)['\"]?\s*(?:,\s*([0-9]*\.?[0-9]+))?\s*\)",
    re.I,
)

# 文脈からタグを推測する簡易ルール（モック）
CONTEXT_HINTS = [
    (re.compile(r"踏み外|階段|ドスン|転ん"), ["thud", "impact"]),
    (re.compile(r"スヌーズ|目覚まし|ピピ|アラーム"), ["beep3", "alarm"]),
    (re.compile(r"冷蔵庫|カチャ|ドア|開け"), ["click", "fridge"]),
    (re.compile(r"ブーン|唸|モーター"), ["hum", "drone"]),
    (re.compile(r"ピンポーン|チャイム|ベル"), ["ding", "bell"]),
    (re.compile(r"了解|はい、|受け取り"), ["blip", "ack"]),
]


def strip_play_sfx(text: str) -> tuple:
    """本文から play_sfx(...) を抜き、残りの本文とキュー一覧を返す。"""
    cues = []
    for m in PLAY_SFX_RE.finditer(text or ""):
        tag = m.group(1)
        intensity = float(m.group(2)) if m.group(2) else None
        cues.append({"tag": tag, "intensity": intensity})
    cleaned = PLAY_SFX_RE.sub("", text or "")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    return cleaned, cues


class SoundDirector:
    def __init__(self, llm=None, library: Optional[SoundLibrary] = None):
        self.llm = llm
        self.library = library or SoundLibrary()
        self.system = ""
        try:
            self.system = load_prompt("sound_director")
        except OSError:
            self.system = "あなたはラジオ番組の音響監督です。効果音だけを提案し、商用曲は流しません。"
        if llm is not None:
            llm.register("sound_director", self.mock)

    def propose(self, *, host_text: str, listener_text: str = "", segment_title: str = "",
                mood: str = "neutral", seed: str = "") -> dict:
        """動的キュー案を返す。モックはルールベース。ライブ時は llm.complete 経由。"""
        payload = {
            "host_text": host_text,
            "listener_text": listener_text,
            "segment_title": segment_title,
            "mood": mood,
            "seed": seed,
        }
        if self.llm is not None:
            raw = self.llm.complete("sound_director", self.system, payload, 200)
            j = {}
            try:
                a, b = raw.index("{"), raw.rindex("}")
                j = json.loads(raw[a:b + 1])
            except (ValueError, json.JSONDecodeError):
                j = self._rule_propose(payload)
        else:
            j = self._rule_propose(payload)
        return self._normalize(j, host_text)

    def mock(self, p):
        return json.dumps(self._rule_propose(p), ensure_ascii=False)

    def _rule_propose(self, p) -> dict:
        blob = " ".join([p.get("host_text") or "", p.get("listener_text") or "", p.get("segment_title") or ""])
        cleaned, embedded = strip_play_sfx(p.get("host_text") or "")
        cues = list(embedded)
        if not cues:
            for rx, tags in CONTEXT_HINTS:
                if rx.search(blob):
                    cues.append({"tag": tags[0], "intensity": None})
                    break
        # 埋め込みが無いとき、反応が短くても軽い ack は出さない（judge が制限）。文脈一致時のみ。
        return {"cues": cues[:2], "host_text_clean": cleaned or (p.get("host_text") or ""), "reason": "keyword/tag"}

    def _normalize(self, j: dict, original_host: str) -> dict:
        cleaned, embedded = strip_play_sfx(original_host)
        cues = j.get("cues") or embedded
        resolved = []
        for c in cues[:3]:
            tag = c.get("tag") or c.get("id") or ""
            intensity = c.get("intensity")
            ev = self.library.resolve_play(tag, intensity)
            if ev:
                resolved.append(ev)
        return {
            "host_text": j.get("host_text_clean") or cleaned or original_host,
            "cues": resolved,
            "reason": j.get("reason") or "sound_director",
            "autoplay_music": False,
        }

    def enrich_reaction(self, reaction: str, *, listener_text="", segment_title="", mood="neutral", seed="") -> dict:
        """反応文を整形し、SFX イベント候補を付ける。"""
        proposal = self.propose(
            host_text=reaction,
            listener_text=listener_text,
            segment_title=segment_title,
            mood=mood,
            seed=seed,
        )
        return proposal
