"""Speech-to-text アダプタ。

v1 の実体はブラウザ Web Speech API（SpeechRecognition）。
サーバ側ライブ STT は無効スタブで、環境変数とフラグが揃わない限り拒否する。
"""
from __future__ import annotations

import os

LIVE_ENV = "TEATENDER_LIVE_SPEECH"


class BrowserSTTHint:
    """フロントエンド向けのメタ情報（サーバは音声を受け取らない）。"""
    provider = "web_speech_api"
    lang = "ja-JP"
    barge_in = True

    def to_dict(self):
        return {"provider": self.provider, "lang": self.lang, "barge_in": self.barge_in,
                "note": "ブラウザの SpeechRecognition を使う（対応ブラウザのみ）"}


class LiveSTTAdapter:
    """有料／外部 STT。明示有効化しない限り動かない。"""

    def __init__(self, *, enabled: bool = False, session_budget: int = 1):
        env_ok = os.environ.get(LIVE_ENV, "").strip() in ("1", "true", "yes")
        if not enabled or not env_ok:
            raise RuntimeError(
                "LiveSTTAdapter は無効です。"
                f"環境変数 {LIVE_ENV}=1 と enabled=True（および --live-speech）が必要です。"
                "v1 はブラウザの Web Speech API を使ってください。"
            )
        self.session_budget = max(1, min(5, int(session_budget)))
        self.calls = 0

    def transcribe(self, audio_bytes: bytes, lang: str = "ja-JP") -> str:
        if self.calls >= self.session_budget:
            raise RuntimeError(f"STT 呼び出し上限（{self.session_budget}）に達しました")
        self.calls += 1
        raise RuntimeError("Live STT バックエンドは未接続です（スタブ）。モック／ブラウザ STT を使ってください。")
