"""（narrator パッケージは通信コード禁止のテストがあるため、取り込みは別モジュールにしてある）

Notion 台本DB から「使用OK」の台本を取り込む（読み取り専用）。標準ライブラリのみ。

- トークンは環境変数 NOTION_TEATENDER_TOKEN からだけ読む。ファイル・ログ・エラー文には出さない。
- 使うのは GET と、データソースのクエリ（読み取りの POST）だけ。Notion には何も書かない。
- 流れ: 状態=使用OK の行を取得 → 各ページ本文のコードブロックを連結してJSON化 → 既存アダプターで検証
        → <id>.json を書く → manifest.json を更新。使用OKでなくなった台本は消さずに印を付ける。
- 429 は Retry-After に従って再試行。1ページが失敗しても残りは続ける。
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from narrator.json_script import APPROVED, MANIFEST, validate

API = "https://api.notion.com/v1"
TOKEN_ENV = "NOTION_TEATENDER_TOKEN"
# 台本DBのID は環境変数から読む（リポジトリには書かない）。.env.example を参照
DATA_SOURCE_ID = os.environ.get("TEATENDER_NOTION_DATA_SOURCE_ID", "")
DATABASE_ID = os.environ.get("TEATENDER_NOTION_DATABASE_ID", "")
NO_DB_MSG = "Notionの台本DBのID（TEATENDER_NOTION_DATA_SOURCE_ID / TEATENDER_NOTION_DATABASE_ID）が未設定です。ローカルの台本ファイルのまま動いています。"
STATUS_PROP = "状態"
VERSION_DS = "2025-09-03"          # data_sources/{id}/query
VERSION_DB = "2022-06-28"          # databases/{id}/query（旧）
DROPPED = "使用OK以外"             # 使用OKでなくなった台本につける印（ファイルは残す）
SAFE_ID = re.compile(r"^[A-Za-z0-9][\w.-]{0,80}$")
MAX_RETRIES = 4
MAX_WAIT = 30
NO_TOKEN_MSG = "Notionのトークン（NOTION_TEATENDER_TOKEN）が未設定です。ローカルの台本ファイルのまま動いています。"


class NotionError(Exception):
    def __init__(self, status, code="", message=""):
        super().__init__(f"HTTP {status} {code} {message}".strip())
        self.status, self.code, self.message = status, code, message


def default_http(method, url, headers, body):
    """(status, headers(dict, 小文字), bytes)。HTTPエラーも例外にせず返す。"""
    req = urllib.request.Request(url, method=method, headers=headers, data=body)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise NotionError(0, "network", type(e).__name__)


class Client:
    def __init__(self, token, http=None, sleep=time.sleep):
        self._token = token
        self.http = http or default_http
        self.sleep = sleep
        self.retries = 0

    def scrub(self, text):
        t = str(text)
        return t.replace(self._token, "***") if self._token else t

    def request(self, method, path, version, body=None):
        headers = {"Authorization": "Bearer " + self._token, "Notion-Version": version,
                   "Content-Type": "application/json"}
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(MAX_RETRIES + 1):
            status, hdrs, raw = self.http(method, API + path, headers, data)
            if status == 429 and attempt < MAX_RETRIES:
                try:
                    wait = float(hdrs.get("retry-after", "1"))
                except ValueError:
                    wait = 1.0
                self.retries += 1
                self.sleep(min(max(wait, 0), MAX_WAIT))
                continue
            try:
                j = json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError:
                j = {}
            if status == 200:
                return j
            raise NotionError(status, str(j.get("code") or ""), self.scrub(str(j.get("message") or ""))[:200])

    # ---- 台本DBのクエリ ----
    def query_approved(self):
        """状態=使用OK の行（ページ）のリスト。data_sources が使えなければ databases にフォールバック。"""
        flt = {"filter": {"property": STATUS_PROP, "status": {"equals": APPROVED}}, "page_size": 100}
        attempts = [(f"/data_sources/{DATA_SOURCE_ID}/query", VERSION_DS)] if DATA_SOURCE_ID else []
        if DATABASE_ID:
            attempts.append((f"/databases/{DATABASE_ID}/query", VERSION_DB))
        if not attempts:
            raise NotionError(0, "not_configured", NO_DB_MSG)
        last = None
        for path, ver in attempts:
            try:
                return self._paged(path, ver, flt)
            except NotionError as e:
                last = e
                if e.status in (400, 404) and e.code in ("invalid_request_url", "validation_error", "object_not_found"):
                    continue
                raise
        raise last

    def _paged(self, path, ver, flt):
        out, cursor = [], None
        while True:
            body = dict(flt, **({"start_cursor": cursor} if cursor else {}))
            j = self.request("POST", path, ver, body)
            out.extend(j.get("results") or [])
            if not j.get("has_more") or not j.get("next_cursor"):
                return out
            cursor = j["next_cursor"]

    # ---- ページ本文 ----
    def blocks(self, block_id, depth=0):
        cursor = None
        while True:
            q = "?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            j = self.request("GET", f"/blocks/{block_id}/children{q}", VERSION_DS)
            for b in j.get("results") or []:
                yield b
                if b.get("has_children") and b.get("type") != "code" and depth < 2:
                    yield from self.blocks(b["id"], depth + 1)
            if not j.get("has_more") or not j.get("next_cursor"):
                return
            cursor = j["next_cursor"]


def code_text(block):
    """コードブロックの rich_text を全部つなぐ（2000字ごとに分割されるため）。"""
    return "".join(rt.get("plain_text") or (rt.get("text") or {}).get("content", "")
                   for rt in (block.get("code") or {}).get("rich_text") or [])


def extract_script(client, page_id):
    """本文のコードブロックのうち、台本JSON（segments を持つ）になるものを返す。"""
    seen = 0
    for b in client.blocks(page_id):
        if b.get("type") != "code":
            continue
        seen += 1
        try:
            data = json.loads(code_text(b))
        except ValueError:
            continue
        if isinstance(data, dict) and "segments" in data:
            return data
    raise ValueError(f"台本JSONのコードブロックが見つかりません（コードブロック{seen}個）")


def page_title(page):
    for p in (page.get("properties") or {}).values():
        if p.get("type") == "title":
            return "".join(t.get("plain_text", "") for t in p.get("title") or [])
    return ""


def page_status(page):
    p = (page.get("properties") or {}).get(STATUS_PROP) or {}
    return ((p.get("status") or p.get("select") or {}) or {}).get("name") or ""


def public_url(page_id):
    return "https://app.notion.com/p/" + page_id.replace("-", "")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _read_manifest(d):
    try:
        data = json.loads((d / MANIFEST).read_text(encoding="utf-8"))
        return data if isinstance(data.get("scripts"), list) else {"scripts": []}
    except (OSError, ValueError):
        return {"scripts": []}


def sync(directory, token=None, http=None, sleep=time.sleep, now=_now):
    """Notion → directory。結果の dict を返す（例外は投げない）。"""
    d = Path(directory)
    token = token if token is not None else os.environ.get(TOKEN_ENV, "")
    res = {"ok": False, "at": now(), "token_present": bool(token), "imported": [], "unchanged": [], "dropped": [],
           "errors": [], "retries": 0, "message": ""}
    if not token:
        res["message"] = NO_TOKEN_MSG
        return res
    c = Client(token, http, sleep)
    try:
        pages = c.query_approved()
    except NotionError as e:
        res["errors"].append({"where": "query", "error": c.scrub(str(e))})
        if e.code == "not_configured":
            res["message"] = NO_DB_MSG
        elif e.status in (401, 403):
            res["message"] = "Notionのトークンが拒否されました。接続（インテグレーション）の設定を確認してください。"
        elif e.status == 404:
            res["message"] = "台本DBがこのNotion接続に共有されていません（接続の「アクセス権」に台本DBを追加してください）。ローカルの台本ファイルのまま動いています。"
        elif e.status == 0:
            res["message"] = "Notionに接続できませんでした。ローカルの台本ファイルのまま動いています。"
        else:
            res["message"] = "Notionからの取得に失敗しました。ローカルの台本ファイルのまま動いています。"
        res["retries"] = c.retries
        return res
    d.mkdir(parents=True, exist_ok=True)
    old = _read_manifest(d)
    by_file = {e.get("file"): e for e in old["scripts"] if e.get("file")}
    fresh, failed_pages = {}, set()
    for page in pages:
        pid = page.get("id", "")
        title = page_title(page)
        try:
            if page_status(page) not in ("", APPROVED):       # 念のためのローカル確認
                continue
            data = extract_script(c, pid)
            errs = validate(data)
            if errs:
                raise ValueError("台本JSONが不正です: " + " / ".join(errs))
            sid = str(data["id"])
            if not SAFE_ID.match(sid):
                raise ValueError("台本の id がファイル名に使えません")
            fname = sid + ".json"
            if fname in fresh:
                raise ValueError(f"id「{sid}」が別のページと重複しています")
            text = json.dumps(data, ensure_ascii=False, indent=2)
            p = d / fname
            same = p.is_file() and p.read_text(encoding="utf-8") == text
            if not same:
                _write(p, text)
            fresh[fname] = {"file": fname, "id": sid, "title": str(data.get("title") or title), "status": APPROVED,
                            "notion_url": public_url(pid), "page_id": pid,
                            "last_edited_time": page.get("last_edited_time", ""), "synced_at": res["at"]}
            (res["unchanged"] if same else res["imported"]).append(fresh[fname]["title"])
        except (NotionError, ValueError, OSError) as e:
            failed_pages.add(public_url(pid))
            res["errors"].append({"where": title or pid, "error": c.scrub(str(e))[:300]})
    entries = list(fresh.values())
    for fname, e in by_file.items():
        if fname in fresh:
            continue
        e = dict(e)
        if e.get("notion_url") in failed_pages:
            entries.append(e)                      # 取得に失敗しただけ。前回の状態を保つ
            continue
        if e.get("status") == APPROVED:
            res["dropped"].append(e.get("title", fname))
            e["dropped_at"] = res["at"]
        e["status"] = DROPPED
        entries.append(e)
    manifest = {"generated_at": res["at"], "source": "Notion teatender 台本DB（読み取り専用の接続）",
                "note": "status は Notion の「状態」。アプリは status=使用OK の台本だけを一覧に出す。"
                        f"使用OKでなくなった台本は status={DROPPED} にしてファイルは残す。",
                "scripts": entries}
    try:
        _write(d / MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
    except OSError as e:
        res["errors"].append({"where": MANIFEST, "error": str(e)[:200]})
    res["retries"] = c.retries
    res["ok"] = True
    n = len(res["imported"]) + len(res["unchanged"])
    res["message"] = (f"Notionから{n}本の「使用OK」台本を読み込みました（更新{len(res['imported'])}・変更なし{len(res['unchanged'])}"
                      f"・外れた{len(res['dropped'])}）" + (f"。失敗{len(res['errors'])}件" if res["errors"] else ""))
    return res


class Syncer:
    """アプリから使う入れ物：多重実行を避け、直近の結果を覚える。起動時・ボタン・定期の3つから呼ぶ。"""

    def __init__(self, directory, **kw):
        self.directory, self.kw = directory, kw
        self.lock = threading.Lock()
        self.last = None
        self.running = False
        self._stop = threading.Event()

    def run(self):
        if not self.lock.acquire(blocking=False):
            return dict(self.last or {}, running=True, message="同期中です")
        try:
            self.running = True
            self.last = sync(self.directory, **self.kw)
            return self.last
        finally:
            self.running = False
            self.lock.release()

    def start_background(self, poll_min=0):
        """起動時に1回（スレッド）。poll_min>0 なら以降 N 分ごと。"""
        def loop():
            self.run()
            while poll_min > 0 and not self._stop.wait(poll_min * 60):
                self.run()
        t = threading.Thread(target=loop, name="notion-sync", daemon=True)
        t.start()
        return t

    def stop(self):
        self._stop.set()

    def status(self):
        s = dict(self.last or {})
        s.update(running=self.running, token_present=bool(os.environ.get(TOKEN_ENV)) if "token_present" not in s else s["token_present"],
                 synced=self.last is not None)
        if self.last is None and not s["token_present"]:
            s["message"] = NO_TOKEN_MSG
        return s
