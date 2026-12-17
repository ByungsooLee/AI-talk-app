"""Client → app.py → session: utterance_id / supersedes が届くこと（E2E）。

クライアントが送らなくなったり、サーバが無視したら fail。
"""
from __future__ import annotations

import json
import re
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

import app  # noqa: E402


def _post(base: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


class UtteranceIdClientServerE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = app.AppState(llm="mock")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(cls.state, passcode=""))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def test_play_js_sends_utterance_id_and_supersedes_fields(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        # クライアント送信契約
        self.assertIn("utterance_id:", js)
        self.assertIn("client_utterance_id:", js)
        self.assertIn("supersedes:", js)
        self.assertIn("cancel_utterance_id:", js)
        # fetch ボディに載ること
        self.assertRegex(
            js,
            r"utterance_id:\s*utteranceId|utterance_id:\s*utteranceId,",
        )

    def test_app_py_accepts_and_forwards_ids(self):
        py = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn('body.get("utterance_id")', py)
        self.assertIn('body.get("supersedes")', py)
        self.assertIn("cancel_utterance_id", py)
        self.assertIn("utterance_id=utterance_id", py)
        self.assertIn("supersedes=supersedes", py)

    def test_http_chunk_utterance_id_reaches_session_turns(self):
        start = _post(self.base, "/api/start", {
            "engine": "freetalk", "lang": "ja", "llm": "mock",
            "lottery": False, "cost_mode": "free",
            "topic_id": "random",
        })
        sid = start["session_id"]
        _post(self.base, "/api/freetalk/chunk", {
            "session_id": sid, "text": "みどりです",
            "utterance_id": "u_name", "client_utterance_id": "u_name",
        })
        r1 = _post(self.base, "/api/freetalk/chunk", {
            "session_id": sid, "text": "最初の答え",
            "utterance_id": "u_old", "client_utterance_id": "u_old",
        })
        self.assertEqual(r1.get("utterance_id"), "u_old")
        sess = self.state.sessions[sid]
        self.assertTrue(any(
            t.get("role") == "listener" and t.get("utterance_id") == "u_old"
            for t in sess.turns
        ), sess.turns)

        r2 = _post(self.base, "/api/freetalk/chunk", {
            "session_id": sid,
            "text": "最初の答え 追加の一言",
            "utterance_id": "u_new",
            "client_utterance_id": "u_new",
            "supersedes": "u_old",
            "cancel_utterance_id": "u_old",
        })
        self.assertEqual(r2.get("utterance_id"), "u_new")
        self.assertFalse(any(t.get("utterance_id") == "u_old" for t in sess.turns), sess.turns)
        self.assertTrue(any(
            t.get("role") == "listener" and t.get("utterance_id") == "u_new"
            for t in sess.turns
        ), sess.turns)

    def test_fails_if_server_ignores_utterance_id(self):
        """サーバが id を捨てて文字列重複判定だけになると、別 id の同じ短答が消える。"""
        start = _post(self.base, "/api/start", {
            "engine": "freetalk", "lang": "ja", "llm": "mock",
            "lottery": False, "cost_mode": "free",
            "topic_id": "random",
        })
        sid = start["session_id"]
        _post(self.base, "/api/freetalk/chunk", {
            "session_id": sid, "text": "みどりです", "utterance_id": "n1",
        })
        _post(self.base, "/api/freetalk/chunk", {
            "session_id": sid, "text": "同じ", "utterance_id": "a1",
        })
        _post(self.base, "/api/freetalk/chunk", {
            "session_id": sid, "text": "同じ", "utterance_id": "a2",
        })
        sess = self.state.sessions[sid]
        same = [t for t in sess.turns if t.get("role") == "listener" and t.get("text") == "同じ"]
        self.assertEqual(len(same), 2, same)
        self.assertEqual({t.get("utterance_id") for t in same}, {"a1", "a2"})


class UtteranceIdStateRollbackTests(unittest.TestCase):
    def test_supersede_rolls_back_name_phase_and_host_questions(self):
        from freetalk import FreeTalkSession

        topic = {
            "id": "t_uid", "title": "机のマグカップに刺さった鉛筆", "summary": "",
            "viewpoints": [], "questions": [], "tags": [], "neta": [], "source": "notion",
        }
        s = FreeTalkSession(topic, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどりです", utterance_id="u_name")
        # 名前未設定に戻して、キャンセル対象ターンで名乗りが入るケース
        s.guest_name = None
        s.opening_stage = "done"
        snap_q = list(s.host_questions)
        snap_phase = s.phase

        s.next_chunk(listener="さとしです", utterance_id="u_old")
        self.assertEqual(s.guest_name, "さとし")
        self.assertGreaterEqual(len(s.host_questions), len(snap_q))

        # キャンセル時の巻き戻し（結合再送の supersedes と同じ経路）
        s._drop_turns_for_utterance("u_old")
        self.assertFalse(any(t.get("utterance_id") == "u_old" for t in s.turns))
        self.assertIsNone(s.guest_name)
        self.assertEqual(s.phase, snap_phase)
        self.assertEqual(s.host_questions, snap_q)

        s.next_chunk(
            listener="さとしです 追加",
            utterance_id="u_new",
            supersedes="u_old",
        )
        self.assertTrue(any(t.get("utterance_id") == "u_new" for t in s.turns))


if __name__ == "__main__":
    unittest.main()
