"""実測／推定の料金計算と、番組履歴からの簡易予測。

為替: 1 USD = 161.87 JPY（固定・オーナー指定）。
Gemini 3.8 Flash TTS（音声トークン）:
  音声 1 秒 = 25 トークン。
  出力: 2026-12-31 まで $9/1M、以降 $18/1M。
  テキスト入力: 2026-12-31 まで $0.50/1M、以降 $1.00/1M。
Chirp: 月 1M 無料のあと $30/1M。
Gemini 3.5 Flash-Lite（有料）: 入力 $0.30 / 出力 $2.50 per 1M tokens
  （ai.google.dev / AI Studio pricing・2026-12-17 確認。円換算は推定）。
コール単位の ¥0.8 はトークン不明時のフォールバックのみ。
"""
from __future__ import annotations

import math
from datetime import date, datetime, timezone, timedelta
from typing import Any

import usage as usage_mod

USD_JPY = 161.87
CHIRP_USD_PER_1M = 30.0
CHIRP_FREE_MONTHLY_CHARS = 1_000_000
# Gemini 3.8 Flash TTS（公式料金・オーナー指定）
GEMINI_TTS_AUDIO_TOKENS_PER_SEC = 25
GEMINI_TTS_USD_PER_1M_UNTIL = 9.0
GEMINI_TTS_USD_PER_1M_AFTER = 18.0
GEMINI_TTS_PRICE_CUTOVER = date(2026, 12, 31)  # この日まで旧単価、翌日から新単価
GEMINI_TTS_INPUT_USD_PER_1M_UNTIL = 0.50
GEMINI_TTS_INPUT_USD_PER_1M_AFTER = 1.00
# 予約見積: 文字あたり秒数を多めに（実際より高く）
GEMINI_TTS_RESERVE_SEC_PER_CHAR = 0.15
GEMINI_TTS_RESERVE_MIN_SEC = 1.0
GEMINI_TTS_RESERVE_INPUT_PAD = 1.25  # 入力トークンをやや多めに

# Gemini 3.5 Flash-Lite paid tier（公式・推定円換算用）
# Source: https://aistudio.google.com/docs/models/gemini-3.5-flash-lite (2026-12-17)
GEMINI_FLASH_LITE_USD_PER_1M_INPUT = 0.30
GEMINI_FLASH_LITE_USD_PER_1M_OUTPUT = 2.50
# コンテキストキャッシュ入力（公式のキャッシュ単価が無い場合は入力の約 10% を推定）
GEMINI_FLASH_LITE_USD_PER_1M_CACHED_INPUT = 0.03
# OpenAI GPT-6 Luna（usage.py / 公式確認済み）
OPENAI_USD_PER_1M_INPUT = 0.10
OPENAI_USD_PER_1M_OUTPUT = 0.50

# 予測の前提（オーナー目標）。表示用ハード天井は 1500、アプリ停止は APP_MONTHLY_BUDGET_JPY。
FORECAST_SHOWS = 60
FORECAST_MIN_PER_SHOW = 10.0
MONTHLY_CAP_JPY = float(
    getattr(usage_mod, "APP_MONTHLY_BUDGET_JPY", None)
    or getattr(usage_mod, "PAID_MONTHLY_BUDGET_JPY", 1500)
    or 1500
)
MIN_SHOWS_FOR_STRONG_FORECAST = 5


def tokyo_today() -> date:
    return datetime.now(timezone(timedelta(hours=9))).date()


def gemini_tts_usd_per_1m(on: date | None = None) -> float:
    d = on or tokyo_today()
    if d <= GEMINI_TTS_PRICE_CUTOVER:
        return GEMINI_TTS_USD_PER_1M_UNTIL
    return GEMINI_TTS_USD_PER_1M_AFTER


def gemini_tts_input_usd_per_1m(on: date | None = None) -> float:
    d = on or tokyo_today()
    if d <= GEMINI_TTS_PRICE_CUTOVER:
        return GEMINI_TTS_INPUT_USD_PER_1M_UNTIL
    return GEMINI_TTS_INPUT_USD_PER_1M_AFTER


def yen_from_usd(usd: float) -> float:
    return round(float(usd) * USD_JPY, 4)


def chirp_yen(chars: int, *, month_other_chars: int = 0) -> tuple[float, str]:
    """(yen, label measured|estimated). Chirp は文字数が実測。"""
    n = max(0, int(chars or 0))
    other = max(0, int(month_other_chars or 0))
    free = CHIRP_FREE_MONTHLY_CHARS
    billable = max(0, other + n - free) - max(0, other - free)
    usd = (billable / 1_000_000.0) * CHIRP_USD_PER_1M
    return round(yen_from_usd(usd), 2), "measured"


def gemini_tts_audio_tokens_from_sec(sec: float) -> int:
    """音声 1 秒 = 25 トークン（切り上げ）。"""
    s = max(0.0, float(sec or 0))
    if s <= 0:
        return 0
    return int(math.ceil(s * GEMINI_TTS_AUDIO_TOKENS_PER_SEC))


def gemini_tts_reserve_estimate(chars: int) -> tuple[int, int]:
    """予約用の保守的見積もり。(audio_tokens, input_tokens)。"""
    n = max(0, int(chars or 0))
    est_sec = max(GEMINI_TTS_RESERVE_MIN_SEC, n * GEMINI_TTS_RESERVE_SEC_PER_CHAR)
    audio_tokens = gemini_tts_audio_tokens_from_sec(est_sec)
    input_tokens = max(1, int(math.ceil(n * GEMINI_TTS_RESERVE_INPUT_PAD))) if n else 1
    return audio_tokens, input_tokens


def gemini_tts_yen(
    audio_tokens: int = 0,
    *,
    input_tokens: int = 0,
    audio_sec: float | None = None,
    input_chars: int | None = None,
    on: date | None = None,
    # 旧 API 互換: 文字数を渡された場合は予約と同程度の保守推定
    chars: int | None = None,
) -> tuple[float, str]:
    """音声トークン（出力）＋テキスト入力トークンの両方を計上。

    audio_sec があれば音声トークンを秒×25 で求める（実測優先）。
    """
    at = max(0, int(audio_tokens or 0))
    if audio_sec is not None:
        at = max(at, gemini_tts_audio_tokens_from_sec(audio_sec))
    inn = max(0, int(input_tokens or 0))
    if input_chars is not None and not inn:
        inn = max(0, int(input_chars))
    if chars is not None and not at and not inn:
        at, inn = gemini_tts_reserve_estimate(int(chars or 0))
        kind = "estimated"
    else:
        kind = "measured" if (at or inn) else "measured"
    usd = (inn / 1_000_000.0) * gemini_tts_input_usd_per_1m(on) + (
        at / 1_000_000.0
    ) * gemini_tts_usd_per_1m(on)
    return round(yen_from_usd(usd), 2), kind


def llm_call_yen_estimated(paid_calls: int) -> tuple[float, str]:
    """コール単位の既存推定（トークン単価が無い／未計測時のフォールバック）。"""
    yen = float(paid_calls or 0) * float(usage_mod.JPY_PER_PAID_LLM_CALL)
    return round(yen, 2), "estimated"


def llm_rates_usd_per_1m(provider: str | None = None) -> tuple[float, float]:
    """(input_usd_per_1m, output_usd_per_1m)。未知プロバイダは Flash-Lite 推定。"""
    p = (provider or "gemini_paid").strip().lower()
    if p in ("openai",):
        return OPENAI_USD_PER_1M_INPUT, OPENAI_USD_PER_1M_OUTPUT
    # gemini / gemini_paid / groq 等: Flash-Lite 公式単価を推定に使う
    return GEMINI_FLASH_LITE_USD_PER_1M_INPUT, GEMINI_FLASH_LITE_USD_PER_1M_OUTPUT


def llm_token_yen(
    tin: int = 0,
    tout: int = 0,
    *,
    provider: str | None = None,
    tokens: int | None = None,
    cached_tin: int = 0,
) -> tuple[float, str]:
    """トークン実測（または合計）からの推定円。tokens のみのときは入力扱い（保守的でないが単価は入力寄り）。

    Flash-Lite 単価は公式 USD。円は USD_JPY 固定換算のため kind=estimated。
    cached_tin はコンテキストキャッシュ入力（割引単価）。tin に含まれている場合は差し引く。
    """
    inn = max(0, int(tin or 0))
    out = max(0, int(tout or 0))
    cached = max(0, int(cached_tin or 0))
    if not inn and not out and not cached and tokens:
        # 合計のみ: 入力 70% / 出力 30% に按分（短い返事向けの粗い推定）
        t = max(0, int(tokens))
        inn, out = int(t * 0.7), t - int(t * 0.7)
    if not inn and not out and not cached:
        return 0.0, "estimated"
    # usageMetadata では promptTokenCount にキャッシュ分が含まれることがある
    billable_in = max(0, inn - cached) if cached else inn
    in_u, out_u = llm_rates_usd_per_1m(provider)
    cached_u = GEMINI_FLASH_LITE_USD_PER_1M_CACHED_INPUT
    p = (provider or "").strip().lower()
    if p in ("openai",):
        cached_u = in_u * 0.5  # 不明時は半額推定
    usd = (
        (billable_in / 1_000_000.0) * in_u
        + (out / 1_000_000.0) * out_u
        + (cached / 1_000_000.0) * cached_u
    )
    return round(yen_from_usd(usd), 4), "estimated"


def show_yen(
    *,
    paid_llm_calls: int = 0,
    chirp_chars: int = 0,
    gemini_tts_chars: int = 0,
    gemini_tts_audio_tokens: int = 0,
    gemini_tts_input_tokens: int = 0,
    month_chirp_before: int = 0,
    on: date | None = None,
    llm_in_tokens: int = 0,
    llm_out_tokens: int = 0,
    llm_provider: str | None = None,
) -> dict[str, Any]:
    """1番組の円内訳。トークンがあればトークン単価、なければコール推定。"""
    if llm_in_tokens or llm_out_tokens:
        llm_y, llm_k = llm_token_yen(llm_in_tokens, llm_out_tokens, provider=llm_provider)
    else:
        llm_y, llm_k = llm_call_yen_estimated(paid_llm_calls)
    chirp_y, chirp_k = chirp_yen(chirp_chars, month_other_chars=month_chirp_before)
    if gemini_tts_audio_tokens or gemini_tts_input_tokens:
        gem_y, gem_k = gemini_tts_yen(
            gemini_tts_audio_tokens,
            input_tokens=gemini_tts_input_tokens,
            on=on,
        )
    elif gemini_tts_chars:
        gem_y, gem_k = gemini_tts_yen(chars=gemini_tts_chars, on=on)
    else:
        gem_y, gem_k = 0.0, "measured"
    total = round(llm_y + chirp_y + gem_y, 2)
    kinds = {llm_k, chirp_k, gem_k}
    overall = "measured" if kinds == {"measured"} else ("mixed" if "measured" in kinds else "estimated")
    return {
        "total_jpy": total,
        "llm_jpy": llm_y,
        "llm_kind": llm_k,
        "chirp_jpy": chirp_y,
        "chirp_kind": chirp_k,
        "gemini_tts_jpy": gem_y,
        "gemini_tts_kind": gem_k,
        "kind": overall,
        "gemini_tts_usd_per_1m": gemini_tts_usd_per_1m(on),
        "gemini_tts_input_usd_per_1m": gemini_tts_input_usd_per_1m(on),
        "usd_jpy": USD_JPY,
    }


def unit_costs(
    *,
    yen: float,
    show_min: float,
    guest_chars: int,
    ai_chars: int,
) -> dict[str, Any]:
    y = float(yen or 0)
    sm = float(show_min or 0)
    gc = max(0, int(guest_chars or 0))
    ac = max(0, int(ai_chars or 0))
    return {
        "yen_per_show_min": round(y / sm, 4) if sm > 0 else None,
        "yen_per_guest_char": round(y / gc, 6) if gc > 0 else None,
        "yen_per_ai_char": round(y / ac, 6) if ac > 0 else None,
    }


def _safe_float(v, default=0.0) -> float:
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float] | None:
    """単純最小二乗: y = a + b x。点不足や分散ゼロなら None。"""
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    var = sum((x - mx) ** 2 for x in xs)
    if var <= 1e-12:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var
    a = my - b * mx
    return a, b


def correlation(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = sum((x - mx) ** 2 for x in xs) ** 0.5
    dy = sum((y - my) ** 2 for y in ys) ** 0.5
    if dx <= 1e-12 or dy <= 1e-12:
        return None
    return round(num / (dx * dy), 4)


def forecast_from_shows(shows: list[dict], *, target_shows: int = FORECAST_SHOWS, min_per_show: float = FORECAST_MIN_PER_SHOW) -> dict[str, Any]:
    """最近の番組から線形予測。

    各 show: {yen, show_min, guest_chars, ai_chars, llm_provider, ...}
    """
    rows = [s for s in shows if _safe_float(s.get("yen")) is not None]
    n = len(rows)
    weak = n < MIN_SHOWS_FOR_STRONG_FORECAST
    yens = [_safe_float(s.get("yen")) for s in rows]
    mins = [_safe_float(s.get("show_min")) for s in rows]
    gchars = [_safe_float(s.get("guest_chars")) for s in rows]
    achars = [_safe_float(s.get("ai_chars")) for s in rows]

    fit_min = linear_fit(mins, yens)
    fit_gc = linear_fit(gchars, yens)
    fit_ac = linear_fit(achars, yens)

    # 主予測: 分ベース。なければ平均×目標
    if fit_min:
        a, b = fit_min
        per_show = max(0.0, a + b * float(min_per_show))
        model = "linear_minutes"
    elif n:
        avg_min = sum(mins) / n if sum(mins) > 0 else float(min_per_show)
        avg_yen = sum(yens) / n
        rate = avg_yen / avg_min if avg_min > 0 else 0.0
        per_show = rate * float(min_per_show)
        model = "mean_rate"
    else:
        per_show = 0.0
        model = "none"

    month_proj = round(per_show * int(target_shows), 1)
    next_month_proj = month_proj  # 同じペース仮定
    cap = float(MONTHLY_CAP_JPY)
    # 今月これまでの実績
    used = round(sum(yens), 1)
    remaining_cap = max(0.0, round(cap - used, 1))
    # あと何番組で上限か
    if per_show > 1e-9:
        shows_to_cap = int(remaining_cap // per_show)
        hit_at_show = n + shows_to_cap + (1 if remaining_cap % per_show > 1e-9 else 0)
    else:
        shows_to_cap = None
        hit_at_show = None

    corr = {
        "yen_vs_show_min": correlation(mins, yens),
        "yen_vs_guest_chars": correlation(gchars, yens),
        "yen_vs_ai_chars": correlation(achars, yens),
        "yen_vs_avg_ai_reply": correlation(
            [_safe_float(s.get("avg_ai_reply")) for s in rows], yens
        ),
    }

    return {
        "shows_used": n,
        "weak": weak,
        "weak_note": (
            f"データが{n}番組しかないため予測は弱いです（目安 {MIN_SHOWS_FOR_STRONG_FORECAST} 番組以上）"
            if weak else ""
        ),
        "model": model,
        "fit_minutes": {"a": fit_min[0], "b": fit_min[1]} if fit_min else None,
        "fit_guest_chars": {"a": fit_gc[0], "b": fit_gc[1]} if fit_gc else None,
        "fit_ai_chars": {"a": fit_ac[0], "b": fit_ac[1]} if fit_ac else None,
        "yen_per_show_at_target": round(per_show, 2),
        "target_shows": int(target_shows),
        "target_min_per_show": float(min_per_show),
        "month_projection_jpy": month_proj,
        "next_month_projection_jpy": next_month_proj,
        "month_used_jpy": used,
        "month_cap_jpy": cap,
        "shows_until_cap": shows_to_cap,
        "hit_cap_at_show_index": hit_at_show,
        "correlations": corr,
        "usd_jpy": USD_JPY,
    }


def per_ai_table(shows: list[dict]) -> list[dict]:
    """プロバイダ別の実測トークン／文字と推定円の比較表。"""
    buckets: dict[str, dict[str, Any]] = {}
    for s in shows:
        key = str(s.get("llm_provider") or s.get("conversation_ai") or "—").split("/")[0].strip() or "—"
        b = buckets.setdefault(key, {
            "provider": key,
            "shows": 0,
            "paid_llm_calls": 0,
            "llm_in_tokens": 0,
            "llm_out_tokens": 0,
            "thoughts_tokens": 0,
            "chirp_chars": 0,
            "gemini_tts_chars": 0,
            "gemini_tts_audio_tokens": 0,
            "stt_sec": 0,
            "yen_total": 0.0,
            "show_min": 0.0,
            "guest_chars": 0,
            "ai_chars": 0,
        })
        b["shows"] += 1
        b["paid_llm_calls"] += int(s.get("paid_llm_calls") or 0)
        b["llm_in_tokens"] += int(s.get("llm_in_tokens") or 0)
        b["llm_out_tokens"] += int(s.get("llm_out_tokens") or 0)
        b["thoughts_tokens"] += int(s.get("thoughts_tokens") or 0)
        b["chirp_chars"] += int(s.get("chirp_chars") or 0)
        b["gemini_tts_chars"] += int(s.get("gemini_tts_chars") or 0)
        b["gemini_tts_audio_tokens"] += int(s.get("gemini_tts_audio_tokens") or 0)
        b["stt_sec"] += float(s.get("stt_sec") or 0)
        b["yen_total"] += _safe_float(s.get("yen"))
        b["show_min"] += _safe_float(s.get("show_min"))
        b["guest_chars"] += int(s.get("guest_chars") or 0)
        b["ai_chars"] += int(s.get("ai_chars") or 0)

    out = []
    for b in buckets.values():
        est = show_yen(
            paid_llm_calls=b["paid_llm_calls"],
            chirp_chars=b["chirp_chars"],
            gemini_tts_chars=b["gemini_tts_chars"],
            gemini_tts_audio_tokens=b["gemini_tts_audio_tokens"],
        )
        units = unit_costs(
            yen=b["yen_total"],
            show_min=b["show_min"],
            guest_chars=b["guest_chars"],
            ai_chars=b["ai_chars"],
        )
        out.append({
            **b,
            "yen_total": round(b["yen_total"], 2),
            "estimated_jpy": est["total_jpy"],
            "estimate_kind": est["kind"],
            "llm_tokens_kind": "measured" if (b["llm_in_tokens"] or b["llm_out_tokens"]) else "estimated",
            "tts_chars_kind": "measured",
            "unit_costs": units,
        })
    out.sort(key=lambda r: -r["yen_total"])
    return out
