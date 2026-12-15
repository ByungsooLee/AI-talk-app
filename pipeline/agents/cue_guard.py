"""効果音キューのレート制限・トピック制限（judge 系のローカル規則）。

- 1分あたり最大 MAX_PER_MINUTE 件
- 悲しい／重いトピックでは効果音を出さない
- 商用曲の自動再生フラグは常に拒否
"""
from __future__ import annotations

import re
from typing import List

MAX_PER_MINUTE = 2
HEAVY_RE = re.compile(
    r"悲|死|葬儀|お悔み|戦争|差別|自殺|鬱|うつ|虐待|暴力|重い話|沈んだ",
)


class CueGuard:
    def __init__(self, max_per_minute: int = MAX_PER_MINUTE):
        self.max_per_minute = max_per_minute
        self._log = []  # [{t, label}]

    def reset(self):
        self._log.clear()

    def allow(self, *, now_t: float, topic_text: str = "", cues: List[dict] = None) -> dict:
        """採用してよいキューだけを返す。"""
        cues = list(cues or [])
        rejected = []
        # 商用曲自動再生は常に拒否
        for c in cues:
            if c.get("autoplay_music") or c.get("kind") == "stream_music":
                rejected.append({"cue": c, "why": "no_autoplay_commercial"})
        cues = [c for c in cues if not (c.get("autoplay_music") or c.get("kind") == "stream_music")]

        if HEAVY_RE.search(topic_text or ""):
            for c in cues:
                rejected.append({"cue": c, "why": "heavy_topic"})
            return {"allowed": [], "rejected": rejected, "reason": "heavy_topic"}

        # 直近60秒の件数
        window = [x for x in self._log if now_t - x["t"] <= 60.0]
        room = max(0, self.max_per_minute - len(window))
        allowed = []
        for c in cues:
            if len(allowed) >= room:
                rejected.append({"cue": c, "why": "rate_limit"})
                continue
            allowed.append(c)
            self._log.append({"t": now_t, "label": c.get("label") or c.get("tag") or ""})
        return {
            "allowed": allowed,
            "rejected": rejected,
            "reason": "ok" if allowed or not cues else "filtered",
            "max_per_minute": self.max_per_minute,
        }
