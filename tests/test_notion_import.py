"""Notion 取り込み（narrator/notion_import.py）のテスト。HTTPはすべてモック。ネットワークもトークンも使わない。"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import notion_import as ni  # noqa: E402

# 本物の台本DBのIDはリポジトリに置かない。テストでは仮のIDを使う
ni.DATA_SOURCE_ID = "test-data-source"
ni.DATABASE_ID = "test-database"
from narrator.json_script import list_json_scripts  # noqa: E402

FAKE_TOKEN = "ntn_FAKE_TOKEN_FOR_TESTS_ONLY"


def script(sid, title, filler=0):
    return {"id": sid, "title": title, "match": {}, "narrator": {}, "length_sec": 60,
            "segments": [{"seg_id": "s1", "label": "オープニング", "lines": ["どうも。" + "あ" * filler, "二行目です。"],
                          "ask": None, "return_line": "戻ります。", "cues": [], "humor_basis": []}],
            "closing": {"callback_seg": "s1", "lines": ["おわり。"]}, "avoid": []}


def rt(text):
    return {"type": "text", "text": {"content": text}, "plain_text": text}


def code_block(text, chunk=2000, bid="b"):
    parts = [text[i:i + chunk] for i in range(0, len(text), chunk)] or [""]
    return {"id": bid, "type": "code", "has_children": False, "code": {"language": "json", "rich_text": [rt(p) for p in parts]}}


def page(pid, title, status="使用OK", edited="2026-12-14T04:00:00.000Z"):
    return {"id": pid, "last_edited_time": edited, "properties": {
        "タイトル": {"type": "title", "title": [{"plain_text": title}]},
        "状態": {"type": "status", "status": {"name": status}}}}


class FakeNotion:
    """Notion API の最小モック。calls に (method, path, version, body) を記録する。"""

    def __init__(self, pages, blocks, query_pages=None, fail_blocks=(), rate_limit_first=0, ds_status=200):
        self.pages, self.blocks, self.fail_blocks = pages, blocks, set(fail_blocks)
        self.rate_limit_first, self.ds_status = rate_limit_first, ds_status
        self.calls, self.headers_seen = [], []
        self.query_pages = pages if query_pages is None else query_pages

    def __call__(self, method, url, headers, body):
        path = url[len(ni.API):]
        self.headers_seen.append(headers)
        self.calls.append((method, path, headers["Notion-Version"], json.loads(body) if body else None))
        if self.rate_limit_first > 0:
            self.rate_limit_first -= 1
            return 429, {"retry-after": "2"}, b'{"code":"rate_limited","message":"slow down"}'
        if method == "POST" and path.startswith("/data_sources/"):
            if self.ds_status != 200:
                return self.ds_status, {}, json.dumps({"code": "invalid_request_url", "message": "x"}).encode()
            return self._ok({"results": self.query_pages, "has_more": False, "next_cursor": None})
        if method == "POST" and path.startswith("/databases/"):
            return self._ok({"results": self.query_pages, "has_more": False, "next_cursor": None})
        if method == "GET" and path.startswith("/blocks/"):
            bid = path.split("/")[2]
            if bid in self.fail_blocks:
                return 500, {}, b'{"code":"internal_server_error","message":"boom"}'
            items = self.blocks.get(bid, [])
            q = path.split("?", 1)[1] if "?" in path else ""
            start = int(q.split("start_cursor=")[1]) if "start_cursor=" in q else 0
            chunk = items[start:start + 2]               # 2件ずつ返してページネーションを確かめる
            more = start + 2 < len(items)
            return self._ok({"results": chunk, "has_more": more, "next_cursor": str(start + 2) if more else None})
        return 404, {}, b'{"code":"object_not_found","message":"nf"}'

    @staticmethod
    def _ok(j):
        return 200, {}, json.dumps(j, ensure_ascii=False).encode("utf-8")


def read_manifest(d):
    return json.loads(Path(d, "manifest.json").read_text(encoding="utf-8"))


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.sleeps = []

    def run_sync(self, fake, **kw):
        return ni.sync(self.d, token=FAKE_TOKEN, http=fake, sleep=self.sleeps.append, now=lambda: "2026-12-14T05:00:00+00:00", **kw)

    def test_imports_chunked_code_blocks_and_writes_manifest(self):
        big = script("big-01", "長い台本", filler=5000)         # 2000字を超えて分割される
        text = json.dumps(big, ensure_ascii=False, indent=2)
        blocks = [code_block(text, bid="c1")]
        self.assertGreater(len(blocks[0]["code"]["rich_text"]), 2)
        fake = FakeNotion([page("aaaa-1", "長い台本")], {"aaaa-1": [{"id": "h", "type": "paragraph", "has_children": False}, blocks[0]]})
        res = self.run_sync(fake)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["imported"], ["長い台本"])
        self.assertEqual(json.loads(Path(self.d, "big-01.json").read_text(encoding="utf-8")), big)
        m = read_manifest(self.d)["scripts"][0]
        self.assertEqual((m["file"], m["id"], m["title"], m["status"]), ("big-01.json", "big-01", "長い台本", "使用OK"))
        self.assertEqual(m["notion_url"], "https://app.notion.com/p/aaaa1")
        self.assertEqual(m["last_edited_time"], "2026-12-14T04:00:00.000Z")
        self.assertEqual(list_json_scripts(self.d), [("big-01.json", "長い台本", "使用OK")])

    def test_second_sync_is_unchanged_and_pagination_follows_cursor(self):
        blocks = [{"id": f"p{i}", "type": "paragraph", "has_children": False} for i in range(5)] + [code_block(json.dumps(script("s-01", "A")))]
        fake = FakeNotion([page("p1", "A")], {"p1": blocks})
        self.run_sync(fake)
        res = self.run_sync(fake)
        self.assertEqual((res["imported"], res["unchanged"]), ([], ["A"]))
        gets = [c for c in fake.calls if c[0] == "GET"]
        self.assertTrue(any("start_cursor=4" in c[1] for c in gets))

    def test_only_get_and_query_post_and_filter(self):
        fake = FakeNotion([page("p1", "A")], {"p1": [code_block(json.dumps(script("s-01", "A")))]})
        self.run_sync(fake)
        for method, path, ver, body in fake.calls:
            self.assertTrue(method == "GET" or (method == "POST" and path.endswith("/query")), (method, path))
        q = next(c for c in fake.calls if c[0] == "POST")
        self.assertEqual(q[1], f"/data_sources/{ni.DATA_SOURCE_ID}/query")
        self.assertEqual(q[2], "2025-09-03")
        self.assertEqual(q[3]["filter"], {"property": "状態", "status": {"equals": "使用OK"}})

    def test_falls_back_to_database_query(self):
        fake = FakeNotion([page("p1", "A")], {"p1": [code_block(json.dumps(script("s-01", "A")))]}, ds_status=400)
        res = self.run_sync(fake)
        self.assertTrue(res["ok"])
        posts = [c for c in fake.calls if c[0] == "POST"]
        self.assertEqual([c[2] for c in posts], ["2025-09-03", "2022-06-28"])
        self.assertTrue(posts[1][1].startswith("/databases/"))

    def test_non_approved_page_is_skipped(self):
        fake = FakeNotion([page("p1", "A"), page("p2", "B", status="確認待ち")],
                          {"p1": [code_block(json.dumps(script("a-01", "A")))], "p2": [code_block(json.dumps(script("b-01", "B")))]})
        res = self.run_sync(fake)
        self.assertEqual(res["imported"], ["A"])
        self.assertFalse(Path(self.d, "b-01.json").exists())

    def test_script_no_longer_approved_is_marked_not_deleted(self):
        both = FakeNotion([page("p1", "A"), page("p2", "B")],
                          {"p1": [code_block(json.dumps(script("a-01", "A")))], "p2": [code_block(json.dumps(script("b-01", "B")))]})
        self.run_sync(both)
        only_a = FakeNotion([page("p1", "A")], {"p1": [code_block(json.dumps(script("a-01", "A")))]})
        res = self.run_sync(only_a)
        self.assertEqual(res["dropped"], ["B"])
        self.assertTrue(Path(self.d, "b-01.json").is_file())           # ファイルは残す
        entries = {e["id"]: e for e in read_manifest(self.d)["scripts"]}
        self.assertEqual(entries["b-01"]["status"], ni.DROPPED)
        self.assertIn("dropped_at", entries["b-01"])
        self.assertEqual([n for n, _, _ in list_json_scripts(self.d)], ["a-01.json"])
        # もう一度同期しても「外れた」は増えない
        self.assertEqual(self.run_sync(only_a)["dropped"], [])

    def test_429_uses_retry_after(self):
        fake = FakeNotion([page("p1", "A")], {"p1": [code_block(json.dumps(script("a-01", "A")))]}, rate_limit_first=2)
        res = self.run_sync(fake)
        self.assertTrue(res["ok"])
        self.assertEqual(self.sleeps, [2.0, 2.0])
        self.assertEqual(res["retries"], 2)

    def test_429_forever_gives_up_without_crash(self):
        fake = FakeNotion([page("p1", "A")], {}, rate_limit_first=99)
        res = self.run_sync(fake)
        self.assertFalse(res["ok"])
        self.assertEqual(len(self.sleeps), ni.MAX_RETRIES)

    def test_one_failing_page_does_not_stop_others_and_keeps_previous(self):
        good = {"p1": [code_block(json.dumps(script("a-01", "A")))], "p2": [code_block(json.dumps(script("b-01", "B")))]}
        self.run_sync(FakeNotion([page("p1", "A"), page("p2", "B")], good))
        fake = FakeNotion([page("p1", "A"), page("p2", "B")], good, fail_blocks={"p2"})
        res = self.run_sync(fake)
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["errors"]), 1)
        self.assertEqual(res["errors"][0]["where"], "B")
        self.assertEqual(res["dropped"], [])                              # 失敗しただけなので外さない
        entries = {e["id"]: e["status"] for e in read_manifest(self.d)["scripts"]}
        self.assertEqual(entries, {"a-01": "使用OK", "b-01": "使用OK"})

    def test_invalid_json_and_missing_code_block_are_reported(self):
        bad = script("bad-01", "壊れ"); bad["segments"] = []
        fake = FakeNotion([page("p1", "壊れ"), page("p2", "コード無し"), page("p3", "良い")],
                          {"p1": [code_block(json.dumps(bad))], "p2": [{"id": "x", "type": "paragraph", "has_children": False}],
                           "p3": [code_block(json.dumps(script("ok-01", "良い")))]})
        res = self.run_sync(fake)
        self.assertEqual(res["imported"], ["良い"])
        self.assertEqual(sorted(e["where"] for e in res["errors"]), ["コード無し", "壊れ"])

    def test_unsafe_id_rejected(self):
        evil = script("../evil", "x")
        res = self.run_sync(FakeNotion([page("p1", "x")], {"p1": [code_block(json.dumps(evil))]}))
        self.assertEqual(res["imported"], [])
        self.assertEqual(len(res["errors"]), 1)
        self.assertFalse(Path(self.d.parent, "evil.json").exists())

    def test_nested_toggle_code_block_is_found(self):
        toggle = {"id": "t1", "type": "toggle", "has_children": True}
        fake = FakeNotion([page("p1", "A")], {"p1": [toggle], "t1": [code_block(json.dumps(script("a-01", "A")))]})
        self.assertEqual(self.run_sync(fake)["imported"], ["A"])

    def test_missing_db_ids_reports_message(self):
        fake = FakeNotion([], {})
        with mock.patch.object(ni, "DATA_SOURCE_ID", ""), mock.patch.object(ni, "DATABASE_ID", ""):
            res = ni.sync(self.d, token=FAKE_TOKEN, http=fake, sleep=self.sleeps.append, now=lambda: "2026-12-14T05:00:00+00:00")
        self.assertFalse(res["ok"])
        self.assertEqual(res["message"], ni.NO_DB_MSG)
        self.assertEqual(fake.calls, [])

    def test_missing_token_keeps_local_files(self):
        Path(self.d, "local-01.json").write_text(json.dumps(script("local-01", "ローカル")), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != ni.TOKEN_ENV}
        with mock.patch.dict(os.environ, env, clear=True):
            res = ni.sync(self.d)
        self.assertFalse(res["ok"])
        self.assertFalse(res["token_present"])
        self.assertIn("未設定", res["message"])
        self.assertEqual([p.name for p in self.d.iterdir()], ["local-01.json"])    # 何も書かない

    def test_not_shared_gives_clear_message_and_changes_nothing(self):
        def nf(method, url, headers, body):
            return 404, {}, json.dumps({"code": "object_not_found", "message": "Could not find database"}).encode()
        res = self.run_sync(nf)
        self.assertFalse(res["ok"])
        self.assertIn("共有", res["message"])
        self.assertFalse(Path(self.d, "manifest.json").exists())

    def test_token_never_in_results_or_files(self):
        def leaky(method, url, headers, body):
            return 500, {}, json.dumps({"code": "x", "message": "bad " + FAKE_TOKEN}).encode()
        res = self.run_sync(leaky)
        self.assertNotIn(FAKE_TOKEN, json.dumps(res, ensure_ascii=False))
        fake = FakeNotion([page("p1", "A")], {"p1": [code_block(json.dumps(script("a-01", "A")))]})
        res = self.run_sync(fake)
        self.assertNotIn(FAKE_TOKEN, json.dumps(res, ensure_ascii=False))
        for p in self.d.iterdir():
            self.assertNotIn(FAKE_TOKEN, p.read_text(encoding="utf-8"))
        self.assertEqual(fake.headers_seen[0]["Authorization"], "Bearer " + FAKE_TOKEN)   # 送るのはヘッダーだけ


class SyncerAndAppTests(unittest.TestCase):
    def test_syncer_blocks_concurrent_runs(self):
        with tempfile.TemporaryDirectory() as d:
            gate, started = threading.Event(), threading.Event()

            def slow(*a, **k):
                started.set()
                gate.wait(5)
                return {"ok": True, "message": "done", "token_present": True}
            s = ni.Syncer(d)
            with mock.patch.object(ni, "sync", slow):
                t = threading.Thread(target=s.run)
                t.start()
                started.wait(5)
                self.assertTrue(s.run()["running"])
                gate.set()
                t.join(5)
            self.assertTrue(s.status()["synced"])

    def test_poll_default_is_off_and_background_runs_once(self):
        with tempfile.TemporaryDirectory() as d:
            calls = []
            s = ni.Syncer(d)
            with mock.patch.object(ni, "sync", lambda *a, **k: calls.append(1) or {"ok": True, "token_present": True}):
                s.start_background(0).join(5)
            self.assertEqual(calls, [1])

    def test_endpoints(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fake = FakeNotion([page("p1", "同期した台本")], {"p1": [code_block(json.dumps(script("sync-01", "同期した台本")))]})
            with mock.patch.object(app, "JSON_SCRIPTS_DIR", d), mock.patch.object(app, "LOG_DIR", d / "logs"), \
                    mock.patch.dict(os.environ, {ni.TOKEN_ENV: FAKE_TOKEN}), \
                    mock.patch.object(ni, "default_http", fake):
                state = app.AppState()
                srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(state))
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                try:
                    base = f"http://127.0.0.1:{srv.server_address[1]}"
                    st = json.load(urllib.request.urlopen(base + "/api/notion/status"))["notion"]
                    self.assertFalse(st["synced"])
                    self.assertEqual(json.load(urllib.request.urlopen(base + "/api/scripts"))["approved_count"], 0)
                    req = urllib.request.Request(base + "/api/notion/sync", data=b"{}", headers={"Content-Type": "application/json"})
                    r = json.load(urllib.request.urlopen(req))
                    self.assertTrue(r["notion"]["ok"], r)
                    self.assertEqual(r["notion"]["imported"], ["同期した台本"])
                    items = json.load(urllib.request.urlopen(base + "/api/scripts"))
                    self.assertEqual(items["approved_count"], 1)
                    self.assertEqual(items["items"][0]["title"], "同期した台本")
                finally:
                    srv.shutdown()

    def test_endpoint_without_token_reports_message(self):
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if k != ni.TOKEN_ENV}
            with mock.patch.object(app, "JSON_SCRIPTS_DIR", Path(d)), mock.patch.dict(os.environ, env, clear=True):
                state = app.AppState()
                srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(state))
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                try:
                    base = f"http://127.0.0.1:{srv.server_address[1]}"
                    req = urllib.request.Request(base + "/api/notion/sync", data=b"{}", headers={"Content-Type": "application/json"})
                    r = json.load(urllib.request.urlopen(req))["notion"]
                    self.assertFalse(r["ok"])
                    self.assertIn("未設定", r["message"])
                    self.assertEqual(json.load(urllib.request.urlopen(base + "/api/scripts"))["approved_count"], 0)
                finally:
                    srv.shutdown()

    def test_ui_has_sync_button(self):
        root = Path(__file__).resolve().parent.parent
        self.assertIn("Notionから再読み込み", (root / "static" / "index.html").read_text(encoding="utf-8"))
        self.assertIn("/api/notion/sync", (root / "static" / "app.js").read_text(encoding="utf-8"))

    def test_no_token_in_source_tree(self):
        root = Path(__file__).resolve().parent.parent
        tok = os.environ.get(ni.TOKEN_ENV)
        if not tok:
            self.skipTest("トークンなし")
        for p in root.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".js", ".html", ".md", ".json", ".txt", ".log", ".csv") and "__pycache__" not in p.parts:
                self.assertNotIn(tok, p.read_text(encoding="utf-8", errors="ignore"), str(p))


if __name__ == "__main__":
    unittest.main()
