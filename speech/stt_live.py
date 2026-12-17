"""Gemini Transcribe Live 1 用の一時トークン発行（無料 GEMINI_API_KEY のみ）。

ブラウザは WebSocket で Google に直接つなぐ。サーバーはキーを渡さない。
公式: https://aistudio.google.com/docs/live-api/live-transcribe
一時トークン: https://ai.google.dev/gemini-api/docs/ephemeral-tokens
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

MODEL_ID = "gemini-transcribe-live-1"
MODEL_RESOURCE = f"models/{MODEL_ID}"
AUTH_TOKENS_URL = "https://generativelanguage.googleapis.com/v1beta/auth_tokens"
WS_CONSTRAINED = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained"
)

FIXED_VOCAB = ("ティーテンダー", "Tea Tender", "티텐더", "teatender")


class SttTokenError(RuntimeError):
    def __init__(self, reason: str, detail: str = ""):
        self.reason = reason
        self.detail = detail or reason
        super().__init__(self.detail)


def free_gemini_key() -> str:
    """有料キーには絶対にフォールバックしない。"""
    return (os.environ.get("GEMINI_API_KEY") or "").strip()


def mint_ephemeral_token(*, lang: str = "ja", vocabulary: list[str] | None = None) -> dict:
    """単回利用の一時トークンを発行。キーはレスポンスに含めない。"""
    key = free_gemini_key()
    if not key:
        raise SttTokenError("no_key", "GEMINI_API_KEY がありません")

    stt_lang = {"ja": "ja-JP", "en": "en-US", "ko": "ko-KR"}.get(lang, "ja-JP")
    vocab: list[str] = []
    for w in list(vocabulary or []) + list(FIXED_VOCAB):
        t = str(w or "").strip()
        if t and t not in vocab:
            vocab.append(t[:64])
        if len(vocab) >= 64:
            break

    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=30)
    new_session = now + timedelta(minutes=1)
    body = {
        "uses": 1,
        "expireTime": expire.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "newSessionExpireTime": new_session.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "liveConnectConstraints": {
            "model": MODEL_RESOURCE,
            "config": {
                "responseModalities": ["TEXT"],
                "inputAudioTranscription": {
                    "languageCodes": [stt_lang],
                    "mode": "VERBATIM",
                    "customVocabulary": vocab[:1000],
                },
            },
        },
    }
    req = urllib.request.Request(
        AUTH_TOKENS_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as res:
            raw = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        if e.code == 429:
            raise SttTokenError("rate_limit", detail) from e
        raise SttTokenError("http_error", f"{e.code}: {detail}") from e
    except Exception as e:
        raise SttTokenError("network", str(e)) from e

    name = (raw.get("name") or raw.get("token") or "").strip()
    if not name:
        raise SttTokenError("bad_response", "token name missing")

    return {
        "token": name,
        "ws_url": f"{WS_CONSTRAINED}?access_token={urllib.parse.quote(name, safe='')}",
        "model": MODEL_ID,
        "lang": stt_lang,
        "expire_time": body["expireTime"],
        "uses": 1,
        "note": "無料枠の音声は Google の製品改善に使われる場合があります",
    }
