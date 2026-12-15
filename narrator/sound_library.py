"""タグ付き効果音ライブラリと照合インタフェース。

v1 はキーワード／タグ照合。埋め込みや意味検索に差し替えられるよう Matcher 抽象を置く。
ネットワークには触れない。商用ストリーミング音源は扱わない。
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LIBRARY = ROOT / "assets" / "sfx_library.json"


@dataclass
class SfxEntry:
    id: str
    file: str
    tags: List[str]
    keywords: List[str]
    mood: List[str]
    duration_sec: float
    intensity_default: float = 0.5

    def to_dict(self):
        return asdict(self)

    @property
    def url(self):
        return f"/assets/{self.file}" if self.file else None


class SoundMatcher(ABC):
    """照合の差し替え口。KeywordTagMatcher → 将来 EmbeddingMatcher など。"""

    @abstractmethod
    def match(self, query: str, *, tags: Iterable[str] = (), mood: Optional[str] = None, limit: int = 3) -> List[SfxEntry]:
        raise NotImplementedError


class KeywordTagMatcher(SoundMatcher):
    """タグ一致・キーワード部分一致・ムード一致でスコアする単純照合。"""

    def __init__(self, entries: List[SfxEntry]):
        self.entries = list(entries)

    def match(self, query: str, *, tags: Iterable[str] = (), mood: Optional[str] = None, limit: int = 3) -> List[SfxEntry]:
        q = (query or "").strip().lower()
        want_tags = {t.lower() for t in tags if t}
        scored = []
        for e in self.entries:
            score = 0
            for kw in e.keywords:
                if kw and kw.lower() in q:
                    score += 3
            for t in e.tags:
                if t.lower() in want_tags:
                    score += 4
                if t.lower() in q:
                    score += 2
            if mood and mood.lower() in [m.lower() for m in e.mood]:
                score += 1
            if e.id.lower() == q or e.id.lower() in q.split():
                score += 5
            if score > 0:
                scored.append((score, e))
        scored.sort(key=lambda x: (-x[0], x[1].id))
        return [e for _, e in scored[:limit]]


class SoundLibrary:
    """SFX カタログの読み込みと Matcher の窓口。"""

    def __init__(self, path=None, matcher: Optional[SoundMatcher] = None):
        self.path = Path(path) if path else DEFAULT_LIBRARY
        self.entries = self._load(self.path)
        self.by_id = {e.id: e for e in self.entries}
        self.matcher = matcher or KeywordTagMatcher(self.entries)

    @staticmethod
    def _load(path: Path) -> List[SfxEntry]:
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
        out = []
        for row in data.get("entries") or []:
            out.append(SfxEntry(
                id=row["id"],
                file=row["file"],
                tags=list(row.get("tags") or []),
                keywords=list(row.get("keywords") or []),
                mood=list(row.get("mood") or []),
                duration_sec=float(row.get("duration_sec") or 0.5),
                intensity_default=float(row.get("intensity_default") or 0.5),
            ))
        return out

    def get(self, sfx_id: str) -> Optional[SfxEntry]:
        return self.by_id.get(sfx_id)

    def find(self, query: str, *, tags=(), mood=None, limit=3) -> List[SfxEntry]:
        return self.matcher.match(query, tags=tags, mood=mood, limit=limit)

    def resolve_play(self, tag: str, intensity: float = None) -> Optional[dict]:
        """play_sfx(tag, intensity) 用。id または照合で1件決め、再生用 dict を返す。"""
        entry = self.get(tag) or (self.find(tag, tags=[tag], limit=1) or [None])[0]
        if not entry:
            return None
        vol = intensity if intensity is not None else entry.intensity_default
        vol = max(0.05, min(1.0, float(vol)))
        return {
            "kind": "sfx",
            "label": entry.id,
            "file": entry.file,
            "url": entry.url,
            "intensity": vol,
            "duration_sec": entry.duration_sec,
            "source": "sound_director",
            "autoplay_music": False,
        }
