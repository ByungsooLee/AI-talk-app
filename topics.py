"""話題（フリートークの出発点）の読み込み。

優先順位:
  1. Notion 話題DB（NOTION_TEATENDER_TOKEN あり・状態=合格）
  2. 同梱スナップショット data/topics_snapshot.json（Notion エラー／未設定時）

スナップショット未知フィールドは保持し、LLM 参照用に neta / neta_candidates_text_only を渡せる。
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SNAPSHOT_PATH = Path(os.environ.get("TEATENDER_TOPICS_SNAPSHOT") or (ROOT / "data" / "topics_snapshot.json"))
TOKEN_ENV = "NOTION_TEATENDER_TOKEN"
TOPICS_DS_ENV = "TEATENDER_TOPICS_DATA_SOURCE_ID"
DEFAULT_TOPICS_DS = "4361ab59-d3b6-817e-9419-000bd7fcc605"
APPROVED = "合格"

_lock = threading.Lock()
_cache = {"t": 0.0, "topics": None, "source": None, "error": None}


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return [x for x in v if x is not None and str(x).strip() != ""]
    if isinstance(v, str):
        # 改行や「／」区切りのテキストをざっくり分割
        parts = []
        for line in v.replace("／", "\n").replace("・", "\n").splitlines():
            s = line.strip(" 　-・*•\t")
            if s:
                parts.append(s)
        return parts
    return [v]


def normalize_topic(raw: dict) -> dict:
    """未知キーは残す。必須っぽいものを揃える。"""
    t = dict(raw or {})
    tid = str(t.get("id") or t.get("page_id") or "").strip()
    title = str(t.get("title") or "").strip() or "(無題)"
    summary = str(t.get("summary") or t.get("話題の中身") or "").strip()
    viewpoints = _as_list(t.get("viewpoints"))
    if not viewpoints and summary:
        # Notion 本文だけあるとき：段落を視点候補として使う
        viewpoints = [p.strip() for p in summary.split("\n") if p.strip()][:6]
    questions = _as_list(t.get("questions"))
    tags = _as_list(t.get("tags"))
    source_urls = _as_list(t.get("source_urls"))
    neta = t.get("neta") if isinstance(t.get("neta"), list) else []
    neta_cand = t.get("neta_candidates_text_only")
    if neta_cand is None:
        neta_cand = []
    out = {
        **t,
        "id": tid or title,
        "title": title,
        "summary": summary,
        "viewpoints": viewpoints,
        "questions": questions,
        "tags": tags,
        "source_urls": source_urls,
        "neta": neta,
        "neta_candidates_text_only": neta_cand,
        "status": str(t.get("status") or APPROVED),
    }
    return out


def snapshot_path() -> Path:
    """TEATENDER_TOPICS_SNAPSHOT を都度読む（E2E フィクスチャ差し替え用）。"""
    return Path(os.environ.get("TEATENDER_TOPICS_SNAPSHOT") or (ROOT / "data" / "topics_snapshot.json"))


def load_snapshot(path: Path | None = None) -> dict:
    p = Path(path) if path else snapshot_path()
    data = json.loads(p.read_text(encoding="utf-8"))
    topics = [normalize_topic(t) for t in (data.get("topics") or [])]
    ok_status = ("", APPROVED, "使用OK", "합격", "ok", "OK")
    topics = [t for t in topics if t.get("status") in ok_status]
    if not topics:
        topics = [normalize_topic(t) for t in (data.get("topics") or [])]
    return {
        "exported_at": data.get("exported_at"),
        "source": data.get("source") or "snapshot",
        "topics": topics,
        "path": str(p),
    }


def _prop_plain(prop):
    """Notion property → 平文。"""
    if not isinstance(prop, dict):
        return ""
    t = prop.get("type")
    if t == "title":
        return "".join(x.get("plain_text", "") for x in prop.get("title") or [])
    if t == "rich_text":
        return "".join(x.get("plain_text", "") for x in prop.get("rich_text") or [])
    if t == "status":
        st = prop.get("status") or {}
        return st.get("name") or ""
    if t == "checkbox":
        return bool(prop.get("checkbox"))
    if t == "url":
        return prop.get("url") or ""
    if t == "multi_select":
        return [x.get("name") for x in (prop.get("multi_select") or []) if x.get("name")]
    return ""


def fetch_notion_topics(http=None, token=None, data_source_id=None):
    """状態=合格の話題を Notion から取る。失敗時は例外。"""
    from notion_import import Client, NotionError, VERSION_DS

    tok = token if token is not None else os.environ.get(TOKEN_ENV, "")
    if not tok:
        raise NotionError(0, "no_token", "NOTION_TEATENDER_TOKEN 未設定")
    ds = data_source_id or os.environ.get(TOPICS_DS_ENV) or DEFAULT_TOPICS_DS
    client = Client(tok, http=http)
    flt = {"filter": {"property": "状態", "status": {"equals": APPROVED}}, "page_size": 100}
    j = client.request("POST", f"/data_sources/{ds}/query", VERSION_DS, flt)
    topics = []
    for page in j.get("results") or []:
        props = page.get("properties") or {}
        title = _prop_plain(props.get("タイトル") or {})
        body = _prop_plain(props.get("話題の中身") or {})
        status = _prop_plain(props.get("状態") or {})
        if status != APPROVED:
            continue
        topics.append(normalize_topic({
            "id": (page.get("id") or "").replace("-", ""),
            "title": title,
            "summary": body,
            "viewpoints": _as_list(body),
            "questions": [],
            "tags": [],
            "source_urls": [],
            "neta": [],
            "neta_candidates_text_only": [],
            "status": status,
            "url": page.get("url") or "",
            "created_at": (page.get("created_time") or ""),
        }))
    return {"exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": "notion 話題DB", "topics": topics, "data_source": ds}


def list_topics(force_refresh=False, http=None):
    """画面用。Notion を試し、だめならスナップショット。"""
    now = time.monotonic()
    with _lock:
        if not force_refresh and _cache["topics"] is not None and now - _cache["t"] < 60:
            return {"topics": _cache["topics"], "source": _cache["source"], "error": _cache["error"]}

    err = None
    payload = None
    if os.environ.get(TOKEN_ENV):
        try:
            payload = fetch_notion_topics(http=http)
        except Exception as e:
            err = str(e)[:200]
            payload = None
    if payload is None or not payload.get("topics"):
        snap = load_snapshot()
        topics = snap["topics"]
        source = snap["source"] + (" (fallback)" if err else " (snapshot)")
    else:
        topics = payload["topics"]
        source = payload.get("source") or "notion"

    with _lock:
        _cache.update(t=now, topics=topics, source=source, error=err)
    return {"topics": topics, "source": source, "error": err}


def get_topic(topic_id: str | None, *, randomize=False, prefer_snapshot: bool = False):
    """話題を返す。特定 ID は Notion 有無に関わらず同梱スナップショットからも解決する。

    prefer_snapshot=True（E2E 公開シナリオ用）のときはスナップショットを優先する。
    """
    force_snap = prefer_snapshot or os.environ.get("TEATENDER_TOPICS_FORCE_SNAPSHOT", "").strip() in (
        "1", "true", "yes", "on",
    )
    snap = None
    if force_snap:
        snap = load_snapshot()
        topics = snap["topics"]
        source = snap["source"] + " (forced)"
        if not topics:
            raise LookupError("話題がありません")
        if randomize or topic_id in (None, "", "random", "おまかせ"):
            return random.choice(topics), source
        for t in topics:
            if t["id"] == topic_id or t["title"] == topic_id:
                return t, source
        raise LookupError("話題が見つかりません")

    info = list_topics()
    topics = info["topics"]
    if not topics:
        raise LookupError("話題がありません")
    if randomize or topic_id in (None, "", "random", "おまかせ"):
        return random.choice(topics), info["source"]
    for t in topics:
        if t["id"] == topic_id or t["title"] == topic_id:
            return t, info["source"]
    # Notion だけだと同梱 ID（ft_* 等）が欠けるのでスナップショットへフォールバック
    snap = snap or load_snapshot()
    for t in snap["topics"]:
        if t["id"] == topic_id or t["title"] == topic_id:
            return t, (snap.get("source") or "snapshot") + " (bundled)"
    raise LookupError("話題が見つかりません")


def llm_reference(topic: dict) -> dict:
    """LLM に渡す参照用（不要な内部キーは削る）。

    neta_candidates_text_only は Notion リレーションではなく文面一致の参考ネタ。
    neta と同様に渡し、マージもする（どちらか一方でも参照できる）。
    """
    neta = list(topic.get("neta") or [])
    cand = list(topic.get("neta_candidates_text_only") or [])
    merged = list(neta)
    for c in cand:
        if c not in merged:
            merged.append(c)
    return {
        "id": topic.get("id"),
        "title": topic.get("title"),
        "summary": topic.get("summary"),
        "viewpoints": topic.get("viewpoints") or [],
        "questions": topic.get("questions") or [],
        "tags": topic.get("tags") or [],
        "source_urls": topic.get("source_urls") or [],
        "neta": merged,
        "neta_candidates_text_only": cand,
    }
