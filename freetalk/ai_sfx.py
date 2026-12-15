"""フリートークの AI 効果音（同一 LLM 返信の sfx タグ）。再生可否はアプリが決める。"""
from __future__ import annotations

import re
import time
from typing import Any

# LLM が返してよいタグ（buzzer / fail は入れない）
ALLOWLIST = ("none", "yay", "topic_change", "wow", "applause")

TAG_TO_FILE = {
    "yay": "/static/sfx/self/sfx_yay.wav",
    "topic_change": "/static/sfx/self/sfx_topic_change.wav",
    "wow": "/static/sfx/self/sfx_wow.wav",
    "applause": "/static/sfx/self/sfx_applause.wav",
}

TAG_LABELS_JA = {
    "none": "なし",
    "yay": "うれしい知らせ",
    "topic_change": "話題の転換",
    "wow": "おどろき",
    "applause": "達成・拍手",
}

# 設定モード → 制限
MODE_LIMITS = {
    "off": {"max_per_show": 0, "cooldown_sec": 10**9, "first_sec": 10**9},
    "soft": {"max_per_show": 3, "cooldown_sec": 90, "first_sec": 30},   # 控えめ（既定）
    "normal": {"max_per_show": 5, "cooldown_sec": 60, "first_sec": 30},  # 普通
}

SENSITIVE_PATTERNS = [
    r"病気", r"がん", r"死", r"亡く", r"葬儀", r"別れて", r"離婚", r"失恋",
    r"借金", r"破産", r"差別", r"ヘイト", r"政治", r"選挙", r"宗教", r"信仰",
    r"illness", r"\bcancer\b", r"\bdeath\b", r"died", r"funeral", r"divorce",
    r"broke up", r"debt", r"bankrupt", r"discriminat", r"racist", r"politic",
    r"religion", r"교회", r"종교", r"차별", r"사망", r"이혼", r"빚",
]

MOCKING_PATTERNS = [
    r"バカ", r"アホ", r"無能", r"ざまあ", r"嘲笑", r"馬鹿に",
    r"\bidiot\b", r"\bstupid\b", r"laugh at", r"make fun",
]


def normalize_mode(raw: str | None) -> str:
    m = str(raw or "soft").strip().lower()
    if m in ("off", "0", "false", "なし", "オフ"):
        return "off"
    if m in ("normal", "full", "普通"):
        return "normal"
    return "soft"


def normalize_tag(raw) -> str:
    t = str(raw or "none").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "happy": "yay", "cheer": "yay", "嬉しい": "yay",
        "topic": "topic_change", "change": "topic_change", "転換": "topic_change",
        "surprise": "wow", "驚き": "wow",
        "clap": "applause", "cheers": "applause", "達成": "applause",
        "null": "none", "": "none",
    }
    t = aliases.get(t, t)
    return t if t in ALLOWLIST else "none"


def _hit(patterns: list[str], text: str) -> bool:
    s = text or ""
    for p in patterns:
        if re.search(p, s, re.I):
            return True
    return False


def safety_force_none(guest: str, host: str, reason: str) -> str | None:
    """敏感・嘲りならスキップ理由を返す。"""
    blob = " ".join([guest or "", host or "", reason or ""])
    if _hit(SENSITIVE_PATTERNS, blob):
        return "sensitive_topic"
    if _hit(MOCKING_PATTERNS, blob):
        return "mocking_or_sarcasm"
    return None


class AiSfxGate:
    """セッション内の AI 効果音ゲート。"""

    def __init__(self, mode: str = "soft", clock=time.monotonic):
        self.mode = normalize_mode(mode)
        self.clock = clock
        self.played: list[tuple[str, float]] = []  # (tag, t)
        self.log: list[dict[str, Any]] = []

    def set_mode(self, mode: str) -> None:
        self.mode = normalize_mode(mode)

    def limits(self) -> dict:
        return dict(MODE_LIMITS[self.mode])

    def decide(
        self,
        tag_raw,
        reason: str = "",
        *,
        guest_text: str = "",
        host_text: str = "",
        show_elapsed_sec: float = 0.0,
        force_skip: str | None = None,
    ) -> dict[str, Any]:
        """再生可否を決める。常にログ用 dict を返す。"""
        tag = normalize_tag(tag_raw)
        reason = str(reason or "").strip()[:120]
        lim = self.limits()
        entry = {
            "tag": tag,
            "reason": reason or TAG_LABELS_JA.get(tag, tag),
            "played": False,
            "skip_cause": None,
            "url": TAG_TO_FILE.get(tag),
            "mode": self.mode,
            "at": self.clock(),
        }
        if force_skip:
            entry["skip_cause"] = force_skip
            entry["tag"] = "none"
            entry["url"] = None
            self.log.append(entry)
            return entry
        if self.mode == "off" or lim["max_per_show"] <= 0:
            entry["skip_cause"] = "mode_off"
            entry["tag"] = "none"
            entry["url"] = None
            self.log.append(entry)
            return entry
        if tag == "none":
            entry["skip_cause"] = "llm_none"
            entry["url"] = None
            self.log.append(entry)
            return entry
        sens = safety_force_none(guest_text, host_text, reason)
        if sens:
            entry["skip_cause"] = sens
            entry["tag"] = "none"
            entry["url"] = None
            self.log.append(entry)
            return entry
        if show_elapsed_sec < lim["first_sec"]:
            entry["skip_cause"] = "too_early"
            entry["tag"] = "none"
            entry["url"] = None
            self.log.append(entry)
            return entry
        if len(self.played) >= lim["max_per_show"]:
            entry["skip_cause"] = "show_cap"
            entry["tag"] = "none"
            entry["url"] = None
            self.log.append(entry)
            return entry
        now = self.clock()
        # 同一タグのクールダウン
        for prev_tag, t0 in reversed(self.played):
            if prev_tag == tag and (now - t0) < lim["cooldown_sec"]:
                entry["skip_cause"] = "cooldown_same_tag"
                entry["tag"] = "none"
                entry["url"] = None
                self.log.append(entry)
                return entry
        # 全体でも最短間隔（控えめ/普通の cooldown の半分は設けない＝同一タグ規則のみ）
        entry["played"] = True
        self.played.append((tag, now))
        self.log.append(entry)
        return entry
