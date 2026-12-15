"""会話から小さなリスナー好みプロファイルを組み立てる。

mood / language(JA|EN|KO) / 言及されたアーティスト。個人名・メール・電話・URLは入れない。
「覚えないで」でプロファイルを捨てる。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import List, Optional

from .music import CATALOG, LANG_ORDER, MOODS

PII_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://|\d{2,4}-\d{2,4}-\d{3,4}|\d{10,}")
NAME_HINT_RE = re.compile(r"(?:私|わたし)?(?:の名前は|は)\s*([一-龥ぁ-んァ-ヶA-Za-z]{2,12})(?:です|だよ|だ)")
FORGET_RE = re.compile(r"覚えないで|/forget", re.I)

# 言語ヒント
LANG_HINTS = {
    "ja": re.compile(r"日本語|邦楽|J-?POP|じぇいぽっぷ", re.I),
    "en": re.compile(r"英語|洋楽|English|Anglo", re.I),
    "ko": re.compile(r"韓国語|韓流|K-?POP|케이팝|korean", re.I),
}

# より具体的なムードを先に判定（「静かな夜」が calm に吸われないように）
MOOD_HINTS = [
    (re.compile(r"夜|深夜|ネオン|月"), "night"),
    (re.compile(r"朝|モーニング|起床|スヌーズ"), "morning"),
    (re.compile(r"晴|陽気|明るい|ぽかぽか"), "sunny"),
    (re.compile(r"元気|アップ|ノリ|ダンス"), "upbeat"),
    (re.compile(r"懐かしい|昔|レトロ|ノスタル"), "nostalgic"),
    (re.compile(r"落ち着|静か|穏やか|やすら"), "calm"),
]

# カタログからアーティスト名・曲名を拾う
_ARTISTS = sorted({c[1] for c in CATALOG}, key=len, reverse=True)
_TITLES = sorted({c[0] for c in CATALOG}, key=len, reverse=True)


@dataclass
class TasteProfile:
    mood: str = "calm"
    languages: List[str] = field(default_factory=lambda: ["ja", "en", "ko"])
    likes: List[str] = field(default_factory=list)       # 曲名 or アーティスト（公開カタログ内のみ）
    artists: List[str] = field(default_factory=list)
    opted_out: bool = False
    notes: List[str] = field(default_factory=list)

    def to_music_profile(self) -> dict:
        if self.opted_out:
            return {"languages": list(LANG_ORDER), "likes": []}
        langs = [l for l in self.languages if l in LANG_ORDER] or list(LANG_ORDER)
        likes = list(dict.fromkeys(self.likes + self.artists))
        return {"languages": langs, "likes": likes, "mood": self.mood}

    def to_dict(self):
        return asdict(self)


class TasteBuilder:
    """発話を流し込んで TasteProfile を更新する。"""

    def __init__(self, profile: Optional[TasteProfile] = None):
        self.profile = profile or TasteProfile()

    def observe(self, text: str) -> TasteProfile:
        t = (text or "").strip()
        if not t:
            return self.profile
        if FORGET_RE.search(t):
            self.profile = TasteProfile(opted_out=True, notes=["覚えないで"])
            return self.profile
        if self.profile.opted_out:
            return self.profile
        if PII_RE.search(t) or NAME_HINT_RE.search(t):
            # 個人情報らしきものはプロファイルに入れない（発話自体はホストが処理）
            self.profile.notes.append("pii_skipped")
            return self.profile
        for lang, rx in LANG_HINTS.items():
            if rx.search(t):
                # 明示された言語を先頭へ（既にリストにあっても上げる）
                langs = [lang] + [x for x in self.profile.languages if x != lang]
                self.profile.languages = langs
        for rx, mood in MOOD_HINTS:
            if rx.search(t) and mood in MOODS:
                self.profile.mood = mood
                break
        for artist in _ARTISTS:
            if artist.lower() in t.lower() or artist in t:
                if artist not in self.profile.artists:
                    self.profile.artists.append(artist)
                if artist not in self.profile.likes:
                    self.profile.likes.append(artist)
        for title in _TITLES:
            if title in t and title not in self.profile.likes:
                self.profile.likes.append(title)
        return self.profile

    def forget(self):
        self.profile = TasteProfile(opted_out=True, notes=["覚えないで"])
        return self.profile
