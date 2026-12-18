"""無料／有料の利用量カウンタ（プロセスメモリ）。Render 再起動でリセットされる。

画面はサーバー値と端末 localStorage の大きい方を使う（クライアント側）。
キーやシークレットは絶対に出さない。

円推定はトークン／TTS 文字ベース（usage_cost）。アプリ停止は APP_MONTHLY_BUDGET_JPY（既定 1200）。
PAID_MONTHLY_BUDGET_JPY（1500）は表示用ハード天井。
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

TOKYO = timezone(timedelta(hours=9))
# hydrate 失敗後のバックオフ（秒）。snapshot のたびに Notion を叩かない。
_HYDRATE_BACKOFF_INITIAL = 5.0
_HYDRATE_BACKOFF_MAX = 300.0

# ---- caps / prices (env 上書き可) ----
FREE_DAILY_LLM_CALLS = int(os.environ.get("TEATENDER_FREE_DAILY_LLM_CALLS") or 1500)
FREE_DAILY_TTS_REQUESTS = int(os.environ.get("TEATENDER_FREE_DAILY_TTS_REQUESTS") or 500)
# Gemini Transcribe Live 1 セッション（無料キー・目安。公式 RPD は Not set）
FREE_DAILY_STT_SESSIONS = int(os.environ.get("TEATENDER_FREE_DAILY_STT_SESSIONS") or 200)
PAID_DAILY_LLM_CALLS = int(os.environ.get("TEATENDER_PAID_DAILY_LLM_CALLS") or 300)
PAID_DAILY_TTS_CHARS = int(os.environ.get("TEATENDER_PAID_DAILY_TTS_CHARS") or 20000)
# 表示用ハード天井（オーナー目標の上限表示）
PAID_MONTHLY_BUDGET_JPY = int(os.environ.get("TEATENDER_PAID_MONTHLY_BUDGET_JPY") or 1500)
# アプリが有料呼び出しを止める予算（これで stop）
APP_MONTHLY_BUDGET_JPY = int(os.environ.get("TEATENDER_APP_MONTHLY_BUDGET_JPY") or 1200)

# 推定単価（円）。トークン不明時の LLM フォールバックのみ。実請求ではない。
JPY_PER_PAID_LLM_CALL = float(os.environ.get("TEATENDER_JPY_PER_PAID_LLM_CALL") or 0.8)
JPY_PER_PAID_TTS_1K_CHARS = float(os.environ.get("TEATENDER_JPY_PER_PAID_TTS_1K_CHARS") or 2.0)

# 予約時の粗いトークン按分（入力寄り）
_RESERVE_IN_FRAC = 0.7

_lock = threading.Lock()
_state: dict[str, Any] = {
    "day": "",
    "month": "",
    "free": {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0, "stt_sessions": 0},
    "paid": {
        "llm_calls": 0, "llm_tokens": 0, "llm_in_tokens": 0, "llm_out_tokens": 0,
        "tts_requests": 0, "tts_chars": 0,
        "month_llm_calls": 0, "month_tts_chars": 0,
        "month_llm_in_tokens": 0, "month_llm_out_tokens": 0,
        "month_chirp_chars": 0, "month_gemini_tts_chars": 0,
        "month_gemini_tts_audio_tokens": 0, "month_gemini_tts_input_tokens": 0,
        "month_yen_seed": 0.0,  # Notion hydrate（内訳無しのとき）
        "reserved_yen": 0.0,
        "llm_regen": 0,
    },
    # provider → real remaining from rate-limit headers (optional)
    "ratelimit": {},  # {provider: {"remaining_requests": n, "remaining_tokens": n, "source": "header", "at": iso}}
    "exhausted": {},  # {provider: "YYYY-MM-DD"} 429 でその日ゼロ扱い
    "hydrated": False,
    "hydrate_next_at": 0.0,  # monotonic: 次回 hydrate 試行可
    "hydrate_backoff_sec": _HYDRATE_BACKOFF_INITIAL,
}


def _chirp_remaining_safe() -> dict | None:
    """Chirp 月次無料残。usage_log が無い／失敗時は None（UI は欠落を許容）。"""
    try:
        import usage_log as _ulog
        return _ulog.chirp_free_monthly_remaining()
    except Exception:
        return None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _tokyo_now() -> datetime:
    return datetime.now(TOKYO)


def _day_key(now: datetime | None = None) -> str:
    """日次キーは東京時間（Notion 月次と揃える）。"""
    d = now or _tokyo_now()
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc).astimezone(TOKYO)
    else:
        d = d.astimezone(TOKYO)
    return d.strftime("%Y-%m-%d")


def _month_key(now: datetime | None = None) -> str:
    """月次キーは東京時間。"""
    d = now or _tokyo_now()
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc).astimezone(TOKYO)
    else:
        d = d.astimezone(TOKYO)
    return d.strftime("%Y-%m")


def _empty_paid_day() -> dict[str, Any]:
    return {
        "llm_calls": 0, "llm_tokens": 0, "llm_in_tokens": 0, "llm_out_tokens": 0,
        "tts_requests": 0, "tts_chars": 0,
    }


def _empty_paid_month_fields() -> dict[str, Any]:
    return {
        "month_llm_calls": 0, "month_tts_chars": 0,
        "month_llm_in_tokens": 0, "month_llm_out_tokens": 0,
        "month_chirp_chars": 0, "month_gemini_tts_chars": 0,
        "month_gemini_tts_audio_tokens": 0, "month_gemini_tts_input_tokens": 0,
        "month_yen_seed": 0.0, "reserved_yen": 0.0, "llm_regen": 0,
    }


def _roll(now: datetime | None = None) -> None:
    """日付・月が変わったらカウンタを回す（ロック内で呼ぶ）。境界は東京時間。"""
    now = now or _tokyo_now()
    d, m = _day_key(now), _month_key(now)
    if _state["day"] != d:
        _state["day"] = d
        _state["free"] = {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0, "stt_sessions": 0}
        _state["paid"].update(_empty_paid_day())
        # exhausted は日次キーで判定するので掃除不要
    if _state["month"] != m:
        prev_month = _state["month"]
        _state["month"] = m
        _state["paid"].update(_empty_paid_month_fields())
        # 空→初回セットでは hydrate を落とさない（reset_for_tests の hydrated=True を守る）。
        # 実月が変わったときだけ fail-closed に戻す。
        if prev_month:
            _state["hydrated"] = False
            _state["hydrate_next_at"] = 0.0
            _state["hydrate_backoff_sec"] = _HYDRATE_BACKOFF_INITIAL


def reset_for_tests() -> None:
    with _lock:
        _state["day"] = ""
        _state["month"] = ""
        _state["free"] = {"llm_calls": 0, "llm_tokens": 0, "tts_requests": 0, "tts_chars": 0, "stt_sessions": 0}
        _state["paid"] = {
            **_empty_paid_day(),
            **_empty_paid_month_fields(),
        }
        _state["ratelimit"] = {}
        _state["exhausted"] = {}
        # 単体テストは Notion 無しでも有料経路を検証できるよう hydrated 済み扱い
        _state["hydrated"] = True
        _state["hydrate_next_at"] = 0.0
        _state["hydrate_backoff_sec"] = _HYDRATE_BACKOFF_INITIAL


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


def _estimate_llm_yen(
    provider: str,
    *,
    tin: int = 0,
    tout: int = 0,
    tokens: int = 0,
    calls: int = 0,
    cached_tin: int = 0,
) -> float:
    import usage_cost as cost
    if tin or tout or tokens or cached_tin:
        y, _ = cost.llm_token_yen(
            tin, tout, provider=provider, tokens=tokens or None, cached_tin=cached_tin,
        )
        return float(y)
    if calls:
        y, _ = cost.llm_call_yen_estimated(calls)
        return float(y)
    return 0.0


def _estimate_tts_yen(provider: str, chars: int, *, month_chirp_before: int | None = None) -> float:
    import usage_cost as cost
    n = max(0, int(chars or 0))
    p = (provider or "").lower()
    if p in ("chirp3_hd", "chirp", "chirp3"):
        before = month_chirp_before
        if before is None:
            before = int(_state["paid"].get("month_chirp_chars") or 0)
        y, _ = cost.chirp_yen(n, month_other_chars=before)
        return float(y)
    if p in ("gemini_tts",):
        # 予約は音声秒×25 トークン＋入力を保守的（多め）に見積もる
        at, inn = cost.gemini_tts_reserve_estimate(n)
        y, _ = cost.gemini_tts_yen(at, input_tokens=inn)
        return float(y)
    # 未知: 旧 1k 単価フォールバック
    return (n / 1000.0) * JPY_PER_PAID_TTS_1K_CHARS


def _local_paid_yen_unlocked() -> float:
    """プロセス内カウンタからの推定円（Notion seed と予約は含まない）。"""
    import usage_cost as cost
    tin = int(_state["paid"].get("month_llm_in_tokens") or 0)
    tout = int(_state["paid"].get("month_llm_out_tokens") or 0)
    cached = int(_state["paid"].get("month_llm_cached_tokens") or 0)
    calls = int(_state["paid"].get("month_llm_calls") or 0)
    if tin or tout or cached:
        llm_y, _ = cost.llm_token_yen(tin, tout, provider="gemini_paid", cached_tin=cached)
    elif calls:
        # トークン無しのときだけコール推定（¥0.8 パス）
        llm_y, _ = cost.llm_call_yen_estimated(calls)
    else:
        llm_y = 0.0
    chirp_n = int(_state["paid"].get("month_chirp_chars") or 0)
    gem_at = int(_state["paid"].get("month_gemini_tts_audio_tokens") or 0)
    gem_in = int(_state["paid"].get("month_gemini_tts_input_tokens") or 0)
    if not gem_at and not gem_in:
        # 旧カウンタ（文字）だけのときは保守推定
        gem_chars = int(_state["paid"].get("month_gemini_tts_chars") or 0)
        if gem_chars:
            gem_at, gem_in = cost.gemini_tts_reserve_estimate(gem_chars)
    # month_* は累計なので month_other=0 で「この累計」を評価
    chirp_y, _ = cost.chirp_yen(chirp_n, month_other_chars=0)
    gem_y, _ = cost.gemini_tts_yen(gem_at, input_tokens=gem_in)
    return float(llm_y) + float(chirp_y) + float(gem_y)


def _paid_yen_unlocked() -> float:
    seed = float(_state["paid"].get("month_yen_seed") or 0)
    reserved = float(_state["paid"].get("reserved_yen") or 0)
    return seed + _local_paid_yen_unlocked() + reserved


def paid_budget_ready() -> bool:
    """有料呼び出し可否。hydrate 成功まで fail-closed。"""
    with _lock:
        _roll()
        return bool(_state.get("hydrated"))


def can_use_llm(paid: bool, provider: str) -> tuple[bool, str]:
    """(ok, reason)。reason は空か fallback 理由。アプリ停止は APP_MONTHLY_BUDGET_JPY。"""
    with _lock:
        _roll()
        if _is_exhausted_unlocked(provider):
            return False, "quota"
        if paid:
            if not _state.get("hydrated"):
                return False, "hydrate_pending"
            if _state["paid"]["llm_calls"] >= PAID_DAILY_LLM_CALLS:
                return False, "daily_cap"
            yen = _paid_yen_unlocked()
            if yen >= APP_MONTHLY_BUDGET_JPY:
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
            if not _state.get("hydrated"):
                return False, "hydrate_pending"
            if _state["paid"]["tts_chars"] + max(0, chars) > PAID_DAILY_TTS_CHARS:
                return False, "daily_cap"
            yen = _paid_yen_unlocked()
            add = _estimate_tts_yen(provider, chars)
            if yen + add > APP_MONTHLY_BUDGET_JPY:
                return False, "monthly_budget"
        else:
            # 無料 TTS（gemini_tts を無料キーで使う場合など）はリクエスト数で見る
            if provider in ("gemini_tts",) and _state["free"]["tts_requests"] >= FREE_DAILY_TTS_REQUESTS:
                return False, "daily_cap"
        return True, ""


def record_llm(
    paid: bool,
    provider: str,
    tokens: int = 0,
    *,
    tin: int | None = None,
    tout: int | None = None,
    cached_tin: int | None = None,
    regen: bool = False,
) -> None:
    with _lock:
        _roll()
        bucket = _state["paid"] if paid else _state["free"]
        bucket["llm_calls"] = int(bucket.get("llm_calls") or 0) + 1
        tin_i = max(0, int(tin if tin is not None else 0))
        tout_i = max(0, int(tout if tout is not None else 0))
        cached_i = max(0, int(cached_tin if cached_tin is not None else 0))
        tok = max(0, int(tokens or 0))
        if not tok and (tin_i or tout_i):
            tok = tin_i + tout_i
        bucket["llm_tokens"] = int(bucket.get("llm_tokens") or 0) + tok
        if tin is not None or tout is not None:
            bucket["llm_in_tokens"] = int(bucket.get("llm_in_tokens") or 0) + tin_i
            bucket["llm_out_tokens"] = int(bucket.get("llm_out_tokens") or 0) + tout_i
        if cached_i:
            bucket["llm_cached_tokens"] = int(bucket.get("llm_cached_tokens") or 0) + cached_i
        if paid:
            _state["paid"]["month_llm_calls"] = int(_state["paid"].get("month_llm_calls") or 0) + 1
            if tin is not None or tout is not None:
                _state["paid"]["month_llm_in_tokens"] = int(_state["paid"].get("month_llm_in_tokens") or 0) + tin_i
                _state["paid"]["month_llm_out_tokens"] = int(_state["paid"].get("month_llm_out_tokens") or 0) + tout_i
            elif tok:
                # 合計のみ: 月次にも入力側へ寄せて記録（円推定は llm_token_yen の按分）
                inn = int(tok * _RESERVE_IN_FRAC)
                _state["paid"]["month_llm_in_tokens"] = int(_state["paid"].get("month_llm_in_tokens") or 0) + inn
                _state["paid"]["month_llm_out_tokens"] = int(_state["paid"].get("month_llm_out_tokens") or 0) + (tok - inn)
            if cached_i:
                _state["paid"]["month_llm_cached_tokens"] = (
                    int(_state["paid"].get("month_llm_cached_tokens") or 0) + cached_i
                )
            if regen:
                _state["paid"]["llm_regen"] = int(_state["paid"].get("llm_regen") or 0) + 1


def record_tts(
    paid: bool,
    provider: str,
    chars: int,
    *,
    from_cache: bool = False,
    audio_tokens: int | None = None,
    audio_sec: float | None = None,
    input_chars: int | None = None,
) -> None:
    """TTS 利用記録。from_cache=True のときは円・文字を加算しない（キャッシュヒット）。

    Gemini TTS は音声トークン（秒×25）と入力文字を別計上する。
    """
    if from_cache:
        return
    n = max(0, int(chars or 0))
    with _lock:
        _roll()
        bucket = _state["paid"] if paid else _state["free"]
        bucket["tts_requests"] = int(bucket.get("tts_requests") or 0) + 1
        bucket["tts_chars"] = int(bucket.get("tts_chars") or 0) + n
        if paid:
            _state["paid"]["month_tts_chars"] = int(_state["paid"].get("month_tts_chars") or 0) + n
            p = (provider or "").lower()
            if p in ("chirp3_hd", "chirp", "chirp3"):
                _state["paid"]["month_chirp_chars"] = int(_state["paid"].get("month_chirp_chars") or 0) + n
            elif p in ("gemini_tts",):
                import usage_cost as cost
                _state["paid"]["month_gemini_tts_chars"] = int(_state["paid"].get("month_gemini_tts_chars") or 0) + n
                at = max(0, int(audio_tokens or 0))
                if audio_sec is not None:
                    at = max(at, cost.gemini_tts_audio_tokens_from_sec(audio_sec))
                inn = max(0, int(input_chars if input_chars is not None else n))
                _state["paid"]["month_gemini_tts_audio_tokens"] = (
                    int(_state["paid"].get("month_gemini_tts_audio_tokens") or 0) + at
                )
                _state["paid"]["month_gemini_tts_input_tokens"] = (
                    int(_state["paid"].get("month_gemini_tts_input_tokens") or 0) + inn
                )


def reserve_llm(paid: bool, provider: str, est_tokens: int) -> tuple[bool, str, float]:
    """呼び出し前に推定円を予約。(ok, reason, reserved_yen)。無料は常に ok・予約 0。"""
    if not paid:
        return True, "", 0.0
    est = max(0, int(est_tokens or 0))
    with _lock:
        _roll()
        if not _state.get("hydrated"):
            return False, "hydrate_pending", 0.0
        if _is_exhausted_unlocked(provider):
            return False, "quota", 0.0
        if _state["paid"]["llm_calls"] >= PAID_DAILY_LLM_CALLS:
            return False, "daily_cap", 0.0
        add = _estimate_llm_yen(provider, tokens=est) if est else _estimate_llm_yen(provider, calls=1)
        yen = _paid_yen_unlocked()
        if yen + add > APP_MONTHLY_BUDGET_JPY:
            return False, "monthly_budget", 0.0
        _state["paid"]["reserved_yen"] = float(_state["paid"].get("reserved_yen") or 0) + add
        return True, "", add


def settle_llm(
    paid: bool,
    provider: str,
    *,
    reserved_yen: float = 0.0,
    tin: int = 0,
    tout: int = 0,
    tokens: int = 0,
    cached_tin: int = 0,
    failed: bool = False,
    regen: bool = False,
) -> None:
    """予約解放＋成功時は実測で record。失敗時は加算しない。"""
    with _lock:
        _roll()
        rel = max(0.0, float(reserved_yen or 0))
        cur = float(_state["paid"].get("reserved_yen") or 0)
        _state["paid"]["reserved_yen"] = max(0.0, cur - rel)
    if failed or not paid:
        return
    record_llm(
        paid, provider, tokens=tokens,
        tin=tin or None, tout=tout or None,
        cached_tin=cached_tin or None, regen=regen,
    )


def reserve_tts(paid: bool, provider: str, chars: int) -> tuple[bool, str, float]:
    """TTS 呼び出し前の予約。(ok, reason, reserved_yen)。hydrate 成功まで fail-closed。"""
    if not paid:
        return True, "", 0.0
    n = max(0, int(chars or 0))
    with _lock:
        _roll()
        if not _state.get("hydrated"):
            return False, "hydrate_pending", 0.0
        if _is_exhausted_unlocked(provider):
            return False, "quota", 0.0
        if _state["paid"]["tts_chars"] + n > PAID_DAILY_TTS_CHARS:
            return False, "daily_cap", 0.0
        add = _estimate_tts_yen(provider, n)
        yen = _paid_yen_unlocked()
        if yen + add > APP_MONTHLY_BUDGET_JPY:
            return False, "monthly_budget", 0.0
        _state["paid"]["reserved_yen"] = float(_state["paid"].get("reserved_yen") or 0) + add
        return True, "", add


def settle_tts(
    paid: bool,
    provider: str,
    chars: int,
    *,
    reserved_yen: float = 0.0,
    failed: bool = False,
    from_cache: bool = False,
    audio_tokens: int | None = None,
    audio_sec: float | None = None,
    input_chars: int | None = None,
) -> None:
    with _lock:
        _roll()
        rel = max(0.0, float(reserved_yen or 0))
        cur = float(_state["paid"].get("reserved_yen") or 0)
        _state["paid"]["reserved_yen"] = max(0.0, cur - rel)
    if failed or from_cache:
        return
    if not paid and from_cache:
        return
    record_tts(
        paid, provider, chars, from_cache=from_cache,
        audio_tokens=audio_tokens, audio_sec=audio_sec, input_chars=input_chars,
    )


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


def _mark_hydrate_failure_unlocked() -> None:
    """失敗時バックオフ（ロック内）。次回まで Notion を再照会しない。"""
    bo = float(_state.get("hydrate_backoff_sec") or _HYDRATE_BACKOFF_INITIAL)
    _state["hydrate_next_at"] = time.monotonic() + bo
    _state["hydrate_backoff_sec"] = min(bo * 2.0, _HYDRATE_BACKOFF_MAX)
    _state["hydrated"] = False


def hydrate_month_from_notion(*, force: bool = False) -> bool:
    """usage_log.month_total() から月次をシード。成功するまで有料は止める（fail-closed）。

    失敗時はバックオフし、snapshot のたびに Notion を叩かない。
    """
    with _lock:
        _roll()
        if _state.get("hydrated") and not force:
            return True
        if not force and time.monotonic() < float(_state.get("hydrate_next_at") or 0):
            return False
    try:
        import usage_log as usage_log_mod
    except Exception:
        with _lock:
            _mark_hydrate_failure_unlocked()
        return False
    try:
        tot = usage_log_mod.month_total()
    except Exception:
        with _lock:
            _mark_hydrate_failure_unlocked()
        return False
    if not isinstance(tot, dict) or not tot.get("ok"):
        with _lock:
            _mark_hydrate_failure_unlocked()
        return False
    with _lock:
        _roll()
        if _state.get("hydrated") and not force:
            return True
        yen = tot.get("yen_total")
        try:
            yen_f = float(yen) if yen is not None else 0.0
        except (TypeError, ValueError):
            yen_f = 0.0
        # 内訳があればカウンタへ、無ければ seed のみ
        chirp = tot.get("chirp_chars")
        gem = tot.get("gemini_tts_chars")
        tin = tot.get("llm_in_tokens")
        tout = tot.get("llm_out_tokens")
        calls = tot.get("paid_llm_calls")
        has_breakdown = any(v is not None for v in (chirp, gem, tin, tout, calls))
        if has_breakdown:
            if chirp is not None:
                _state["paid"]["month_chirp_chars"] = max(
                    int(_state["paid"].get("month_chirp_chars") or 0), int(chirp or 0)
                )
            if gem is not None:
                gem_i = int(gem or 0)
                _state["paid"]["month_gemini_tts_chars"] = max(
                    int(_state["paid"].get("month_gemini_tts_chars") or 0), gem_i
                )
                # 旧ログは文字のみ → 音声トークンを保守推定でシード
                gem_at = tot.get("gemini_tts_audio_tokens")
                if gem_at is not None:
                    _state["paid"]["month_gemini_tts_audio_tokens"] = max(
                        int(_state["paid"].get("month_gemini_tts_audio_tokens") or 0), int(gem_at or 0)
                    )
                elif gem_i:
                    import usage_cost as cost
                    est_at, est_in = cost.gemini_tts_reserve_estimate(gem_i)
                    _state["paid"]["month_gemini_tts_audio_tokens"] = max(
                        int(_state["paid"].get("month_gemini_tts_audio_tokens") or 0), est_at
                    )
                    _state["paid"]["month_gemini_tts_input_tokens"] = max(
                        int(_state["paid"].get("month_gemini_tts_input_tokens") or 0), est_in
                    )
            tts_sum = int(_state["paid"].get("month_chirp_chars") or 0) + int(
                _state["paid"].get("month_gemini_tts_chars") or 0
            )
            _state["paid"]["month_tts_chars"] = max(int(_state["paid"].get("month_tts_chars") or 0), tts_sum)
            if tin is not None:
                _state["paid"]["month_llm_in_tokens"] = max(
                    int(_state["paid"].get("month_llm_in_tokens") or 0), int(tin or 0)
                )
            if tout is not None:
                _state["paid"]["month_llm_out_tokens"] = max(
                    int(_state["paid"].get("month_llm_out_tokens") or 0), int(tout or 0)
                )
            if calls is not None:
                _state["paid"]["month_llm_calls"] = max(
                    int(_state["paid"].get("month_llm_calls") or 0), int(calls or 0)
                )
            # 内訳から円が出せるので seed は最小限（yen_total を下駄に）
            local = _local_paid_yen_unlocked()
            if yen_f > local:
                _state["paid"]["month_yen_seed"] = yen_f - local
            else:
                _state["paid"]["month_yen_seed"] = 0.0
        else:
            _state["paid"]["month_yen_seed"] = max(float(_state["paid"].get("month_yen_seed") or 0), yen_f)
        _state["hydrated"] = True
        _state["hydrate_next_at"] = 0.0
        _state["hydrate_backoff_sec"] = _HYDRATE_BACKOFF_INITIAL
        return True


def ensure_hydrated_for_paid() -> bool:
    """有料開始前に 1 回だけ（バックオフ考慮）hydrate を試す。"""
    if paid_budget_ready():
        return True
    return hydrate_month_from_notion()


def snapshot() -> dict:
    """/api/usage 用。秘密情報なし。"""
    # 未 hydrate ならバックオフ付きで Notion を試す（毎回は叩かない）
    if not _state.get("hydrated"):
        try:
            hydrate_month_from_notion()
        except Exception:
            pass
    with _lock:
        _roll()
        free = dict(_state["free"])
        paid = dict(_state["paid"])
        yen = round(_paid_yen_unlocked(), 1)
        rl = {k: dict(v) for k, v in _state["ratelimit"].items()}
        exhausted = {k: v for k, v in _state["exhausted"].items() if v == _state["day"]}
        chirp_used = int(paid.get("month_chirp_chars") or 0)
        try:
            import usage_cost as cost
            chirp_free_cap = int(cost.CHIRP_FREE_MONTHLY_CHARS)
        except Exception:
            chirp_free_cap = 1_000_000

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
            "note": "サーバー側はプロセスメモリ。Render 再起動でリセット。端末側 tally と大きい方を画面表示。無料の既定キャップは未検証のプレースホルダです。公式ダッシュボードの実数を優先してください。アプリは app_budget_jpy で停止し、month_budget_jpy は表示用天井です。",
            "app_budget_jpy": APP_MONTHLY_BUDGET_JPY,
            "chirp_free_chars_remaining": rem(chirp_free_cap, chirp_used),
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
                "llm_in_tokens_used": int(paid.get("llm_in_tokens") or 0),
                "llm_out_tokens_used": int(paid.get("llm_out_tokens") or 0),
                "tts_chars_used": paid["tts_chars"],
                "tts_requests_used": paid["tts_requests"],
                "llm_calls_cap": PAID_DAILY_LLM_CALLS,
                "tts_chars_cap": PAID_DAILY_TTS_CHARS,
                "llm_calls_remaining": paid_llm_rem,
                "tts_chars_remaining": paid_tts_rem,
                "month_llm_calls": paid["month_llm_calls"],
                "month_tts_chars": paid["month_tts_chars"],
                "month_llm_in_tokens": int(paid.get("month_llm_in_tokens") or 0),
                "month_llm_out_tokens": int(paid.get("month_llm_out_tokens") or 0),
                "month_chirp_chars": chirp_used,
                "month_gemini_tts_chars": int(paid.get("month_gemini_tts_chars") or 0),
                "month_gemini_tts_audio_tokens": int(paid.get("month_gemini_tts_audio_tokens") or 0),
                "month_gemini_tts_input_tokens": int(paid.get("month_gemini_tts_input_tokens") or 0),
                "llm_regen": int(paid.get("llm_regen") or 0),
                "month_budget_jpy": PAID_MONTHLY_BUDGET_JPY,
                "app_budget_jpy": APP_MONTHLY_BUDGET_JPY,
                "month_yen_used_estimated": yen,
                "month_yen_remaining_estimated": max(0.0, round(APP_MONTHLY_BUDGET_JPY - yen, 1)),
                "month_yen_remaining_hard_ceiling": max(0.0, round(PAID_MONTHLY_BUDGET_JPY - yen, 1)),
                "kind": "estimated",
                "unit_prices": {
                    "jpy_per_llm_call_fallback": JPY_PER_PAID_LLM_CALL,
                    "jpy_per_tts_1k_chars_fallback": JPY_PER_PAID_TTS_1K_CHARS,
                    "token_based": True,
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
                "gemini_3_5_flash_lite": {
                    "confirmed": True,
                    "model": "gemini-3.5-flash-lite",
                    "usd_per_1m_input": 0.30,
                    "usd_per_1m_output": 2.50,
                    "source": "https://aistudio.google.com/docs/models/gemini-3.5-flash-lite",
                    "note": "公式確認済み（2026-12-17）。円換算は USD_JPY 固定のため推定。",
                    "jpy_conversion": "estimated",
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
                "TEATENDER_APP_MONTHLY_BUDGET_JPY": APP_MONTHLY_BUDGET_JPY,
            },
            "chirp_free_monthly_remaining": _chirp_remaining_safe(),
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
