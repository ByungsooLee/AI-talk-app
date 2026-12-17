"""Synthetic inputs only. No model or Notion network calls."""
import json
import unittest
from unittest.mock import Mock, patch

from freetalk.harness import Cache, parse, compose
from freetalk.session import FreeTalkSession
from freetalk.prompts import SYSTEM_PROMPT


def row(key: str = "TT-123", status: str = "採用", scope: str = "導入") -> dict:
    return {"properties": {
        "ID": {"title": [{"plain_text": key}]},
        "判定": {"select": {"name": status}},
        "適用": {"select": {"name": scope}},
        "言語": {"select": {"name": "ja"}},
        "原則": {"rich_text": [{"plain_text": "EXAMPLE_" + key}]},
        "例外": {"rich_text": []},
        "memo": {"rich_text": [{"plain_text": "never_include"}]},
    }}


class PrivateHarnessTest(unittest.TestCase):
    def test_approved_fields(self):
        rules = parse([row(), row("TT-124", "停止"), row("TT-125", "未審査")])
        prompt, n = compose(SYSTEM_PROMPT, rules, "ja", "opening")
        self.assertEqual(n, 1)
        self.assertIn("EXAMPLE_TT-123", prompt)
        self.assertNotIn("never_include", prompt)
        self.assertNotIn("exactly two short beats", prompt)
        self.assertIn("AFTER YOU ASK", prompt)
        self.assertEqual(compose(SYSTEM_PROMPT, rules, "ja", "react"), (SYSTEM_PROMPT, 0))
        self.assertEqual(compose(SYSTEM_PROMPT, rules, "ko", "opening"), (SYSTEM_PROMPT, 0))

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            parse([row(), row()])

    def test_switch(self):
        s = FreeTalkSession({"id": "demo"})
        s.rules = parse([row(), row("TT-124", scope="全体")])
        s.rule_status = "ready"
        s.allowed_providers = frozenset(["openai"])
        s._client = Mock()
        for provider, phase, n in [("openai", "opening", 2), ("gemini", "react", 0),
                                   ("openai", "react", 1)]:
            s._llm_name = s._client.name = provider
            _, meta = s._request_chunk('{"opening_hint":"old"}', phase)
            system, user = s._client.generate.call_args.args
            self.assertEqual(meta["rule_count"], n)
            self.assertNotIn("EXAMPLE", json.dumps(meta))
            self.assertEqual("EXAMPLE_TT-124" in system, bool(n))
            if n == 2:
                self.assertNotIn("old", user)

    def test_cache(self):
        cache = Cache()
        cache.providers = frozenset(["openai"])
        cache.client = Mock()
        cache.path = "/fake"
        cache.client.request.return_value = {"results": [row()], "has_more": False}
        cache.refresh()
        self.assertEqual(cache.snapshot()[1], "ready")
        cache.client.request.side_effect = TimeoutError()
        cache.refresh()
        self.assertEqual(cache.snapshot()[1], "cached")
        cache.last_ok -= 1000
        self.assertEqual(cache.snapshot(), ((), "unavailable"))
        cache.client.request.side_effect = None
        cache.client.request.return_value = {"results": [], "has_more": False}
        cache.refresh()
        self.assertEqual(cache.snapshot(), ((), "ready"))

    def test_no_passcode(self):
        with patch.dict("os.environ", {"TEATENDER_HARNESS_TOKEN": "fake",
                "TEATENDER_HARNESS_SOURCE": "fake", "TEATENDER_HARNESS_PROVIDERS": "openai"}):
            cache = Cache()
            cache.configure(False)
            self.assertEqual(cache.snapshot(), ((), "off"))

    def test_session_on_and_off(self):
        from app import AppState
        state = AppState(llm="mock")
        state.harness.providers = frozenset(["openai"])
        rules = parse([row(), row("TT-124", scope="全体")])
        client = Mock()
        client.name = "openai"
        client.generate.return_value = {"text": json.dumps({
            "text": "AIです。どんな色が好き？", "phase": "opening",
            "invite": True, "lang": "ja"})}

        def use_fake(session, prefer=None):
            session._client = client
            session._llm_name = "openai"
            session._llm_is_paid = True

        with patch.object(FreeTalkSession, "_apply_llm_mode", use_fake), \
                patch.object(state.harness, "snapshot", return_value=(rules, "ready")), \
                patch("usage.record_llm"):
            for enabled in (True, False):
                client.generate.reset_mock()
                client.generate.return_value = {"text": json.dumps({
                    "text": "じゃあ、いま聴き直すと何が残りますか？", "phase": "react",
                    "invite": True, "lang": "ja"})}
                reply = state.start({"engine": "freetalk", "lang": "ja", "lottery": False,
                                     "use_harness": enabled, "cost_mode": "free"})
                self.assertNotIn("EXAMPLE_", json.dumps(reply))
                # 開口は定型（LLMなし）。ハーネスはセッションに載り、最初の LLM 反応で rule_count が出る。
                sid = reply["session_id"]
                sess = state.sessions[sid]
                self.assertEqual(len(sess.rules), 2 if enabled else 0)
                state.freetalk_chunk({"session_id": sid, "text": "みどり"})
                state.freetalk_chunk({"session_id": sid, "text": "はい"})  # candidate 確認
                react = state.freetalk_chunk({"session_id": sid, "text": "あるよ"})
                self.assertNotIn("EXAMPLE_", json.dumps(react))
                if enabled:
                    self.assertGreaterEqual(react["ai"].get("rule_count", 0), 1)
                    self.assertTrue(client.generate.called)
                    self.assertIn("EXAMPLE_", client.generate.call_args.args[0])
                else:
                    self.assertEqual(react["ai"].get("rule_count", 0), 0)

    def test_private_login(self):
        import threading
        import urllib.request
        import urllib.error
        import http.cookiejar
        import app
        from http.server import ThreadingHTTPServer
        state = app.AppState(llm="mock")
        state.harness.providers = frozenset(["openai"])
        with ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(state, "testpw")) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                base = "http://127.0.0.1:" + str(srv.server_port)
                op = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    op.open(base + "/play?pass=testpw")
                self.assertEqual(ctx.exception.code, 401)
                ctx.exception.close()
                with op.open(base + "/login", b"pass=testpw") as reply:
                    self.assertEqual(reply.geturl(), base + "/play")
            finally:
                srv.shutdown()
                thread.join()
