"""app.py のJSONエンドポイントのテスト（モックのみ・ローカルの一時サーバー）。"""
import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import radio  # noqa: E402


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = app.AppState()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(cls.state))
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                raw = resp.read().decode()
                return resp.status, (json.loads(raw) if path.startswith("/api") else raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_page_and_status(self):
        code, html = self.req("/")
        self.assertEqual(code, 200)
        self.assertIn("teatender", html)
        self.assertNotIn("https://", html)  # 外部CDNなし
        code, st = self.req("/api/status")
        self.assertEqual(st["mode"], "mock")
        self.assertIsNone(st["live_remaining"])

    def test_share_flow(self):
        with mock.patch("radio.LiveClient._call_once", side_effect=AssertionError("no xAI calls")):
            code, r = self.req("/api/start", {"film": "ローマの休日", "weather": "晴れ", "opening_chars": 300})
            self.assertEqual(code, 200)
            self.assertEqual((r["mode"], r["kind"], r["pattern"]), ("mock", "opening", "share"))
            self.assertIn("「晴れ」", r["text"])
            self.assertTrue(r["cost"]["estimated"])
            sid = r["session_id"]
            code, r = self.req("/api/reply", {"session_id": sid, "text": "昔、テレビで一回だけ観たかも"})
            self.assertEqual(r["kind"], "reply")
            self.assertIn("一回だけ観たかも」", r["text"])
            code, r = self.req("/api/reply", {"session_id": sid, "text": ""})
            self.assertEqual(r["kind"], "listen")
            code, r = self.req("/api/end", {"session_id": sid})
            self.assertEqual((r["kind"], r["ended"], r["total"]["turns"]), ("quit", True, 4))
            code, r = self.req("/api/reply", {"session_id": sid, "text": "まだ？"})
            self.assertEqual(code, 400)

    def test_explore_speaker_and_errors(self):
        code, r = self.req("/api/start", {"topic": "ローマの休日", "pattern": "explore", "opening_chars": 300})
        sid = r["session_id"]
        self.req("/api/reply", {"session_id": sid, "text": "ジェラート", "speaker": "Aさん"})
        code, r = self.req("/api/reply", {"session_id": sid, "text": "スクーター", "speaker": "Bさん"})
        self.assertIn("Aさんが「ジェラート」、Bさんが「スクーター」", r["text"])
        self.assertEqual(r["sent"], "Bさん: スクーター")
        # engine 省略・topic なしはフリートーク開始（200）
        code, ft = self.req("/api/start", {})
        self.assertEqual(code, 200)
        self.assertEqual(ft.get("engine"), "freetalk")
        self.assertEqual(self.req("/api/reply", {"session_id": "nope", "text": "x"})[0], 404)
        self.assertEqual(self.req("/api/start", {"topic": "x", "pattern": "bad"})[0], 400)

    def test_pipeline_engine(self):
        import tempfile
        from pipeline import orchestrator
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(orchestrator, "DEFAULT_MEMORY_PATH", __import__("pathlib").Path(tmp.name) / "m.json"):
            code, r = self.req("/api/start", {"film": "ローマの休日", "engine": "pipeline", "opening_chars": 300})
            self.assertEqual((code, r["engine"], r["mode"]), (200, "pipeline", "mock"))
            self.assertIn("行き先", r["text"])
            self.assertGreaterEqual(len(r["debug"]["candidates"]), 3)
            sid = r["session_id"]
            code, r = self.req("/api/reply", {"session_id": sid, "text": "ジェラート"})
            self.assertEqual(r["kind"], "reply")
            self.assertIn("「ジェラート」", r["text"])
            code, r = self.req("/api/end", {"session_id": sid})
            self.assertTrue(r["ended"])

    def test_live_badge_uses_shared_cap(self):
        live = radio.LiveClient(2, api_key="test-key")
        st = app.AppState(live).status()
        self.assertEqual(st["mode"], "live")
        self.assertEqual(st["model"], radio.MODEL)
        self.assertEqual(st["live_remaining"], 2)
        self.assertEqual(st["live_max_calls"], 2)
        self.assertEqual(st["patterns"], list(radio.PATTERNS))
        self.assertFalse(st["autoplay_music"])
        self.assertIsInstance(st["cost_estimate_jpy_per_10min"], int)


if __name__ == "__main__":
    unittest.main(verbosity=2)
