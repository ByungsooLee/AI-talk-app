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

log = logging.getLogger("teatender.usage_log")

TOKEN_ENV = "NOTION_TEATENDER_TOKEN"
DB_ENV = "TEATENDER_USAGE_DB_ID"
NOTION_VERSION = "2022-06-28"
API = "https://api.notion.com/v1"
USD_JPY = 161.87
# Chirp 3 HD: $30 / 1M chars（月1M無料のあと）。セッション推定では月次無料枠を差し引く。
CHIRP_USD_PER_1M = 30.0
CHIRP_FREE_MONTHLY_CHARS = 1_000_000
# Gemini 3.8 Flash TTS: usage.py の有料 TTS 推定を流用
REQUEST_TIMEOUT_SEC = 8.0
MID_INTERVAL_SEC = 5 * 60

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
        "llm_provider", "llm_model",
        "tts_engine", "paid_tts_chars", "chirp_chars", "gemini_tts_paid_chars",
        "stt_engine", "gemini_stt_sessions",
        "last_flush_at", "ended", "memo",
    )

    def __init__(self, session_id: str):
        self.session_id = session_id
        self.scene = "ふだん"
        self.lang = "ja"
        self.started_at = _tokyo_now()
        self.free_llm_calls = 0
        self.paid_llm_calls = 0
        self.paid_llm_tokens = 0
        self.llm_provider = ""
        self.llm_model = ""
        self.tts_engine = "browser"
        self.paid_tts_chars = 0
        self.chirp_chars = 0
        self.gemini_tts_paid_chars = 0
        self.stt_engine = "device"
        self.gemini_stt_sessions = 0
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

    def estimate_jpy(self) -> float:
        """有料分の推定円。LLM は usage.py、Chirp は $30/1M（無料1M後）、Gemini TTS は usage 単価。"""
        yen = float(self.paid_llm_calls) * float(usage_mod.JPY_PER_PAID_LLM_CALL)
        billable_chirp = _billable_chirp_chars(self.chirp_chars)
        yen += (billable_chirp / 1_000_000.0) * CHIRP_USD_PER_1M * USD_JPY
        other = max(0, int(self.gemini_tts_paid_chars))
        yen += (other / 1000.0) * float(usage_mod.JPY_PER_PAID_TTS_1K_CHARS)
        return round(yen, 1)

    def to_row(self, kind: str, memo: str = "") -> dict[str, Any]:
        k = kind if kind in KINDS else KIND_MID
        note = (memo or self.memo or "")[:500]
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
            "free_llm_calls": int(self.free_llm_calls),
            "voice": str(self.tts_engine or "browser")[:120],
            "paid_tts_chars": int(self.paid_tts_chars),
            "stt": str(self.stt_engine or "device")[:120],
            "gemini_stt_sessions": int(self.gemini_stt_sessions),
            "estimated_jpy": self.estimate_jpy(),
            "memo": note,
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


def note_llm(session_id: str, *, paid: bool, provider: str, tokens: int = 0, model: str = "") -> None:
    acc = get_or_create(session_id)
    if not acc:
        return
    with _lock:
        if paid:
            acc.paid_llm_calls += 1
            acc.paid_llm_tokens += max(0, int(tokens or 0))
        else:
            acc.free_llm_calls += 1
        if provider:
            acc.llm_provider = str(provider)[:80]
        if model:
            acc.llm_model = str(model)[:120]


def note_tts(session_id: str, *, paid: bool, provider: str, chars: int) -> None:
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


def note_stt(session_id: str, *, engine: str = "gemini_live", sessions: int = 1) -> None:
    acc = get_or_create(session_id)
    if not acc:
        return
    with _lock:
        if engine:
            acc.stt_engine = str(engine)[:80]
        if engine == "gemini_live":
            acc.gemini_stt_sessions += max(0, int(sessions or 0))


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
    """Notion DB プロパティ（指定の日本語名・型）へ変換。ゲスト本文は含めない。"""
    return {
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
        "声": _rt(row.get("voice") or ""),
        "有料TTS文字数": _num(row.get("paid_tts_chars") or 0),
        "認識": _rt(row.get("stt") or ""),
        "Gemini認識セッション": _num(row.get("gemini_stt_sessions") or 0),
        "推定円": _num(row.get("estimated_jpy") or 0),
        "メモ": _rt(row.get("memo") or ""),
    }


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


def create_page_sync(row: dict, *, http_json=None) -> dict:
    """同期書き込み（テスト用）。本番は flush_async 経由。"""
    if not enabled():
        _warn_disabled_once()
        return {"ok": False, "reason": "disabled"}
    token = _token()
    db = _db_id()
    # Notion API はハイフン付き UUID も受け付けるが、両方試せるよう正規化済みを使う
    db_fmt = db
    if len(db) == 32:
        db_fmt = f"{db[:8]}-{db[8:12]}-{db[12:16]}-{db[16:20]}-{db[20:]}"
    payload = {
        "parent": {"database_id": db_fmt},
        "properties": row_to_notion_properties(row),
    }
    fn = http_json or (lambda m, p, b: _http_json(m, p, b, token))
    return fn("POST", "/pages", payload)


def flush_async(session_id: str, kind: str, memo: str = "", *, force: bool = False) -> bool:
    """バックグラウンドで1行書く。失敗しても番組には影響しない。"""
    if not enabled():
        _warn_disabled_once()
        return False
    acc = get_or_create(session_id)
    if not acc:
        return False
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
            log.info("usage_log wrote kind=%s sid=%s", kind, session_id[:8])
        except Exception as e:
            log.warning("usage_log write failed: %s", _scrub(str(e), _token())[:200])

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
            out.append({
                "session_id": _parse_prop_rich(props.get("セッションID")),
                "datetime": _parse_prop_date(props.get("日時")),
                "kind": ((props.get("種別") or {}).get("select") or {}).get("name") or "",
                "estimated_jpy": _parse_prop_number(props.get("推定円")),
                "id": page.get("id") or "",
            })
        if not j.get("has_more") or not j.get("next_cursor"):
            break
        cursor = j["next_cursor"]
    return out


def month_total_from_rows(rows: list[dict]) -> dict:
    """セッションIDごとに最新行だけを残して推定円を合算（途中経過の二重計上を避ける）。"""
    latest: dict[str, dict] = {}
    for r in rows:
        sid = (r.get("session_id") or "").strip() or (r.get("id") or "")
        if not sid:
            continue
        prev = latest.get(sid)
        if prev is None or str(r.get("datetime") or "") >= str(prev.get("datetime") or ""):
            latest[sid] = r
    total = round(sum(float(r.get("estimated_jpy") or 0) for r in latest.values()), 1)
    now = _tokyo_now()
    return {
        "ok": True,
        "month": now.strftime("%Y-%m"),
        "yen_total": total,
        "sessions": len(latest),
        "rows_raw": len(rows),
        "label": "今月の推定（記録より）",
        "note": "セッションごとに最新行（累計）だけを合算。途中経過の二重計上なし。",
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
