"""音声認識結果を会話モデルへ渡す前の入力ゲート。

ブラウザ側（play.js）と同じ判定表を Python で固定し、単体テスト可能にする。
音声そのものは扱わない（RMS 集計値・確度・認識文のみ）。
"""
from __future__ import annotations

from typing import Any

# 確度が取れるときの下限（これ未満は破棄）。端末 STT では無いこともある。
CONFIDENCE_REJECT = 0.35
CONFIDENCE_HOLD = 0.55

# RMS：既存 VAD しきい値帯（感度中くらい）に合わせた目安
RMS_VOICE_FLOOR = 0.02
# 平均が高く変動が小さい → 定常騒音（地下鉄の走行音など）の候補
FLAT_NOISE_AVG_MIN = 0.08
FLAT_NOISE_RANGE_MAX = 0.045
# 声らしい：最大が平均より十分大きい、またはレンジがある
SPEECH_PEAK_RATIO = 1.55
SPEECH_RANGE_MIN = 0.035


def compact_len(text: str) -> int:
    return len((text or "").replace(" ", "").replace("\u3000", ""))


def is_too_short_utterance(text: str) -> bool:
    """既存 play.js isTooShortUtterance と同じ基準。"""
    t = (text or "").strip()
    if not t:
        return True
    compact = t.replace(" ", "").replace("\u3000", "")
    if len(compact) <= 1:
        return True
    if len(compact) == 1 and compact.isascii() and compact.isalpha():
        return True
    return False


def classify_rms(rms: dict[str, Any] | None) -> str:
    """音量推移の粗い分類: none | flat_noise | speech_like | weak | unknown。"""
    if not rms or not isinstance(rms, dict):
        return "unknown"
    n = int(rms.get("samples") or 0)
    if n < 3:
        return "unknown"
    try:
        avg = float(rms.get("avg") or 0)
        mn = float(rms.get("min") if rms.get("min") is not None else avg)
        mx = float(rms.get("max") if rms.get("max") is not None else avg)
    except (TypeError, ValueError):
        return "unknown"
    rng = max(0.0, mx - mn)
    if mx < RMS_VOICE_FLOOR and avg < RMS_VOICE_FLOOR:
        return "none"
    if avg >= FLAT_NOISE_AVG_MIN and rng <= FLAT_NOISE_RANGE_MAX:
        return "flat_noise"
    peak_ratio = (mx / avg) if avg > 1e-6 else 0.0
    if peak_ratio >= SPEECH_PEAK_RATIO or rng >= SPEECH_RANGE_MIN:
        return "speech_like"
    if avg >= RMS_VOICE_FLOOR:
        return "weak"
    return "none"


def evaluate_input_gate(
    transcript: str,
    *,
    confidence: float | None = None,
    rms: dict[str, Any] | None = None,
    clarify_count: int = 0,
    is_final: bool = True,
) -> dict[str, Any]:
    """認識文を LLM に渡してよいか判定する。

    Returns:
        decision: accept | hold | reject
        reason: 短い理由コード
        clarify: 聞き返しを一度だけ出してよいか
        rms_class: classify_rms の結果
        likely_speech: 人が話した可能性が高いか
    """
    text = (transcript or "").strip()
    rms_class = classify_rms(rms)
    likely_speech = rms_class in ("speech_like", "weak")

    if not text:
        return {
            "decision": "reject",
            "reason": "empty",
            "clarify": False,
            "rms_class": rms_class,
            "likely_speech": likely_speech,
        }

    if not is_final:
        return {
            "decision": "hold",
            "reason": "interim_only",
            "clarify": False,
            "rms_class": rms_class,
            "likely_speech": likely_speech,
        }

    if is_too_short_utterance(text):
        return {
            "decision": "hold",
            "reason": "too_short",
            "clarify": False,
            "rms_class": rms_class,
            "likely_speech": likely_speech,
        }

    if rms_class == "none":
        return {
            "decision": "reject",
            "reason": "no_voice_energy",
            "clarify": False,
            "rms_class": rms_class,
            "likely_speech": False,
        }

    if rms_class == "flat_noise":
        return {
            "decision": "reject",
            "reason": "flat_noise",
            "clarify": False,
            "rms_class": rms_class,
            "likely_speech": False,
        }

    conf = confidence
    if conf is not None:
        try:
            conf = float(conf)
        except (TypeError, ValueError):
            conf = None
    if conf is not None:
        if conf < CONFIDENCE_REJECT:
            clarify = bool(likely_speech and clarify_count < 1)
            return {
                "decision": "reject",
                "reason": "low_confidence",
                "clarify": clarify,
                "rms_class": rms_class,
                "likely_speech": likely_speech,
            }
        if conf < CONFIDENCE_HOLD and compact_len(text) < 8:
            return {
                "decision": "hold",
                "reason": "uncertain_short",
                "clarify": False,
                "rms_class": rms_class,
                "likely_speech": likely_speech,
            }

    # 確度なし・RMS 不明でも、短すぎず文としてある程度あるなら通す
    # （静かな環境・端末 STT で confidence が null のことが多い）
    if rms_class == "unknown" and conf is None and compact_len(text) < 3:
        return {
            "decision": "hold",
            "reason": "thin_unknown",
            "clarify": False,
            "rms_class": rms_class,
            "likely_speech": likely_speech,
        }

    return {
        "decision": "accept",
        "reason": "ok",
        "clarify": False,
        "rms_class": rms_class,
        "likely_speech": likely_speech,
    }


CLARIFY_LINES = {
    "ja": "ごめん、ちょっと聞き取れなかった。もう一度話してもらえる？",
    "en": "Sorry — I didn't quite catch that. Could you say it again?",
    "ko": "미안, 잘 못 들었어. 한 번만 더 말해 줄래?",
}


def clarify_line(lang: str) -> str:
    return CLARIFY_LINES.get(lang or "ja", CLARIFY_LINES["ja"])
