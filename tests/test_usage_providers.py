"""無料／有料プロバイダ選択・残枠・フォールバック（実APIは呼ばない）。"""
import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import llm_provider  # noqa: E402
import topics  # noqa: E402
import usage  # noqa: E402
import voice  # noqa: E402
from freetalk import FreeTalkSession  # noqa: E402


class UsageCounterTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_snapshot_has_no_secrets(self):
        snap = usage.snapshot()
        blob = json.dumps(snap)
        self.assertNotIn("API_KEY", blob)
        self.assertNotIn("sk-", blob)
        self.assertIn("free", snap)
        self.assertIn("paid", snap)
        self.assertEqual(snap["free"]["kind"], "estimated")
        self.assertEqual(snap["paid"]["kind"], "estimated")

    def test_paid_daily_llm_cap_blocks(self):
        with mock.patch.object(usage, "PAID_DAILY_LLM_CALLS", 2):
            usage.reset_for_tests()
            self.assertTrue(usage.can_use_llm(True, "gemini_paid")[0])
            usage.record_llm(True, "gemini_paid", 10)
            usage.record_llm(True, "gemini_paid", 10)
            ok, reason = usage.can_use_llm(True, "gemini_paid")
            self.assertFalse(ok)
            self.assertEqual(reason, "daily_cap")

    def test_paid_tts_char_cap(self):
        with mock.patch.object(usage, "PAID_DAILY_TTS_CHARS", 100):
            usage.reset_for_tests()
            ok, _ = usage.can_use_tts(True, "chirp3_hd", 50)
            self.assertTrue(ok)
            usage.record_tts(True, "chirp3_hd", 90)
            ok, reason = usage.can_use_tts(True, "chirp3_hd", 20)
            self.assertFalse(ok)
            self.assertEqual(reason, "daily_cap")

    def test_monthly_budget(self):
        with mock.patch.object(usage, "APP_MONTHLY_BUDGET_JPY", 1):
            with mock.patch.object(usage, "PAID_MONTHLY_BUDGET_JPY", 1500):
                with mock.patch.object(usage, "JPY_PER_PAID_LLM_CALL", 1.0):
                    usage.reset_for_tests()
                    # トークン無し → コール推定フォールバック（¥1）でアプリ予算超過
                    usage.record_llm(True, "gemini_paid", 0)
                    ok, reason = usage.can_use_llm(True, "gemini_paid")
                    self.assertFalse(ok)
                    self.assertEqual(reason, "monthly_budget")

    def test_mark_exhausted_and_ratelimit_header(self):
        usage.note_ratelimit("groq", {"x-ratelimit-remaining-requests": "3", "x-ratelimit-remaining-tokens": "100"})
        snap = usage.snapshot()
        self.assertEqual(snap["providers"]["groq"]["kind"], "actual")
        self.assertEqual(snap["providers"]["groq"]["remaining_requests"], 3)
        usage.mark_exhausted("groq")
        self.assertTrue(usage.is_exhausted("groq"))
        ok, reason = usage.can_use_llm(True, "groq")
        self.assertFalse(ok)
        self.assertEqual(reason, "quota")
        snap2 = usage.snapshot()
        self.assertEqual(snap2["providers"]["groq"]["remaining_requests"], 0)


class ProviderStatusTests(unittest.TestCase):
    def test_llm_options_disable_without_keys(self):
        env = {"GEMINI_API_KEY": "", "GEMINI_PAID_API_KEY": "", "GROQ_API_KEY": "", "OPENAI_API_KEY": ""}
        with mock.patch.dict("os.environ", env, clear=False):
            opts = {o["value"]: o for o in llm_provider.llm_options_for_status()}
        self.assertTrue(opts["mock"]["available"])
        self.assertFalse(opts["gemini"]["key_present"])
        self.assertFalse(opts["gemini_paid"]["available"])
        self.assertFalse(opts["groq"]["available"])
        self.assertFalse(opts["openai"]["available"])

    def test_llm_options_enable_with_keys(self):
        env = {"GEMINI_API_KEY": "free", "GEMINI_PAID_API_KEY": "paid", "GROQ_API_KEY": "g", "OPENAI_API_KEY": "sk"}
        with mock.patch.dict("os.environ", env, clear=False):
            opts = {o["value"]: o for o in llm_provider.llm_options_for_status()}
        self.assertTrue(opts["gemini"]["key_present"])
        self.assertTrue(opts["gemini_paid"]["available"])
        self.assertTrue(opts["groq"]["available"])
        self.assertTrue(opts["openai"]["available"])

    def test_voice_chirp_disabled_without_key(self):
        with mock.patch.dict("os.environ", {"GOOGLE_TTS_API_KEY": "", "GOOGLE_TTS_SERVICE_ACCOUNT_JSON": ""}, clear=False):
            st = voice.status()
        chirp = next(o for o in st["options"] if o["value"] == "chirp3_hd")
        self.assertFalse(chirp["available"])

    def test_chirp_pronounce_alias(self):
        self.assertIn("ティーテンダー", voice.chirp_pronounce("hello teatender", "ja"))


class FreeTalkPaidToggleTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.topic = topics.load_snapshot()["topics"][0]

    def test_toggle_keeps_conversation(self):
        s = FreeTalkSession(self.topic, lang="ja", llm="mock", cost_mode="free", lottery=False)
        s.start()
        s.next_chunk("ある")
        n = len(s.turns)
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-x"}, clear=False):
            info = s.set_paid(True)
        self.assertEqual(info["cost_mode"], "gachi")
        self.assertEqual(len(s.turns), n)  # 履歴は消えない

    def test_paid_without_key_does_not_use_free_gemini(self):
        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "", "GROQ_API_KEY": "", "GEMINI_API_KEY": "free-key",
        }, clear=False):
            s = FreeTalkSession(self.topic, llm="mock", cost_mode="gachi",
                                llm_free="gemini", llm_paid="gemini_paid", lottery=False)
            s.start()
            self.assertEqual(s.cost_mode, "gachi")
            self.assertEqual(s.key_lane, "live")
            self.assertNotEqual(s._llm_name, "gemini")
            self.assertTrue(s.wrap_requested or s.paid_notice)

    def test_cap_forces_soft_close_not_free_gemini(self):
        with mock.patch.object(usage, "PAID_DAILY_LLM_CALLS", 0):
            usage.reset_for_tests()
            with mock.patch.dict("os.environ", {
                "GEMINI_PAID_API_KEY": "x", "GEMINI_API_KEY": "free-key",
            }, clear=False):
                s = FreeTalkSession(self.topic, llm="mock", cost_mode="gachi",
                                    llm_paid="gemini_paid", llm_free="gemini", lottery=False)
                s.start()
                self.assertNotEqual(s._llm_name, "gemini")
                self.assertTrue(s.wrap_requested)


class ApiUsageAndPaidTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.state = app.AppState(llm="mock")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.state, passcode=""))
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as res:
            return json.loads(res.read().decode())

    def _post(self, path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req) as res:
            return json.loads(res.read().decode())

    def test_usage_endpoint(self):
        u = self._get("/api/usage")
        self.assertIn("free", u)
        self.assertIn("paid", u)
        self.assertIn("caps", u)
        self.assertNotIn("GEMINI_API_KEY", json.dumps(u))

    def test_status_includes_usage_and_llm_paid_options(self):
        st = self._get("/api/status")
        self.assertIn("usage", st)
        vals = [o["value"] for o in st["llm"]["options"]]
        self.assertIn("gemini_paid", vals)
        self.assertIn("groq", vals)
        voice_vals = [o["value"] for o in st["voices"]["options"]]
        self.assertIn("chirp3_hd", voice_vals)

    def test_start_and_toggle_paid(self):
        r = self._post("/api/start", {
            "engine": "freetalk", "lang": "ja", "topic_id": "random", "llm": "mock",
            "cost_mode": "free", "llm_free": "mock", "llm_paid": "gemini_paid",
            "tts_free": "browser", "tts_paid": "chirp3_hd",
        })
        sid = r["session_id"]
        self.assertEqual(r.get("cost_mode"), "free")
        self.assertEqual(r.get("paid_badge"), "無料")
        # 有料キー無しの gachi 切替は拒否される（無料キーへ落とさない）
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": ""}, clear=False):
            try:
                self._post("/api/freetalk/paid", {"session_id": sid, "cost_mode": "gachi"})
                self.fail("expected HTTP 400")
            except urllib.error.HTTPError as e:
                self.assertEqual(e.code, 400)
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-for-test"}, clear=False):
            with mock.patch.object(usage, "ensure_hydrated_for_paid", return_value=True):
                with mock.patch.object(usage, "paid_budget_ready", return_value=True):
                    t = self._post("/api/freetalk/paid", {"session_id": sid, "cost_mode": "gachi"})
        self.assertTrue(t["ok"])
        self.assertEqual(t["cost_mode"], "gachi")
        self.assertIn("usage", t)
        self.assertIn("dashboards", t["usage"])
        self.assertTrue(t["usage"]["free"].get("caps_unverified"))


class GroqClientMockHttpTests(unittest.TestCase):
    def test_groq_parses_json_and_headers(self):
        usage.reset_for_tests()

        def http(method, url, headers, body, timeout):
            self.assertIn("api.groq.com", url)
            self.assertTrue(headers.get("Authorization", "").startswith("Bearer "))
            raw = json.dumps({
                "choices": [{"message": {"content": '{"text":"hi","phase":"react","invite":true,"lang":"en","summary_update":"x"}'}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            }).encode()
            return 200, {"x-ratelimit-remaining-requests": "12", "x-ratelimit-remaining-tokens": "999"}, raw

        client = llm_provider.GroqClient(http=http, key_getter=lambda: "test-key")
        out = client.generate("sys", "user", json_mode=True)
        self.assertIn("hi", out["text"])
        snap = usage.snapshot()
        self.assertEqual(snap["providers"]["groq"]["remaining_requests"], 12)
        self.assertEqual(snap["providers"]["groq"]["kind"], "actual")

    def test_groq_429_does_not_mark_exhausted(self):
        """一時的 429 は当日枯渇にしない（クールダウン＋待ちは呼び出し側）。"""
        usage.reset_for_tests()

        def http(method, url, headers, body, timeout):
            return 429, {}, b'{"error":{"message":"rate"}}'

        client = llm_provider.GroqClient(http=http, key_getter=lambda: "test-key")
        with self.assertRaises(llm_provider.LLMUnavailable) as cm:
            client.generate("s", "u")
        self.assertEqual(cm.exception.reason, "rate_limit")
        self.assertFalse(usage.is_exhausted("groq"))


if __name__ == "__main__":
    unittest.main()
