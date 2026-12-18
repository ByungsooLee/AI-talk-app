"""番組ごとの利用量をオーナー個人 Notion DB に非同期で残す。

環境変数:
  NOTION_TEATENDER_TOKEN  — Notion 連携トークン（台本取り込みと共用可）
  TEATENDER_USAGE_DB_ID   — 利用ログ用データベース ID

未設定なら静かに no-op（起動時に1回だけログ）。トークンは絶対に出さない。
書き込みは短タイムアウトのバックグラウンドスレッド。番組本体をブロックしない。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

import usage as usage_mod
import usage_cost as cost_mod

log = logging.getLogger("teatender.usage_log")

TOKEN_ENV = "NOTION_TEATENDER_TOKEN"
DB_ENV = "TEATENDER_USAGE_DB_ID"
NOTION_VERSION = "2022-06-28"
API = "https://api.notion.com/v1"

USD_JPY = cost_mod.USD_JPY
CHIRP_USD_PER_1M = cost_mod.CHIRP_USD_PER_1M
CHIRP_FREE_MONTHLY_CHARS = cost_mod.CHIRP_FREE_MONTHLY_CHARS
REQUEST_TIMEOUT_SEC = 8.0
MID_INTERVAL_SEC = 5 * 60
MAX_CALL_RECORDS = 80  # 番組内の呼び出し明細（ゲスト文は含めない）

KIND_END = "番組終了"
KIND_MID = "途中経過"
KIND_CAP = "上限到達"
KINDS = (KIND_END, KIND_MID, KIND_CAP)

SCENE_LABELS = {
    "practice": "練習",
    "daily": "ふだん",
    "gachi": "ガチ",
    "device": "端末だけ",
    "custom": "カスタム",
}
SCENE_SELECT = tuple(SCENE_LABELS.values())

_lock = threading.Lock()
_warned_disabled = False
_sessions: dict[str, "SessionAcc"] = {}
_chirp_month_key = ""
_chirp_month_chars = 0  # プロセス内の Chirp 累計（無料枠差し引き用）
# Notion 書き込みヘルス（失敗を握り潰さず検知・リトライ可能にする）
_write_health: dict[str, Any] = {
    "consecutive_failures": 0,
    "last_error": "",
    "last_ok_at": 0.0,
    "last_fail_at": 0.0,
    "last_kind": "",
}


def _token() -> str:
    return (os.environ.get(TOKEN_ENV) or "").strip()


def _db_id() -> str:
    return (os.environ.get(DB_ENV) or "").strip().replace("-", "")


def enabled() -> bool:
    return bool(_token() and _db_id())


def _warn_disabled_once() -> None:
    global _warned_disabled
    with _lock:
        if _warned_disabled:
            return
        _warned_disabled = True
    missing = []
    if not _token():
        missing.append(TOKEN_ENV)
    if not _db_id():
        missing.append(DB_ENV)
    log.info("usage_log disabled (unset: %s)", ", ".join(missing) or "unknown")


def reset_for_tests() -> None:
    global _warned_disabled, _chirp_month_key, _chirp_month_chars
    with _lock:
        _sessions.clear()
        _warned_disabled = False
        _chirp_month_key = ""
        _chirp_month_chars = 0
        _write_health["consecutive_failures"] = 0
        _write_health["last_error"] = ""
        _write_health["last_ok_at"] = 0.0
        _write_health["last_fail_at"] = 0.0
        _write_health["last_kind"] = ""


def write_health() -> dict[str, Any]:
    """Notion 書き込みの連続失敗などを返す（キー・トークンは含めない）。"""
    with _lock:
        return {
            "consecutive_failures": int(_write_health.get("consecutive_failures") or 0),
            "last_error": str(_write_health.get("last_error") or "")[:200],
            "last_ok_at": float(_write_health.get("last_ok_at") or 0),
            "last_fail_at": float(_write_health.get("last_fail_at") or 0),
            "last_kind": str(_write_health.get("last_kind") or ""),
        }


def _note_write_ok(kind: str = "") -> None:
    with _lock:
        _write_health["consecutive_failures"] = 0
        _write_health["last_error"] = ""
        _write_health["last_ok_at"] = time.time()
        if kind:
            _write_health["last_kind"] = str(kind)[:40]


def _note_write_fail(err: str, kind: str = "") -> None:
    with _lock:
        _write_health["consecutive_failures"] = int(_write_health.get("consecutive_failures") or 0) + 1
        _write_health["last_error"] = str(err or "")[:200]
        _write_health["last_fail_at"] = time.time()
        if kind:
            _write_health["last_kind"] = str(kind)[:40]


def scene_label(scene_id: str | None) -> str:
    sid = (scene_id or "daily").strip() or "daily"
    return SCENE_LABELS.get(sid, SCENE_LABELS["custom"])


def _tokyo_now() -> datetime:
    return datetime.now(timezone(timedelta(hours=9)))


def _iso_tokyo(dt: datetime | None = None) -> str:
    t = dt or _tokyo_now()
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone(timedelta(hours=9)))
    else:
        t = t.astimezone(timezone(timedelta(hours=9)))
    return t.strftime("%Y-%m-%dT%H:%M:%S+09:00")


class SessionAcc:
    """1番組分の累計（途中経過行も同じ累計を書く）。"""

    __slots__ = (
        "session_id", "scene", "lang", "started_at",
        "free_llm_calls", "paid_llm_calls", "paid_llm_tokens",
        "paid_llm_in_tokens", "paid_llm_out_tokens",
        "free_llm_in_tokens", "free_llm_out_tokens",
        "llm_in_tokens", "llm_out_tokens", "thoughts_tokens",
        "llm_provider", "llm_model", "llm_paid_key", "llm_fallback_count",
        "tts_engine", "paid_tts_chars", "chirp_chars", "gemini_tts_paid_chars",
        "stt_engine", "gemini_stt_sessions", "stt_sec",
        "turns", "guest_chars", "ai_chars", "show_min",
        "guest_share", "barge_ins", "redos", "avg_ai_reply",
        "calls", "last_flush_at", "ended", "memo",
    )

    def __init__(self, session_id: str):
        self.session_id = session_id
        self.scene = "ふだん"
        self.lang = "ja"
        self.started_at = _tokyo_now()
        self.free_llm_calls = 0
        self.paid_llm_calls = 0
        self.paid_llm_tokens = 0
        self.paid_llm_in_tokens = 0
        self.paid_llm_out_tokens = 0
        self.free_llm_in_tokens = 0
        self.free_llm_out_tokens = 0
        self.llm_in_tokens = 0
        self.llm_out_tokens = 0
        self.thoughts_tokens = 0
        self.llm_provider = ""
        self.llm_model = ""
        self.llm_paid_key = False
        self.llm_fallback_count = 0
        self.tts_engine = "browser"
        self.paid_tts_chars = 0
        self.chirp_chars = 0
        self.gemini_tts_paid_chars = 0
        self.stt_engine = "device"
        self.gemini_stt_sessions = 0
        self.stt_sec = 0.0
        self.turns = 0
        self.guest_chars = 0
        self.ai_chars = 0
        self.show_min = 0.0
        self.guest_share = 0.0
        self.barge_ins = 0
        self.redos = 0
        self.avg_ai_reply = 0.0
        self.calls: list[dict] = []
        self.last_flush_at = 0.0
        self.ended = False
        self.memo = ""

    def title(self) -> str:
        t = self.started_at.strftime("%Y-%m-%d %H:%M")
        return f"{t} {self.scene} {self.lang}"

    def conversation_ai(self) -> str:
        bits = [self.llm_provider or "—"]
        if self.llm_model:
            bits.append(self.llm_model)
        return " / ".join(bits)[:200]

    def _append_call(self, rec: dict) -> None:
        self.calls.append(rec)
        if len(self.calls) > MAX_CALL_RECORDS:
            self.calls = self.calls[-MAX_CALL_RECORDS:]

    def has_paid_usage(self) -> bool:
        """有料予算に載せる使用があるか（無料トークンのみなら False）。"""
        return bool(
            int(self.paid_llm_calls or 0)
            or int(self.paid_llm_tokens or 0)
            or int(self.paid_llm_in_tokens or 0)
            or int(self.paid_llm_out_tokens or 0)
            or int(self.chirp_chars or 0)
            or int(self.gemini_tts_paid_chars or 0)
            or int(self.paid_tts_chars or 0)
        )

    def estimate_jpy(self) -> float:
        """有料分のみの円推定。無料トークンは ¥0（予算に合算しない）。

        有料 LLM は実トークン（paid_llm_in/out）から usage.show_yen と同式。
        トークン未計測の有料コールのみ ¥0.8/call フォールバック。
        呼び出し側は _lock を保持しないこと（月次 Chirp カウンタ参照でロックを取る）。
        """
        if not self.has_paid_usage():
            return 0.0
        n = int(self.chirp_chars)
        with _lock:
            before, _ = _chirp_month_state_unlocked()
            other = max(0, before - n)
        pin = int(self.paid_llm_in_tokens or 0)
        pout = int(self.paid_llm_out_tokens or 0)
        detail = cost_mod.show_yen(
            paid_llm_calls=int(self.paid_llm_calls or 0) if not (pin or pout) else 0,
            chirp_chars=self.chirp_chars,
            gemini_tts_chars=self.gemini_tts_paid_chars,
            month_chirp_before=other,
            llm_in_tokens=pin,
            llm_out_tokens=pout,
            llm_provider=self.llm_provider or "gemini_paid",
        )
        return round(float(detail["total_jpy"]), 1)

    def measured_jpy(self) -> float:
        """有料分の実測寄せ円（無料は常に 0）。"""
        return self.estimate_jpy()

    def detail_text(self) -> str:
        """プロバイダ別サマリ（キー・ゲスト文なし）。"""
        parts = []
        if self.llm_provider:
            parts.append(
                f"llm={self.llm_provider} model={self.llm_model or '-'} "
                f"in={self.llm_in_tokens} out={self.llm_out_tokens} th={self.thoughts_tokens} "
                f"paid_calls={self.paid_llm_calls} free_calls={self.free_llm_calls} "
                f"fallback={self.llm_fallback_count}"
            )
        if self.chirp_chars or self.gemini_tts_paid_chars:
            parts.append(
                f"tts={self.tts_engine} chirp_chars={self.chirp_chars} "
                f"gemini_tts_chars={self.gemini_tts_paid_chars}"
            )
        if self.gemini_stt_sessions or self.stt_sec:
            parts.append(
                f"stt={self.stt_engine} sessions={self.gemini_stt_sessions} sec={round(self.stt_sec, 1)}"
            )
        return " | ".join(parts)[:1900]

    def to_row(self, kind: str, memo: str = "") -> dict[str, Any]:
        k = kind if kind in KINDS else KIND_MID
        note = (memo or self.memo or "")[:500]
        yen = self.estimate_jpy()
        return {
            "title": self.title()[:200],
            "datetime": _iso_tokyo(),
            "session_id": self.session_id,
            "kind": k,
            "scene": self.scene if self.scene in SCENE_SELECT else "カスタム",
            "lang": self.lang if self.lang in ("ja", "en", "ko") else "ja",
            "conversation_ai": self.conversation_ai(),
            "paid_llm_calls": int(self.paid_llm_calls),
            "paid_llm_tokens": int(self.paid_llm_tokens),
            "paid_llm_in_tokens": int(self.paid_llm_in_tokens),
            "paid_llm_out_tokens": int(self.paid_llm_out_tokens),
            "free_llm_calls": int(self.free_llm_calls),
            "free_llm_in_tokens": int(self.free_llm_in_tokens),
            "free_llm_out_tokens": int(self.free_llm_out_tokens),
            # 予算復元用: LLM入力/出力は有料分のみ（無料は合算しない）
            "llm_in_tokens": int(self.paid_llm_in_tokens),
            "llm_out_tokens": int(self.paid_llm_out_tokens),
            "thoughts_tokens": int(self.thoughts_tokens),
            "voice": str(self.tts_engine or "browser")[:120],
            "paid_tts_chars": int(self.paid_tts_chars),
            "chirp_chars": int(self.chirp_chars),
            "gemini_tts_chars": int(self.gemini_tts_paid_chars),
            "stt": str(self.stt_engine or "device")[:120],
            "gemini_stt_sessions": int(self.gemini_stt_sessions),
            "stt_sec": round(float(self.stt_sec or 0), 1),
            "turns": int(self.turns),
            "guest_chars": int(self.guest_chars),
            "ai_chars": int(self.ai_chars),
            "show_min": round(float(self.show_min or 0), 2),
            "guest_share": round(float(self.guest_share or 0), 3),
            "barge_ins": int(self.barge_ins),
            "redos": int(self.redos),
            "avg_ai_reply": round(float(self.avg_ai_reply or 0), 1),
            "estimated_jpy": yen,
            "measured_jpy": self.measured_jpy(),
            "detail": self.detail_text(),
            "memo": note,
            "calls": list(self.calls[-20:]),
        }


def _chirp_month_state_unlocked() -> tuple[int, int]:
    """(month_chars_before_this_add は呼び出し側で扱う)。ロック保持中に呼ぶ。"""
    global _chirp_month_key, _chirp_month_chars
    month = _tokyo_now().strftime("%Y-%m")
    if _chirp_month_key != month:
        _chirp_month_key = month
        _chirp_month_chars = 0
    return _chirp_month_chars, CHIRP_FREE_MONTHLY_CHARS


def _billable_chirp_chars(session_chirp: int, *, month_before: int | None = None) -> int:
    """セッション Chirp 累計のうち、月次無料1M超過分（推定）。"""
    n = max(0, int(session_chirp))
    if month_before is None:
        with _lock:
            before, free = _chirp_month_state_unlocked()
            # 月次カウンタは既にこのセッション分を含んでいる場合があるので、
            # before - n を「他分」として扱う
            other = max(0, before - n)
    else:
        other = max(0, int(month_before))
        free = CHIRP_FREE_MONTHLY_CHARS
    after = other + n
    return max(0, after - free) - max(0, other - free)


def _commit_chirp_month_unlocked(chars: int) -> None:
    global _chirp_month_chars
    _chirp_month_state_unlocked()
    _chirp_month_chars += max(0, int(chars))


def chirp_free_monthly_remaining() -> dict:
    """Chirp 月次無料枠（1M 文字）の残量。プロセス内カウンタベースの目安。"""
    with _lock:
        used, free = _chirp_month_state_unlocked()
    rem = max(0, int(free) - int(used))
    return {
        "used": int(used),
        "free_monthly": int(free),
        "remaining": rem,
        "label": "Chirp無料枠（月1M文字・プロセス内目安）",
    }


def get_or_create(session_id: str) -> SessionAcc | None:
    sid = (session_id or "").strip()
    if not sid:
        return None
    with _lock:
        acc = _sessions.get(sid)
        if acc is None:
            acc = SessionAcc(sid)
            _sessions[sid] = acc
            # 古いセッションを間引く
            if len(_sessions) > 80:
                oldest = sorted(_sessions.items(), key=lambda kv: kv[1].started_at)[:20]
                for k, _ in oldest:
                    if k != sid and _sessions[k].ended:
                        _sessions.pop(k, None)
        return acc


def bind_session(
    session_id: str,
    *,
    scene: str | None = None,
    lang: str | None = None,
    llm: str | None = None,
    tts: str | None = None,
    stt: str | None = None,
) -> SessionAcc | None:
    acc = get_or_create(session_id)
    if not acc:
        return None
    with _lock:
        if scene:
            if scene in SCENE_SELECT:
                acc.scene = scene
            else:
                acc.scene = scene_label(scene)
        if lang in ("ja", "en", "ko"):
            acc.lang = lang
        if llm:
            acc.llm_provider = str(llm)[:80]
        if tts:
            acc.tts_engine = str(tts)[:80]
        if stt:
            acc.stt_engine = str(stt)[:80]
    return acc


def note_llm(
    session_id: str,
    *,
    paid: bool,
    provider: str,
    tokens: int = 0,
    model: str = "",
    tin: int | None = None,
    tout: int | None = None,
    thoughts: int | None = None,
    candidates: int | None = None,
    fallback: bool = False,
    usage_kind: str = "estimated",
) -> None:
    """LLM 1 回分。tokens は後方互換の合計。tin/tout/thoughts があれば実測として積む。"""
    acc = get_or_create(session_id)
    if not acc:
        return
    tin_i = max(0, int(tin or 0))
    cand_i = max(0, int(candidates if candidates is not None else (tout or 0)))
    th_i = max(0, int(thoughts or 0))
    # 後方互換: tokens だけ渡された場合は paid_llm_tokens に加算
    legacy = max(0, int(tokens or 0))
    if tin is None and tout is None and thoughts is None and legacy:
        # 推定合計のみ
        tin_i, cand_i, th_i = 0, 0, 0
        add_tokens = legacy
        kind = "estimated"
    else:
        add_tokens = tin_i + cand_i + th_i
        kind = usage_kind or "measured"
    # 出力課金は candidates + thoughts（usage.settle_llm と同式）
    out_billable = cand_i + th_i
    with _lock:
        if paid:
            acc.paid_llm_calls += 1
            acc.paid_llm_tokens += add_tokens if add_tokens else legacy
            acc.paid_llm_in_tokens += tin_i
            acc.paid_llm_out_tokens += out_billable
            acc.llm_paid_key = True
        else:
            acc.free_llm_calls += 1
            acc.free_llm_in_tokens += tin_i
            acc.free_llm_out_tokens += out_billable
        # 表示用合計（予算計算には使わない）
        acc.llm_in_tokens += tin_i
        acc.llm_out_tokens += cand_i
        acc.thoughts_tokens += th_i
        if fallback:
            acc.llm_fallback_count += 1
        if provider:
            acc.llm_provider = str(provider)[:80]
        if model:
            acc.llm_model = str(model)[:120]
        acc._append_call({
            "t": _iso_tokyo(),
            "kind": "llm",
            "provider": str(provider or "")[:40],
            "model": str(model or "")[:80],
            "paid": bool(paid),
            "fallback": bool(fallback),
            "usage_kind": kind,
            "tin": tin_i,
            "tout": cand_i,
            "thoughts": th_i,
        })


def note_tts(
    session_id: str,
    *,
    paid: bool,
    provider: str,
    chars: int,
    audio_tokens: int | None = None,
    audio_sec: float | None = None,
) -> None:
    acc = get_or_create(session_id)
    if not acc:
        return
    n = max(0, int(chars or 0))
    with _lock:
        if provider:
            acc.tts_engine = str(provider)[:80]
        if paid:
            acc.paid_tts_chars += n
            if provider == "chirp3_hd":
                acc.chirp_chars += n
                _commit_chirp_month_unlocked(n)
            elif provider == "gemini_tts":
                acc.gemini_tts_paid_chars += n
        acc._append_call({
            "t": _iso_tokyo(),
            "kind": "tts",
            "provider": str(provider or "")[:40],
            "paid": bool(paid),
            "usage_kind": "measured",
            "chars": n,
            "audio_tokens": int(audio_tokens) if audio_tokens is not None else None,
            "audio_sec": float(audio_sec) if audio_sec is not None else None,
        })


def note_stt(
    session_id: str,
    *,
    engine: str = "gemini_live",
    sessions: int = 1,
    duration_sec: float = 0.0,
    tokens: int | None = None,
) -> None:
    acc = get_or_create(session_id)
    if not acc:
        return
    sec = max(0.0, float(duration_sec or 0))
    with _lock:
        if engine:
            acc.stt_engine = str(engine)[:80]
        if engine == "gemini_live":
            acc.gemini_stt_sessions += max(0, int(sessions or 0))
            acc.stt_sec += sec
        acc._append_call({
            "t": _iso_tokyo(),
            "kind": "stt",
            "provider": str(engine or "")[:40],
            "paid": engine == "gemini_live",
            "usage_kind": "measured" if sec or tokens else "estimated",
            "sec": round(sec, 1),
            "tokens": int(tokens) if tokens is not None else None,
        })


def note_quality(
    session_id: str,
    *,
    turns: int | None = None,
    guest_chars: int | None = None,
    ai_chars: int | None = None,
    show_min: float | None = None,
    barge_ins: int | None = None,
    redos: int | None = None,
) -> None:
    """会話サイズ・品質シグナル（ゲスト本文は受け取らない）。"""
    acc = get_or_create(session_id)
    if not acc:
        return
    with _lock:
        if turns is not None:
            acc.turns = max(0, int(turns))
        if guest_chars is not None:
            acc.guest_chars = max(0, int(guest_chars))
        if ai_chars is not None:
            acc.ai_chars = max(0, int(ai_chars))
        if show_min is not None:
            acc.show_min = max(0.0, float(show_min))
        if barge_ins is not None:
            acc.barge_ins = max(0, int(barge_ins))
        if redos is not None:
            acc.redos = max(0, int(redos))
        total = acc.guest_chars + acc.ai_chars
        acc.guest_share = (acc.guest_chars / total) if total > 0 else 0.0
        acc.avg_ai_reply = (acc.ai_chars / acc.turns) if acc.turns > 0 else 0.0


def snapshot_session(session_id: str) -> dict | None:
    acc = get_or_create(session_id)
    if not acc:
        return None
    return acc.to_row(KIND_MID)


def _rt(content: str) -> dict:
    return {"rich_text": [{"type": "text", "text": {"content": str(content or "")[:2000]}}]}


def _title(content: str) -> dict:
    return {"title": [{"type": "text", "text": {"content": str(content or "")[:200]}}]}


def _num(v: float | int) -> dict:
    return {"number": float(v) if v is not None else 0}


def _select(name: str) -> dict:
    return {"select": {"name": str(name)}}


def _date(iso: str) -> dict:
    return {"date": {"start": iso}}


def row_to_notion_properties(row: dict) -> dict:
    """Notion DB プロパティ（日本語名・型）へ変換。ゲスト本文・キーは含めない。"""
    props = {
        "タイトル": _title(row.get("title") or ""),
        "日時": _date(row.get("datetime") or _iso_tokyo()),
        "セッションID": _rt(row.get("session_id") or ""),
        "種別": _select(row.get("kind") or KIND_MID),
        "シーン": _select(row.get("scene") or "ふだん"),
        "言語": _select(row.get("lang") or "ja"),
        "会話AI": _rt(row.get("conversation_ai") or ""),
        "有料LLM回数": _num(row.get("paid_llm_calls") or 0),
        "有料LLMトークン": _num(row.get("paid_llm_tokens") or 0),
        "無料LLM回数": _num(row.get("free_llm_calls") or 0),
        # 予算復元用: 入力/出力は有料分のみ（無料トークンは合算しない）
        "LLM入力トークン": _num(row.get("paid_llm_in_tokens") if row.get("paid_llm_in_tokens") is not None else row.get("llm_in_tokens") or 0),
        "LLM出力トークン": _num(row.get("paid_llm_out_tokens") if row.get("paid_llm_out_tokens") is not None else row.get("llm_out_tokens") or 0),
        "思考トークン": _num(row.get("thoughts_tokens") or 0),
        "声": _rt(row.get("voice") or ""),
        "有料TTS文字数": _num(row.get("paid_tts_chars") or 0),
        "Chirp文字数": _num(row.get("chirp_chars") or 0),
        "GeminiTTS文字数": _num(row.get("gemini_tts_chars") or 0),
        "認識": _rt(row.get("stt") or ""),
        "Gemini認識セッション": _num(row.get("gemini_stt_sessions") or 0),
        "STT秒": _num(row.get("stt_sec") or 0),
        "ターン数": _num(row.get("turns") or 0),
        "ゲスト文字数": _num(row.get("guest_chars") or 0),
        "AI文字数": _num(row.get("ai_chars") or 0),
        "番組分": _num(row.get("show_min") or 0),
        "ゲスト話割合": _num(row.get("guest_share") or 0),
        "割り込み回数": _num(row.get("barge_ins") or 0),
        "言い直し回数": _num(row.get("redos") or 0),
        "AI平均返答文字": _num(row.get("avg_ai_reply") or 0),
        "推定円": _num(row.get("estimated_jpy") or 0),
        "実測円": _num(row.get("measured_jpy") or row.get("estimated_jpy") or 0),
        "明細": _rt(row.get("detail") or ""),
        "メモ": _rt(row.get("memo") or ""),
    }
    return props


def _scrub(text: str, token: str) -> str:
    t = str(text or "")
    return t.replace(token, "***") if token else t


def _http_json(method: str, path: str, body: dict | None, token: str) -> dict:
    headers = {
        "Authorization": "Bearer " + token,
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, method=method, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SEC) as res:
            raw = res.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"notion_http_{e.code}:{_scrub(detail, token)}") from e
    except Exception as e:
        raise RuntimeError(f"notion_network:{type(e).__name__}") from e


# 既存 DB（PR#21）向けの最小セット。拡張プロパティ未追加でも書き込めるようにする。
_CORE_PROP_KEYS = (
    "タイトル", "日時", "セッションID", "種別", "シーン", "言語", "会話AI",
    "有料LLM回数", "有料LLMトークン", "無料LLM回数", "声", "有料TTS文字数",
    "認識", "Gemini認識セッション", "推定円", "メモ",
)


def create_page_sync(row: dict, *, http_json=None) -> dict:
    """同期書き込み（テスト用）。本番は flush_async 経由。

    拡張プロパティが DB に無い場合はコアのみで再試行する。
    """
    if not enabled():
        _warn_disabled_once()
        return {"ok": False, "reason": "disabled"}
    token = _token()
    db = _db_id()
    # Notion API はハイフン付き UUID も受け付けるが、両方試せるよう正規化済みを使う
    db_fmt = db
    if len(db) == 32:
        db_fmt = f"{db[:8]}-{db[8:12]}-{db[12:16]}-{db[16:20]}-{db[20:]}"
    props = row_to_notion_properties(row)
    fn = http_json or (lambda m, p, b: _http_json(m, p, b, token))
    payload = {
        "parent": {"database_id": db_fmt},
        "properties": props,
    }
    try:
        return fn("POST", "/pages", payload)
    except RuntimeError as e:
        msg = str(e)
        if "notion_http_400" not in msg and "notion_http_404" not in msg:
            raise
        core = {k: props[k] for k in _CORE_PROP_KEYS if k in props}
        payload = {"parent": {"database_id": db_fmt}, "properties": core}
        log.warning("usage_log falling back to core Notion props")
        return fn("POST", "/pages", payload)


def apply_quality_payload(session_id: str, body: dict | None) -> None:
    """クライアントからの品質・STT秒を反映（本文は受け取らない）。"""
    if not body:
        return
    q = body.get("quality") if isinstance(body.get("quality"), dict) else body
    try:
        note_quality(
            session_id,
            turns=_optional_int(q.get("turns")),
            guest_chars=_optional_int(q.get("guest_chars")),
            ai_chars=_optional_int(q.get("ai_chars")),
            show_min=_optional_float(q.get("show_min")),
            barge_ins=_optional_int(q.get("barge_ins")),
            redos=_optional_int(q.get("redos")),
        )
    except Exception:
        pass
    # STT 秒は加算ではなくクライアント累計で上書き
    stt_sec = q.get("stt_sec")
    if stt_sec is not None:
        acc = get_or_create(session_id)
        if acc:
            with _lock:
                try:
                    acc.stt_sec = max(0.0, float(stt_sec))
                except (TypeError, ValueError):
                    pass


def _optional_int(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _optional_float(v) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def flush_async(
    session_id: str,
    kind: str,
    memo: str = "",
    *,
    force: bool = False,
    quality: dict | None = None,
) -> bool:
    """バックグラウンドで1行書く。失敗しても番組には影響しない。"""
    if not enabled():
        _warn_disabled_once()
        return False
    acc = get_or_create(session_id)
    if not acc:
        return False
    if quality:
        apply_quality_payload(session_id, quality)
    with _lock:
        if acc.ended and kind == KIND_MID and not force:
            return False
        if kind == KIND_END:
            acc.ended = True
        acc.last_flush_at = time.monotonic()
    # to_row / estimate はロック外（ネスト取得を避ける）
    try:
        row = acc.to_row(kind, memo=memo)
    except Exception as e:
        log.warning("usage_log row build failed: %s", str(e)[:120])
        return False

    def _run():
        try:
            create_page_sync(row)
            _note_write_ok(kind)
            log.info("usage_log wrote kind=%s sid=%s", kind, session_id[:8])
        except Exception as e:
            msg = _scrub(str(e), _token())[:200]
            _note_write_fail(msg, kind)
            log.warning(
                "usage_log write failed (consecutive=%s): %s",
                write_health().get("consecutive_failures"),
                msg,
            )

    th = threading.Thread(target=_run, name="usage-log", daemon=True)
    th.start()
    return True


def maybe_mid_flush(session_id: str, *, interval_sec: float = MID_INTERVAL_SEC) -> bool:
    acc = get_or_create(session_id)
    if not acc or acc.ended:
        return False
    with _lock:
        if (time.monotonic() - float(acc.last_flush_at or 0)) < interval_sec:
            return False
    return flush_async(session_id, KIND_MID)


def flush_cap(session_id: str, memo: str = "") -> bool:
    return flush_async(session_id, KIND_CAP, memo=memo[:200])


def flush_end(session_id: str, memo: str = "") -> bool:
    return flush_async(session_id, KIND_END, memo=memo[:200])


def _parse_prop_number(prop: dict | None) -> float:
    if not prop:
        return 0.0
    n = prop.get("number")
    try:
        return float(n or 0)
    except (TypeError, ValueError):
        return 0.0


def _parse_prop_rich(prop: dict | None) -> str:
    if not prop:
        return ""
    parts = prop.get("rich_text") or []
    return "".join((p.get("plain_text") or p.get("text", {}).get("content") or "") for p in parts)


def _parse_prop_date(prop: dict | None) -> str:
    if not prop:
        return ""
    d = prop.get("date") or {}
    return str(d.get("start") or "")


def query_month_rows(*, year: int | None = None, month: int | None = None, http_json=None) -> list[dict]:
    """当月の行を Notion から取得（ページング）。"""
    if not enabled():
        _warn_disabled_once()
        return []
    now = _tokyo_now()
    y = int(year or now.year)
    m = int(month or now.month)
    start = f"{y:04d}-{m:02d}-01"
    if m == 12:
        end = f"{y + 1:04d}-01-01"
    else:
        end = f"{y:04d}-{m + 1:02d}-01"
    token = _token()
    db = _db_id()
    db_fmt = db
    if len(db) == 32:
        db_fmt = f"{db[:8]}-{db[8:12]}-{db[12:16]}-{db[16:20]}-{db[20:]}"
    fn = http_json or (lambda method, path, body: _http_json(method, path, body, token))
    out: list[dict] = []
    cursor = None
    while True:
        body: dict[str, Any] = {
            "filter": {
                "and": [
                    {"property": "日時", "date": {"on_or_after": start}},
                    {"property": "日時", "date": {"before": end}},
                ]
            },
            "page_size": 100,
        }
        if cursor:
            body["start_cursor"] = cursor
        j = fn("POST", f"/databases/{db_fmt}/query", body)
        for page in j.get("results") or []:
            props = page.get("properties") or {}
            out.append(_row_from_notion_props(props, page_id=page.get("id") or ""))
        if not j.get("has_more") or not j.get("next_cursor"):
            break
        cursor = j["next_cursor"]
    return out


def _row_from_notion_props(props: dict, *, page_id: str = "") -> dict:
    """Notion プロパティ → 分析用の平らな dict。"""
    measured = _parse_prop_number(props.get("実測円"))
    estimated = _parse_prop_number(props.get("推定円"))
    yen = measured if measured else estimated
    paid_calls = int(_parse_prop_number(props.get("有料LLM回数")))
    paid_tok = int(_parse_prop_number(props.get("有料LLMトークン")))
    free_calls = int(_parse_prop_number(props.get("無料LLM回数")))
    tin = int(_parse_prop_number(props.get("LLM入力トークン")))
    tout = int(_parse_prop_number(props.get("LLM出力トークン")))
    # 新ログは LLM入力/出力に有料分のみを書く。有料回数が無い行のトークンは予算に入れない。
    paid_in = tin if (paid_calls or paid_tok) else 0
    paid_out = tout if (paid_calls or paid_tok) else 0
    return {
        "session_id": _parse_prop_rich(props.get("セッションID")),
        "datetime": _parse_prop_date(props.get("日時")),
        "kind": ((props.get("種別") or {}).get("select") or {}).get("name") or "",
        "conversation_ai": _parse_prop_rich(props.get("会話AI")),
        "llm_provider": (_parse_prop_rich(props.get("会話AI")) or "").split("/")[0].strip(),
        "paid_llm_calls": paid_calls,
        "paid_llm_tokens": paid_tok,
        "free_llm_calls": free_calls,
        "llm_in_tokens": tin,
        "llm_out_tokens": tout,
        "paid_llm_in_tokens": paid_in,
        "paid_llm_out_tokens": paid_out,
        "thoughts_tokens": int(_parse_prop_number(props.get("思考トークン"))),
        "chirp_chars": int(_parse_prop_number(props.get("Chirp文字数"))),
        "gemini_tts_chars": int(_parse_prop_number(props.get("GeminiTTS文字数"))),
        "paid_tts_chars": int(_parse_prop_number(props.get("有料TTS文字数"))),
        "stt_sec": _parse_prop_number(props.get("STT秒")),
        "gemini_stt_sessions": int(_parse_prop_number(props.get("Gemini認識セッション"))),
        "turns": int(_parse_prop_number(props.get("ターン数"))),
        "guest_chars": int(_parse_prop_number(props.get("ゲスト文字数"))),
        "ai_chars": int(_parse_prop_number(props.get("AI文字数"))),
        "show_min": _parse_prop_number(props.get("番組分")),
        "guest_share": _parse_prop_number(props.get("ゲスト話割合")),
        "barge_ins": int(_parse_prop_number(props.get("割り込み回数"))),
        "redos": int(_parse_prop_number(props.get("言い直し回数"))),
        "avg_ai_reply": _parse_prop_number(props.get("AI平均返答文字")),
        "estimated_jpy": estimated,
        "measured_jpy": measured,
        "yen": yen,
        "detail": _parse_prop_rich(props.get("明細")),
        "id": page_id,
    }


def latest_shows_from_rows(rows: list[dict]) -> list[dict]:
    """セッションごとに最新行だけ（分析・合算用）。"""
    latest: dict[str, dict] = {}
    for r in rows:
        sid = (r.get("session_id") or "").strip() or (r.get("id") or "")
        if not sid:
            continue
        prev = latest.get(sid)
        if prev is None or str(r.get("datetime") or "") >= str(prev.get("datetime") or ""):
            latest[sid] = r
    return sorted(latest.values(), key=lambda x: str(x.get("datetime") or ""))


def analysis_from_rows(rows: list[dict]) -> dict:
    """今月の番組行から分析ビュー用ペイロード。"""
    shows = latest_shows_from_rows(rows)
    # yen が無い古い行は estimated_jpy で埋める
    for s in shows:
        if not s.get("yen"):
            s["yen"] = float(s.get("measured_jpy") or s.get("estimated_jpy") or 0)
    table = cost_mod.per_ai_table(shows)
    forecast = cost_mod.forecast_from_shows(shows)
    # 品質シグナルとの相関を追加
    yens = [float(s.get("yen") or 0) for s in shows]
    corr = dict(forecast.get("correlations") or {})
    corr["yen_vs_barge_ins"] = cost_mod.correlation(
        [float(s.get("barge_ins") or 0) for s in shows], yens
    )
    corr["yen_vs_redos"] = cost_mod.correlation(
        [float(s.get("redos") or 0) for s in shows], yens
    )
    corr["yen_vs_guest_share"] = cost_mod.correlation(
        [float(s.get("guest_share") or 0) for s in shows], yens
    )
    forecast["correlations"] = corr
    units_all = cost_mod.unit_costs(
        yen=sum(yens),
        show_min=sum(float(s.get("show_min") or 0) for s in shows),
        guest_chars=sum(int(s.get("guest_chars") or 0) for s in shows),
        ai_chars=sum(int(s.get("ai_chars") or 0) for s in shows),
    )
    now = _tokyo_now()
    return {
        "ok": True,
        "month": now.strftime("%Y-%m"),
        "shows": len(shows),
        "rows_raw": len(rows),
        "per_ai": table,
        "forecast": forecast,
        "unit_costs": units_all,
        "pricing": {
            "usd_jpy": USD_JPY,
            "chirp_usd_per_1m": CHIRP_USD_PER_1M,
            "chirp_free_monthly_chars": CHIRP_FREE_MONTHLY_CHARS,
            "gemini_tts_usd_per_1m": cost_mod.gemini_tts_usd_per_1m(),
            "gemini_tts_cutover": str(cost_mod.GEMINI_TTS_PRICE_CUTOVER),
            "jpy_per_paid_llm_call": float(usage_mod.JPY_PER_PAID_LLM_CALL),
        },
        "label": "利用分析（個人用）",
        "source": "notion",
    }


def _row_is_paid_budget(r: dict) -> bool:
    """有料月間予算に載せる番組か（無料のみのトークンは除外）。"""
    if (
        int(r.get("paid_llm_calls") or 0)
        or int(r.get("paid_llm_tokens") or 0)
        or int(r.get("paid_llm_in_tokens") or 0)
        or int(r.get("paid_llm_out_tokens") or 0)
        or int(r.get("chirp_chars") or 0)
        or int(r.get("gemini_tts_chars") or 0)
        or int(r.get("paid_tts_chars") or 0)
    ):
        return True
    # 明示的に無料のみ（有料フラグなし）
    if int(r.get("free_llm_calls") or 0) > 0:
        return False
    # 旧分析行: paid/free キー無しで円だけある
    if "paid_llm_calls" not in r and "free_llm_calls" not in r:
        yen = float(r.get("yen") or r.get("measured_jpy") or r.get("estimated_jpy") or 0)
        return yen > 0
    return False


def _paid_tokens_from_row(r: dict) -> tuple[int, int]:
    """行から有料 in/out を取る。旧行は free_llm_calls==0 のときのみ llm_* を信頼。"""
    pin = int(r.get("paid_llm_in_tokens") or 0)
    pout = int(r.get("paid_llm_out_tokens") or 0)
    if pin or pout:
        return pin, pout
    if int(r.get("free_llm_calls") or 0) == 0 and (
        int(r.get("paid_llm_calls") or 0) or int(r.get("paid_llm_tokens") or 0)
    ):
        pin = int(r.get("llm_in_tokens") or 0)
        pout = int(r.get("llm_out_tokens") or 0) + int(r.get("thoughts_tokens") or 0)
    return pin, pout


def yen_from_paid_row(r: dict) -> float:
    """保存時と同じ show_yen 式で有料円を再計算（無料行は 0）。"""
    if not _row_is_paid_budget(r):
        return 0.0
    pin, pout = _paid_tokens_from_row(r)
    prov = (r.get("llm_provider") or r.get("conversation_ai") or "gemini_paid")
    if isinstance(prov, str) and "/" in prov:
        prov = prov.split("/")[0].strip()
    # トークン／有料コール／TTS が無い旧行は保存円をそのまま使う
    if not (pin or pout) and not int(r.get("paid_llm_calls") or 0) and not int(
        r.get("chirp_chars") or 0
    ) and not int(r.get("gemini_tts_chars") or 0):
        return round(float(r.get("yen") or r.get("measured_jpy") or r.get("estimated_jpy") or 0), 1)
    detail = cost_mod.show_yen(
        paid_llm_calls=int(r.get("paid_llm_calls") or 0) if not (pin or pout) else 0,
        chirp_chars=int(r.get("chirp_chars") or 0),
        gemini_tts_chars=int(r.get("gemini_tts_chars") or 0),
        llm_in_tokens=pin,
        llm_out_tokens=pout,
        llm_provider=prov or "gemini_paid",
    )
    return round(float(detail["total_jpy"]), 1)


def month_total_from_rows(rows: list[dict]) -> dict:
    """セッションIDごとに最新行だけを残し、有料分のみ合算（無料は ¥0・トークン除外）。"""
    latest = latest_shows_from_rows(rows)
    total = 0.0
    chirp = gem_tts = tin = tout = paid_calls = paid_sessions = 0
    for r in latest:
        if not _row_is_paid_budget(r):
            continue
        paid_sessions += 1
        yen = yen_from_paid_row(r)
        total += yen
        chirp += int(r.get("chirp_chars") or 0)
        gem_tts += int(r.get("gemini_tts_chars") or 0)
        pin, pout = _paid_tokens_from_row(r)
        tin += pin
        tout += pout
        paid_calls += int(r.get("paid_llm_calls") or 0)
    total = round(total, 1)
    now = _tokyo_now()
    return {
        "ok": True,
        "month": now.strftime("%Y-%m"),
        "yen_total": total,
        "chirp_chars": chirp,
        "gemini_tts_chars": gem_tts,
        "llm_in_tokens": tin,
        "llm_out_tokens": tout,
        "paid_llm_calls": paid_calls,
        "sessions": paid_sessions,
        "sessions_all": len(latest),
        "rows_raw": len(rows),
        "label": "今月の推定（記録より・有料のみ）",
        "note": "セッションごとに最新行の有料分だけを合算。無料トークンは予算に入れない。",
        "source": "notion",
        "write_health": write_health(),
    }


def analysis_report(*, year: int | None = None, month: int | None = None, http_json=None) -> dict:
    if not enabled():
        _warn_disabled_once()
        now = _tokyo_now()
        return {
            "ok": False,
            "reason": "disabled",
            "month": f"{int(year or now.year):04d}-{int(month or now.month):02d}",
            "shows": 0,
            "per_ai": [],
            "forecast": cost_mod.forecast_from_shows([]),
            "unit_costs": cost_mod.unit_costs(yen=0, show_min=0, guest_chars=0, ai_chars=0),
            "label": "利用分析（個人用）",
            "note": f"{TOKEN_ENV} / {DB_ENV} 未設定のため記録なし",
            "source": "none",
        }
    try:
        rows = query_month_rows(year=year, month=month, http_json=http_json)
        return analysis_from_rows(rows)
    except Exception as e:
        return {
            "ok": False,
            "reason": "query_failed",
            "error": _scrub(str(e), _token())[:120],
            "shows": 0,
            "per_ai": [],
            "forecast": cost_mod.forecast_from_shows([]),
            "label": "利用分析（個人用）",
            "source": "notion",
        }


def month_total(*, year: int | None = None, month: int | None = None, http_json=None) -> dict:
    if not enabled():
        _warn_disabled_once()
        now = _tokyo_now()
        return {
            "ok": False,
            "reason": "disabled",
            "month": f"{int(year or now.year):04d}-{int(month or now.month):02d}",
            "yen_total": None,
            "sessions": 0,
            "label": "今月の推定（記録より）",
            "note": f"{TOKEN_ENV} / {DB_ENV} 未設定のため記録なし",
            "source": "none",
        }
    try:
        rows = query_month_rows(year=year, month=month, http_json=http_json)
        return month_total_from_rows(rows)
    except Exception as e:
        return {
            "ok": False,
            "reason": "query_failed",
            "error": _scrub(str(e), _token())[:120],
            "yen_total": None,
            "sessions": 0,
            "label": "今月の推定（記録より）",
            "source": "notion",
        }
