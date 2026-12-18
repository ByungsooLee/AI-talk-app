"""Notion 利用量ログ（モック HTTP・トークン非露出）。"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import usage  # noqa: E402
import usage_log  # noqa: E402


class UsageLogUnitTests(unittest.TestCase):
    def setUp(self):
        usage_log.reset_for_tests()
        usage.reset_for_tests()

    def test_disabled_without_env(self):
        with mock.patch.dict("os.environ", {usage_log.TOKEN_ENV: "", usage_log.DB_ENV: ""}, clear=False):
            usage_log.reset_for_tests()
            self.assertFalse(usage_log.enabled())
            self.assertFalse(usage_log.flush_async("abc", usage_log.KIND_END))
            m = usage_log.month_total()
            self.assertFalse(m["ok"])
            self.assertEqual(m["source"], "none")

    def test_session_acc_estimate_and_row_props(self):
        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "secret-token-xyz", usage_log.DB_ENV: "a" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            usage_log.bind_session("sid1", scene="daily", lang="ja", llm="gemini_paid", tts="chirp3_hd")
            usage_log.note_llm(
                "sid1", paid=False, provider="gemini", tin=12, candidates=8, thoughts=3,
                model="gemini-x", usage_kind="measured",
            )
            usage_log.note_llm(
                "sid1", paid=True, provider="gemini_paid", tin=100, candidates=40, thoughts=5,
                model="gemini-x", fallback=True, usage_kind="measured",
            )
            usage_log.note_tts("sid1", paid=True, provider="chirp3_hd", chars=2000)
            usage_log.note_stt("sid1", engine="gemini_live", sessions=2, duration_sec=45.5)
            usage_log.note_quality(
                "sid1", turns=4, guest_chars=120, ai_chars=400, show_min=9.5,
                barge_ins=2, redos=1,
            )
            row = usage_log.snapshot_session("sid1")
            self.assertEqual(row["kind"], usage_log.KIND_MID)
            self.assertEqual(row["scene"], "ふだん")
            self.assertEqual(row["paid_llm_calls"], 1)
            self.assertEqual(row["free_llm_calls"], 1)
            # 予算用 llm_in/out は有料分のみ（無料は合算しない）
            self.assertEqual(row["paid_llm_in_tokens"], 100)
            self.assertEqual(row["paid_llm_out_tokens"], 45)  # 40 candidates + 5 thoughts
            self.assertEqual(row["llm_in_tokens"], 100)
            self.assertEqual(row["llm_out_tokens"], 45)
            self.assertEqual(row["free_llm_in_tokens"], 12)
            self.assertEqual(row["thoughts_tokens"], 8)
            # 無料トークンは円に入れない
            yen = usage_log.get_or_create("sid1").estimate_jpy()
            paid_only, _ = __import__("usage_cost", fromlist=["llm_token_yen"]).llm_token_yen(
                100, 45, provider="gemini_paid",
            )
            self.assertAlmostEqual(yen, round(paid_only, 1), places=1)
            self.assertEqual(row["paid_tts_chars"], 2000)
            self.assertEqual(row["chirp_chars"], 2000)
            self.assertEqual(row["gemini_stt_sessions"], 2)
            self.assertEqual(row["stt_sec"], 45.5)
            self.assertEqual(row["turns"], 4)
            self.assertEqual(row["guest_chars"], 120)
            self.assertEqual(row["ai_chars"], 400)
            self.assertEqual(row["barge_ins"], 2)
            self.assertEqual(row["redos"], 1)
            self.assertAlmostEqual(row["guest_share"], 120 / 520, places=3)
            self.assertIn("gemini_paid", row["conversation_ai"])
            self.assertTrue(row["calls"])
            props = usage_log.row_to_notion_properties(row)
            self.assertIn("タイトル", props)
            self.assertIn("推定円", props)
            self.assertIn("実測円", props)
            self.assertIn("LLM入力トークン", props)
            self.assertIn("Chirp文字数", props)
            self.assertIn("ターン数", props)
            self.assertIn("明細", props)
            self.assertEqual(props["種別"]["select"]["name"], usage_log.KIND_MID)
            # トークンがプロパティに漏れない
            blob = json.dumps(props)
            self.assertNotIn("secret-token-xyz", blob)

    def test_chirp_free_tier_then_bill(self):
        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "t", usage_log.DB_ENV: "b" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            # 無料枠内
            usage_log.note_tts("s1", paid=True, provider="chirp3_hd", chars=1000)
            yen1 = usage_log.get_or_create("s1").estimate_jpy()
            self.assertEqual(yen1, 0.0)
            # 無料枠を超える（1M+）
            usage_log.reset_for_tests()
            usage_log.note_tts("s2", paid=True, provider="chirp3_hd", chars=usage_log.CHIRP_FREE_MONTHLY_CHARS + 1000)
            yen2 = usage_log.get_or_create("s2").estimate_jpy()
            expected = round((1000 / 1_000_000.0) * usage_log.CHIRP_USD_PER_1M * usage_log.USD_JPY, 1)
            self.assertEqual(yen2, expected)

    def test_month_total_latest_per_session(self):
        rows = [
            {"session_id": "a", "datetime": "2026-12-01T10:00:00+09:00", "estimated_jpy": 10, "kind": "途中経過"},
            {"session_id": "a", "datetime": "2026-12-01T10:30:00+09:00", "estimated_jpy": 25, "kind": "番組終了"},
            {"session_id": "b", "datetime": "2026-12-02T11:00:00+09:00", "estimated_jpy": 5, "kind": "番組終了"},
        ]
        tot = usage_log.month_total_from_rows(rows)
        self.assertEqual(tot["yen_total"], 30.0)  # 25+5, not 10+25+5
        self.assertEqual(tot["sessions"], 2)

    def test_analysis_from_rows(self):
        rows = []
        for i in range(6):
            rows.append({
                "session_id": f"s{i}",
                "datetime": f"2026-12-{i+1:02d}T10:00:00+09:00",
                "kind": "番組終了",
                "conversation_ai": "gemini_paid / x",
                "estimated_jpy": 10 + i,
                "measured_jpy": 10 + i,
                "yen": 10 + i,
                "paid_llm_calls": 1,
                "llm_in_tokens": 50,
                "llm_out_tokens": 20,
                "thoughts_tokens": 0,
                "chirp_chars": 100,
                "gemini_tts_chars": 200,
                "stt_sec": 10,
                "show_min": 8 + i * 0.5,
                "guest_chars": 80 + i,
                "ai_chars": 200 + i * 5,
                "avg_ai_reply": 40,
                "barge_ins": i,
                "redos": 0,
                "guest_share": 0.3,
            })
        rep = usage_log.analysis_from_rows(rows)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["shows"], 6)
        self.assertTrue(rep["per_ai"])
        self.assertFalse(rep["forecast"]["weak"])
        self.assertIn("yen_vs_barge_ins", rep["forecast"]["correlations"])

    def test_create_page_uses_version_and_scrubs(self):
        captured = {}

        def fake_http(method, path, body):
            captured["method"] = method
            captured["path"] = path
            captured["body"] = body
            return {"id": "page1"}

        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "tok-secret", usage_log.DB_ENV: "c" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            row = {
                "title": "t", "datetime": "2026-12-17T13:00:00+09:00",
                "session_id": "sid", "kind": "番組終了", "scene": "ふだん", "lang": "ja",
                "conversation_ai": "gemini", "paid_llm_calls": 1, "paid_llm_tokens": 2,
                "free_llm_calls": 0, "voice": "chirp3_hd", "paid_tts_chars": 10,
                "stt": "device", "gemini_stt_sessions": 0, "estimated_jpy": 1.5, "memo": "",
            }
            out = usage_log.create_page_sync(row, http_json=fake_http)
            self.assertEqual(out.get("id"), "page1")
            self.assertEqual(captured["method"], "POST")
            self.assertEqual(captured["path"], "/pages")
            props = captured["body"]["properties"]
            self.assertEqual(props["タイトル"]["title"][0]["text"]["content"], "t")
            self.assertNotIn("tok-secret", json.dumps(captured))


class UsageLogHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = app.AppState(llm="mock")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(cls.state, passcode=""))
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        usage_log.reset_for_tests()
        usage.reset_for_tests()

    def _post(self, path, body):
        import urllib.request
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, json.loads(res.read().decode())

    def _get(self, path):
        import urllib.request
        with urllib.request.urlopen(self.base + path, timeout=5) as res:
            return res.status, json.loads(res.read().decode())

    def test_usage_month_disabled(self):
        with mock.patch.dict("os.environ", {usage_log.TOKEN_ENV: "", usage_log.DB_ENV: ""}, clear=False):
            code, body = self._get("/api/usage/month")
        self.assertEqual(code, 200)
        self.assertIn("label", body)
        self.assertEqual(body["label"], "今月の推定（記録より）")

    def test_usage_analysis_disabled(self):
        with mock.patch.dict("os.environ", {usage_log.TOKEN_ENV: "", usage_log.DB_ENV: ""}, clear=False):
            code, body = self._get("/api/usage/analysis")
        self.assertEqual(code, 200)
        self.assertEqual(body["label"], "利用分析（個人用）")
        self.assertFalse(body["ok"])

    def test_usage_page_served(self):
        import urllib.request
        with urllib.request.urlopen(self.base + "/usage", timeout=5) as res:
            html = res.read().decode()
            self.assertEqual(res.status, 200)
        self.assertIn("利用分析", html)
        self.assertIn("/static/usage.js", html)

    def test_usage_log_flush_endpoint(self):
        wrote = []

        def fake_create(row, http_json=None):
            wrote.append(row)
            return {"id": "x"}

        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "notion-secret-token-abc", usage_log.DB_ENV: "d" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            with mock.patch.object(usage_log, "create_page_sync", fake_create):
                code, body = self._post("/api/usage/log", {
                    "session_id": "sessflush1",
                    "kind": "途中経過",
                    "scene_preset": "practice",
                    "lang": "ja",
                })
                # バックグラウンドスレッド待ち
                time.sleep(0.15)
        self.assertEqual(code, 200)
        self.assertTrue(body.get("ok"))
        self.assertEqual(body.get("kind"), "途中経過")
        self.assertTrue(wrote)
        self.assertEqual(wrote[0]["scene"], "練習")
        self.assertNotIn("notion-secret-token-abc", json.dumps(wrote))

    def test_frontend_contract(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn("flushUsageLog", js)
        self.assertIn("qualityPayload", js)
        self.assertIn("/api/usage/beacon", js)
        self.assertIn("/api/usage/month", js)
        self.assertIn("今月の推定（記録より）", js)
        self.assertIn("pagehide", js)
        self.assertIn("途中経過", js)
        self.assertIn("quotaSettings", html)
        self.assertIn('href="/usage"', html)
        usage_js = (ROOT / "static" / "usage.js").read_text(encoding="utf-8")
        self.assertIn("/api/usage/analysis", usage_js)


if __name__ == "__main__":
    unittest.main()
