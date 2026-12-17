"""無料／有料の利用量カウンタ（プロセスメモリ）。Render 再起動でリセットされる。

画面はサーバー値と端末 localStorage の大きい方を使う（クライアント側）。
キーやシークレットは絶対に出さない。
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

# ---- caps / prices (env 上書き可) ----
FREE_DAILY_LLM_CALLS = int(os.environ.get("TEATENDER_FREE_DAILY_LLM_CALLS") or 1500)
FREE_DAILY_TTS_REQUESTS = int(os.environ.get("TEATENDER_FREE_DAILY_TTS_REQUESTS") or 500)
# Gemini Transcribe Live 1 セッション（無料キー・目安。公式 RPD は Not set）
FREE_DAILY_STT_SESSIONS = int(os.environ.get("TEATENDER_FREE_DAILY_STT_SESSIONS") or 200)
PAID_DAILY_LLM_CALLS = int(os.environ.get("TEATENDER_PAID_DAILY_LLM_CALLS") or 300)
PAID_DAILY_TTS_CHARS = int(os.environ.get("TEATENDER_PAID_DAILY_TTS_CHARS") or 20000)
PAID_MONTHLY_BUDGET_JPY = int(os.environ.get("TEATENDER_PAID_MONTHLY_BUDGET_JPY") or 1500)

# 推定単価（円）。実請求ではない。
JPY_PER_PAID_LLM_CALL = float(os.environ.get("TEATENDER_JPY_PER_PAID_LLM_CALL") or 0.8)
JPY_PER_PAID_TTS_1K_CHARS = float(os.environ.get("TEATENDER_JPY_PER_PAID_TTS_1K_CHARS") or 2.0)

_lock = threading.Lock()
_state: dict[str, Any] = {
    "day": "",
    "month": "",
    "free": {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0, "stt_sessions": 0},
    "paid": {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0,
             "month_llm_calls": 0, "month_tts_chars": 0},
    # provider → real remaining from rate-limit headers (optional)
    "ratelimit": {},  # {provider: {"remaining_requests": n, "remaining_tokens": n, "source": "header", "at": iso}}
    "exhausted": {},  # {provider: "YYYY-MM-DD"} 429 でその日ゼロ扱い
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _day_key(now: datetime | None = None) -> str:
    return (now or _utc_now()).strftime("%Y-%m-%d")


def _month_key(now: datetime | None = None) -> str:
    return (now or _utc_now()).strftime("%Y-%m")


def _roll(now: datetime | None = None) -> None:
    """日付・月が変わったらカウンタを回す（ロック内で呼ぶ）。"""
    now = now or _utc_now()
    d, m = _day_key(now), _month_key(now)
    if _state["day"] != d:
        _state["day"] = d
        _state["free"] = {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0, "stt_sessions": 0}
        _state["paid"]["llm_calls"] = 0
        _state["paid"]["llm_tokens"] = 0
        _state["paid"]["tts_requests"] = 0
        _state["paid"]["tts_chars"] = 0
        # exhausted は日次キーで判定するので掃除不要
    if _state["month"] != m:
        _state["month"] = m
        _state["paid"]["month_llm_calls"] = 0
        _state["paid"]["month_tts_chars"] = 0


def reset_for_tests() -> None:
    with _lock:
        _state["day"] = ""
        _state["month"] = ""
        _state["free"] = {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0, "stt_sessions": 0}
        _state["paid"] = {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0,
                          "month_llm_calls": 0, "month_tts_chars": 0}
        _state["ratelimit"] = {}
        _state["exhausted"] = {}


def mark_exhausted(provider: str) -> None:
    """429 / quota エラー後：そのプロバイダを当日ゼロ扱い。"""
    with _lock:
        _roll()
        _state["exhausted"][provider] = _state["day"]
        rl = _state["ratelimit"].setdefault(provider, {})
        rl["remaining_requests"] = 0
        rl["remaining_tokens"] = 0
        rl["source"] = "429"
        rl["at"] = _utc_now().isoformat()


def _is_exhausted_unlocked(provider: str) -> bool:
    return _state["exhausted"].get(provider) == _state["day"]


def is_exhausted(provider: str) -> bool:
    with _lock:
        _roll()
        return _is_exhausted_unlocked(provider)


def note_ratelimit(provider: str, headers: dict | None) -> None:
    """Groq 等の x-ratelimit-* を記録（実測）。"""
    if not headers:
        return
    h = {str(k).lower(): v for k, v in headers.items()}
    rr = h.get("x-ratelimit-remaining-requests")
    rt = h.get("x-ratelimit-remaining-tokens")
    if rr is None and rt is None:
        return
    with _lock:
        _roll()
        entry = _state["ratelimit"].setdefault(provider, {})
        try:
            if rr is not None:
                entry["remaining_requests"] = int(float(rr))
        except (TypeError, ValueError):
            pass
        try:
            if rt is not None:
                entry["remaining_tokens"] = int(float(rt))
        except (TypeError, ValueError):
            pass
        entry["source"] = "header"
        entry["at"] = _utc_now().isoformat()


def can_use_llm(paid: bool, provider: str) -> tuple[bool, str]:
    """(ok, reason)。reason は空か fallback 理由。"""
    with _lock:
        _roll()
        if _is_exhausted_unlocked(provider):
            return False, "quota"
        if paid:
            if _state["paid"]["llm_calls"] >= PAID_DAILY_LLM_CALLS:
                return False, "daily_cap"
            yen = _paid_yen_unlocked()
            if yen >= PAID_MONTHLY_BUDGET_JPY:
                return False, "monthly_budget"
        else:
            if provider in ("gemini", "mock") and _state["free"]["llm_calls"] >= FREE_DAILY_LLM_CALLS:
                return False, "daily_cap"
        return True, ""


def can_use_tts(paid: bool, provider: str, chars: int = 0) -> tuple[bool, str]:
    with _lock:
        _roll()
        if _is_exhausted_unlocked(provider):
            return False, "quota"
        if paid:
            if _state["paid"]["tts_chars"] + max(0, chars) > PAID_DAILY_TTS_CHARS:
                return False, "daily_cap"
            yen = _paid_yen_unlocked()
            # このリクエスト分の概算も見る
            add = (max(0, chars) / 1000.0) * JPY_PER_PAID_TTS_1K_CHARS
            if yen + add > PAID_MONTHLY_BUDGET_JPY:
                return False, "monthly_budget"
        else:
            # 無料 TTS（gemini_tts を無料キーで使う場合など）はリクエスト数で見る
            if provider in ("gemini_tts",) and _state["free"]["tts_requests"] >= FREE_DAILY_TTS_REQUESTS:
                return False, "daily_cap"
        return True, ""


def record_llm(paid: bool, provider: str, tokens: int = 0) -> None:
    with _lock:
        _roll()
        bucket = _state["paid"] if paid else _state["free"]
        bucket["llm_calls"] = int(bucket.get("llm_calls") or 0) + 1
        bucket["llm_tokens"] = int(bucket.get("llm_tokens") or 0) + max(0, int(tokens or 0))
        if paid:
            _state["paid"]["month_llm_calls"] = int(_state["paid"].get("month_llm_calls") or 0) + 1


def record_tts(paid: bool, provider: str, chars: int) -> None:
    n = max(0, int(chars or 0))
    with _lock:
        _roll()
        bucket = _state["paid"] if paid else _state["free"]
        bucket["tts_requests"] = int(bucket.get("tts_requests") or 0) + 1
        bucket["tts_chars"] = int(bucket.get("tts_chars") or 0) + n
        if paid:
            _state["paid"]["month_tts_chars"] = int(_state["paid"].get("month_tts_chars") or 0) + n


def can_use_stt_session(provider: str = "gemini_live") -> tuple[bool, str]:
    """無料 Gemini Live STT セッション枠（有料キーには切り替えない）。"""
    with _lock:
        _roll()
        if _is_exhausted_unlocked(provider):
            return False, "quota"
        used = int(_state["free"].get("stt_sessions") or 0)
        if used >= FREE_DAILY_STT_SESSIONS:
            return False, "daily_cap"
        return True, ""


def record_stt_session(provider: str = "gemini_live") -> None:
    with _lock:
        _roll()
        _state["free"]["stt_sessions"] = int(_state["free"].get("stt_sessions") or 0) + 1


def _paid_yen_unlocked() -> float:
    calls = int(_state["paid"].get("month_llm_calls") or 0)
    chars = int(_state["paid"].get("month_tts_chars") or 0)
    return calls * JPY_PER_PAID_LLM_CALL + (chars / 1000.0) * JPY_PER_PAID_TTS_1K_CHARS


def snapshot() -> dict:
    """/api/usage 用。秘密情報なし。"""
    with _lock:
        _roll()
        free = dict(_state["free"])
        paid = dict(_state["paid"])
        yen = round(_paid_yen_unlocked(), 1)
        rl = {k: dict(v) for k, v in _state["ratelimit"].items()}
        exhausted = {k: v for k, v in _state["exhausted"].items() if v == _state["day"]}

        def rem(cap, used):
            return max(0, int(cap) - int(used))

        free_llm_rem = rem(FREE_DAILY_LLM_CALLS, free["llm_calls"])
        free_tts_rem = rem(FREE_DAILY_TTS_REQUESTS, free["tts_requests"])
        free_stt_used = int(free.get("stt_sessions") or 0)
        free_stt_rem = rem(FREE_DAILY_STT_SESSIONS, free_stt_used)
        paid_llm_rem = rem(PAID_DAILY_LLM_CALLS, paid["llm_calls"])
        paid_tts_rem = rem(PAID_DAILY_TTS_CHARS, paid["tts_chars"])

        # 実測があれば上書き表示用に載せる
        providers = {}
        for name, info in rl.items():
            providers[name] = {
                "kind": "actual",
                "remaining_requests": info.get("remaining_requests"),
                "remaining_tokens": info.get("remaining_tokens"),
                "source": info.get("source"),
                "at": info.get("at"),
            }

        return {
            "day": _state["day"],
            "month": _state["month"],
            "title": "目安（アプリ内集計）",
            "note": "サーバー側はプロセスメモリ。Render 再起動でリセット。端末側 tally と大きい方を画面表示。無料の既定キャップは未検証のプレースホルダです。公式ダッシュボードの実数を優先してください。",
            "free": {
                "llm_calls_used": free["llm_calls"],
                "llm_tokens_used": free["llm_tokens"],
                "tts_requests_used": free["tts_requests"],
                "tts_chars_used": free["tts_chars"],
                "stt_sessions_used": free_stt_used,
                "llm_calls_cap": FREE_DAILY_LLM_CALLS,
                "tts_requests_cap": FREE_DAILY_TTS_REQUESTS,
                "stt_sessions_cap": FREE_DAILY_STT_SESSIONS,
                "llm_calls_remaining": free_llm_rem,
                "tts_requests_remaining": free_tts_rem,
                "stt_sessions_remaining": free_stt_rem,
                "kind": "estimated",
                "caps_unverified": True,
                "caps_note": "未検証の目安（env で実限に合わせて変更可）",
            },
            "paid": {
                "llm_calls_used": paid["llm_calls"],
                "llm_tokens_used": paid["llm_tokens"],
                "tts_chars_used": paid["tts_chars"],
                "tts_requests_used": paid["tts_requests"],
                "llm_calls_cap": PAID_DAILY_LLM_CALLS,
                "tts_chars_cap": PAID_DAILY_TTS_CHARS,
                "llm_calls_remaining": paid_llm_rem,
                "tts_chars_remaining": paid_tts_rem,
                "month_llm_calls": paid["month_llm_calls"],
                "month_tts_chars": paid["month_tts_chars"],
                "month_budget_jpy": PAID_MONTHLY_BUDGET_JPY,
                "month_yen_used_estimated": yen,
                "month_yen_remaining_estimated": max(0.0, round(PAID_MONTHLY_BUDGET_JPY - yen, 1)),
                "kind": "estimated",
                "unit_prices": {
                    "jpy_per_llm_call": JPY_PER_PAID_LLM_CALL,
                    "jpy_per_tts_1k_chars": JPY_PER_PAID_TTS_1K_CHARS,
                },
                "unit_prices_unverified": True,
            },
            # 公式ページで確認できた単価のみ掲載（円換算レートは未固定→推定）
            "official_prices": {
                "openai_gpt6_luna": {
                    "confirmed": True,
                    "model": "gpt-6-luna",
                    "usd_per_1m_input": 0.10,
                    "usd_per_1m_output": 0.50,
                    "source": "https://developers.openai.com/api/docs/models/gpt-6-luna",
                    "note": "公式確認済み。円換算は未確認のため推定のみ。",
                    "jpy_conversion": "未確認",
                },
            },
            "providers": providers,
            "exhausted_today": list(exhausted.keys()),
            "caps": {
                "TEATENDER_FREE_DAILY_LLM_CALLS": FREE_DAILY_LLM_CALLS,
                "TEATENDER_FREE_DAILY_TTS_REQUESTS": FREE_DAILY_TTS_REQUESTS,
                "TEATENDER_FREE_DAILY_STT_SESSIONS": FREE_DAILY_STT_SESSIONS,
                "TEATENDER_PAID_DAILY_LLM_CALLS": PAID_DAILY_LLM_CALLS,
                "TEATENDER_PAID_DAILY_TTS_CHARS": PAID_DAILY_TTS_CHARS,
                "TEATENDER_PAID_MONTHLY_BUDGET_JPY": PAID_MONTHLY_BUDGET_JPY,
            },
            "dashboards": [
                {"label": "Google AI Studio（Usage / Rate limit / Billing）",
                 "url": "https://aistudio.google.com"},
                {"label": "Cloud Text-to-Speech metrics",
                 "url": "https://console.cloud.google.com/apis/api/texttospeech.googleapis.com/metrics"},
                {"label": "Cloud Billing reports",
                 "url": "https://console.cloud.google.com/billing/reports"},
                {"label": "OpenAI GPT-6 Luna モデルページ",
                 "url": "https://developers.openai.com/api/docs/models/gpt-6-luna"},
            ],
            "server_time": _utc_now().isoformat(),
        }
