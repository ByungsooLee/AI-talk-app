"""事前合成の阿井田 茂クリップ（static/voice/aida）。

キー: sha1(NFKC(text.strip())) の先頭16桁（hex）。
manifest.json の lines / reply_pool / silence_pool を読む。無い文は audio=None。
"""
from __future__ import annotations

import hashlib
import json
import threading
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AIDA_DIR = ROOT / "static" / "voice" / "aida"
MANIFEST = AIDA_DIR / "manifest.json"
AUDIO_PREFIX = "/static/voice/aida/"

_lock = threading.Lock()
_bank = None


def speech_key(text: str) -> str:
    t = unicodedata.normalize("NFKC", (text or "").strip())
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:16]


class AidaBank:
    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else AIDA_DIR
        self.lines = {}          # key -> entry
        self.reply_pool = []     # [key, ...]
        self.silence_pool = []
        self.credit = "AivisSpeech 阿井田 茂 (AivisHub 47e53151-a378-46f3-abee-ce13aa07feb1, ACML 1.0)"
        self._load()

    def _load(self):
        p = self.dir / "manifest.json"
        if not p.is_file():
            return
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        lines = data.get("lines") or {}
        ok = {}
        for k, ent in lines.items():
            fn = (ent or {}).get("file") or f"{k}.mp3"
            if (self.dir / fn).is_file():
                ok[str(k)] = dict(ent, file=fn, key=str(k))
        self.lines = ok
        self.reply_pool = [k for k in (data.get("reply_pool") or []) if k in self.lines]
        self.silence_pool = [k for k in (data.get("silence_pool") or []) if k in self.lines]

    @property
    def available(self) -> bool:
        return bool(self.lines)

    def lookup(self, text: str):
        """(audio_url|None, duration_sec|None, key)."""
        k = speech_key(text)
        ent = self.lines.get(k)
        if not ent:
            return None, None, k
        return AUDIO_PREFIX + ent["file"], ent.get("duration_sec"), k

    def attach(self, ev: dict) -> dict:
        """speech イベントに audio を付ける（破壊的）。"""
        if not ev or ev.get("kind") != "speech":
            return ev
        text = ev.get("text") or ""
        url, dur, k = self.lookup(text)
        ev["audio_key"] = k
        if url:
            ev["audio"] = url
            if dur is not None:
                ev["audio_dur"] = dur
        return ev

    def pick_pool(self, pool, recent, rng):
        """recent に無いキーを優先して1つ選び、発話テキストを返す。(text, key) or (None, None)."""
        if not pool:
            return None, None
        recent = list(recent or [])
        fresh = [k for k in pool if k not in recent] or list(pool)
        k = rng.choice(fresh)
        ent = self.lines.get(k)
        if not ent:
            return None, None
        return ent.get("text") or "", k


def get_bank(*, reload: bool = False) -> AidaBank:
    global _bank
    with _lock:
        if _bank is None or reload:
            _bank = AidaBank()
        return _bank
