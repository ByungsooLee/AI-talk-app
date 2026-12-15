"""Text-to-speech アダプタ。

v1 の実体はブラウザ speechSynthesis（日本語）。
サーバ側ライブ TTS は無効スタブ。
"""
from __future__ import annotations

import os

LIVE_ENV = "TEATENDER_LIVE_SPEECH"


class BrowserTTSHint:
    provider = "speech_synthesis"
    lang = "ja-JP"
    barge_in = "cancel_on_speechstart"

    def to_dict(self):
        return {"provider": self.provider, "lang": self.lang, "barge_in": self.barge_in,
                "note": "ユーザー発話開始で speechSynthesis.cancel() する（v1 のバージイン）"}


class LiveTTSAdapter:
    def __init__(self, *, enabled: bool = False, session_budget: int = 1):
        env_ok = os.environ.get(LIVE_ENV, "").strip() in ("1", "true", "yes")
        if not enabled or not env_ok:
            raise RuntimeError(
                "LiveTTSAdapter は無効です。"
                f"環境変数 {LIVE_ENV}=1 と enabled=True（および --live-speech）が必要です。"
                "v1 はブラウザの speechSynthesis を使ってください。"
            )
        self.session_budget = max(1, min(5, int(session_budget)))
        self.calls = 0

    def synthesize(self, text: str, lang: str = "ja-JP") -> bytes:
        if self.calls >= self.session_budget:
            raise RuntimeError(f"TTS 呼び出し上限（{self.session_budget}）に達しました")
        self.calls += 1
        raise RuntimeError("Live TTS バックエンドは未接続です（スタブ）。モック／ブラウザ TTS を使ってください。")
