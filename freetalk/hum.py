"""ホストのシグネチャー鼻歌（沈黙待ちのあと・番組内は同じ1本）。"""
from __future__ import annotations

import random
import time
from typing import Any

from . import ai_sfx as ai_sfx_mod

HUM_COUNT = 6
HUM_URLS = {i: f"/static/hum/hum{i}.mp3" for i in range(1, HUM_COUNT + 1)}

MAX_PER_SHOW = 2
COOLDOWN_SEC = 90.0
FIRST_SEC = 30.0  # 開口・最初の30秒は鳴らさない


def normalize_pick(raw) -> str:
    """'random' または '1'..'6'。"""
    s = str(raw or "random").strip().lower()
    if s in ("random", "rand", "番組ごと", "番組ごとにランダム", ""):
        return "random"
    try:
        n = int(s)
    except (TypeError, ValueError):
        return "random"
    if 1 <= n <= HUM_COUNT:
        return str(n)
    return "random"


def pick_clip_id(pick: str, rng: random.Random | None = None) -> int:
    pick = normalize_pick(pick)
    if pick == "random":
        return (rng or random).randint(1, HUM_COUNT)
    return int(pick)


def clip_url(clip_id: int) -> str:
    return HUM_URLS.get(int(clip_id), HUM_URLS[1])


def list_clips() -> list[dict[str, Any]]:
    return [
        {"id": i, "url": HUM_URLS[i], "label": f"鼻歌 {i}"}
        for i in range(1, HUM_COUNT + 1)
    ]


class HumGate:
    """番組ごとに1本固定。最大2回・90秒間隔・最初30秒禁止。"""

    def __init__(self, *, enabled: bool = True, pick: str = "random",
                 clock=time.monotonic, rng: random.Random | None = None):
        self.enabled = bool(enabled)
        self.pick = normalize_pick(pick)
        self.clock = clock
        self.rng = rng or random.Random()
        self.clip_id = pick_clip_id(self.pick, self.rng)
        self.played_count = 0
        self.last_at: float | None = None
        self.log: list[dict[str, Any]] = []

    def set_enabled(self, on: bool) -> None:
        self.enabled = bool(on)

    def set_pick(self, pick: str, *, rechoose: bool = False) -> None:
        self.pick = normalize_pick(pick)
        if rechoose:
            self.clip_id = pick_clip_id(self.pick, self.rng)

    def decide(
        self,
        *,
        show_elapsed_sec: float,
        opening_stage: str | None,
        phase: str | None,
        guest_text: str = "",
        host_text: str = "",
        sfx_busy: bool = False,
    ) -> dict[str, Any]:
        """再生可否。played=True のときだけ実際に鳴らす候補。"""
        now = self.clock()
        base = {
            "kind": "hum",
            "clip_id": self.clip_id,
            "url": clip_url(self.clip_id),
            "enabled": self.enabled,
            "pick": self.pick,
            "played": False,
            "count": self.played_count,
        }
        if not self.enabled:
            return self._skip(base, "hum_off", now)
        if opening_stage in ("await_name",) or phase == "opening":
            return self._skip(base, "opening", now)
        if show_elapsed_sec < FIRST_SEC:
            return self._skip(base, "too_early", now)
        if self.played_count >= MAX_PER_SHOW:
            return self._skip(base, "show_cap", now)
        if self.last_at is not None and (now - self.last_at) < COOLDOWN_SEC:
            return self._skip(base, "cooldown", now)
        if sfx_busy:
            return self._skip(base, "sfx_busy", now)
        sens = ai_sfx_mod.safety_force_none(guest_text, host_text, "")
        if sens:
            return self._skip(base, sens, now)

        self.played_count += 1
        self.last_at = now
        out = dict(base, played=True, skip_cause=None, count=self.played_count, at=now)
        self.log.append(out)
        return out

    def _skip(self, base: dict, cause: str, now: float) -> dict[str, Any]:
        out = dict(base, played=False, skip_cause=cause, at=now)
        self.log.append(out)
        return out
