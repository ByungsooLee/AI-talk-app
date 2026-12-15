"""自動（無料→有料）昇格・無料のみ・ガチ開始のモックテスト。実APIは呼ばない。"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import llm_provider  # noqa: E402
import topics  # noqa: E402
import usage  # noqa: E402
from freetalk import FreeTalkSession  # noqa: E402
from freetalk.session import ESCALATE_FAIL_THRESHOLD, normalize_cost_mode  # noqa: E402


class NormalizeModeTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_cost_mode("auto"), "auto")
        self.assertEqual(normalize_cost_mode("free"), "free")
        self.assertEqual(normalize_cost_mode("gachi"), "gachi")
        self.assertEqual(normalize_cost_mode("paid"), "gachi")
        self.assertEqual(normalize_cost_mode(""), "auto")


class AutoEscalateTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.topic = topics.load_snapshot()["topics"][0]

    def test_free_only_never_escalates(self):
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key"}, clear=False):
            s = FreeTalkSession(self.topic, llm="mock", cost_mode="free",
                                llm_free="mock", llm_paid="gemini_paid", lottery=False)
            s.start()
            self.assertFalse(s.escalate_llm("llm_cap"))
            self.assertFalse(s.llm_escalated)
            self.assertFalse(s.note_llm_failure("rate_limit"))
            self.assertFalse(s.llm_escalated)
            for _ in range(ESCALATE_FAIL_THRESHOLD + 1):
                s.note_llm_failure("server")
            self.assertFalse(s.llm_escalated)
            self.assertEqual(s.mode_fields()["paid_badge"], "無料")

    def test_gachi_starts_paid_intent(self):
        import json

        def http(method, url, headers, body, timeout):
            raw = json.dumps({
                "candidates": [{"content": {"parts": [
                    {"text": '{"text":"こんにちは。質問です？","phase":"opening","invite":true,"lang":"ja","summary_update":"x"}'}
                ]}}],
                "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
            }).encode()
            return 200, {}, raw

        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key", "GEMINI_API_KEY": ""}, clear=False):
            s = FreeTalkSession(self.topic, llm="gemini_paid", cost_mode="gachi",
                                llm_free="mock", llm_paid="gemini_paid", http=http, lottery=False)
            self.assertTrue(s.llm_escalated)
            self.assertTrue(s.tts_escalated)
            self.assertEqual(s._llm_name, "gemini_paid")
            self.assertTrue(s._llm_is_paid)
            r = s.start()
            self.assertEqual(r["cost_mode"], "gachi")
            self.assertEqual(r["paid_badge"], "有料")
            self.assertTrue(r.get("ai", {}).get("paid"))

    def test_auto_escalate_llm_on_daily_cap(self):
        with mock.patch.object(usage, "FREE_DAILY_LLM_CALLS", 0):
            usage.reset_for_tests()
            with mock.patch.dict("os.environ", {
                "GEMINI_API_KEY": "free-key",
                "GEMINI_PAID_API_KEY": "paid-key",
            }, clear=False):
                s = FreeTalkSession(self.topic, llm="gemini", cost_mode="auto",
                                    llm_free="gemini", llm_paid="gemini_paid", lottery=False)
                # 生成前の解決でキャップ→昇格
                s._apply_llm_mode()
                self.assertTrue(s.llm_escalated)
                self.assertEqual(s._llm_name, "gemini_paid")
                fields = s.mode_fields()
                self.assertEqual(fields["paid_badge"], "有料")
                self.assertTrue(fields["paid_notice"] or fields["switch_notices"])

    def test_auto_escalate_llm_on_429(self):
        with mock.patch.dict("os.environ", {
            "GEMINI_API_KEY": "free-key",
            "GEMINI_PAID_API_KEY": "paid-key",
        }, clear=False):
            s = FreeTalkSession(self.topic, llm="gemini", cost_mode="auto",
                                llm_free="gemini", llm_paid="gemini_paid", lottery=False)
            self.assertFalse(s.llm_escalated)
            ok = s.note_llm_failure("rate_limit")
            self.assertTrue(ok)
            self.assertTrue(s.llm_escalated)
            self.assertTrue(s._llm_is_paid)
            notice = s.paid_notice
            self.assertTrue(notice)
            self.assertIn("有料", notice)

    def test_auto_escalate_llm_on_repeated_failures(self):
        with mock.patch.dict("os.environ", {
            "GEMINI_API_KEY": "free-key",
            "GEMINI_PAID_API_KEY": "paid-key",
        }, clear=False):
            s = FreeTalkSession(self.topic, llm="gemini", cost_mode="auto",
                                llm_free="gemini", llm_paid="gemini_paid", lottery=False)
            self.assertFalse(s.note_llm_failure("server"))
            self.assertFalse(s.llm_escalated)
            self.assertTrue(s.note_llm_failure("network"))
            self.assertTrue(s.llm_escalated)

    def test_auto_escalate_tts_on_cap(self):
        with mock.patch.object(usage, "FREE_DAILY_TTS_REQUESTS", 0):
            usage.reset_for_tests()
            with mock.patch.dict("os.environ", {"GOOGLE_TTS_API_KEY": "tts-key"}, clear=False):
                s = FreeTalkSession(self.topic, llm="mock", cost_mode="auto",
                                    llm_free="mock", tts_free="gemini_tts", tts_paid="chirp3_hd", lottery=False)
                # gemini_tts を無料側にしたとき日次キャップで昇格
                with mock.patch("voice.gemini_tts_enabled", return_value=True):
                    with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "k", "TEATENDER_GEMINI_TTS": "1"}, clear=False):
                        s.tts_free = "gemini_tts"
                        s._maybe_escalate_tts_for_cap()
                        self.assertTrue(s.tts_escalated)
                        self.assertIn("声", s.paid_notice)

    def test_auto_escalate_tts_on_429(self):
        with mock.patch.dict("os.environ", {"GOOGLE_TTS_API_KEY": "tts-key"}, clear=False):
            s = FreeTalkSession(self.topic, llm="mock", cost_mode="auto",
                                tts_free="browser", tts_paid="chirp3_hd", lottery=False)
            # browser はキャップ対象外なので失敗経路で昇格
            s.tts_free = "gemini_tts"
            self.assertTrue(s.note_tts_failure("rate_limit"))
            self.assertTrue(s.tts_escalated)

    def test_conversation_kept_across_escalate(self):
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key"}, clear=False):
            s = FreeTalkSession(self.topic, llm="mock", cost_mode="auto", llm_free="mock", llm_paid="gemini_paid", lottery=False)
            s.start()
            s.next_chunk("ある")
            n = len(s.turns)
            s.note_llm_failure("rate_limit")
            self.assertEqual(len(s.turns), n)

    def test_paid_exhausted_stays_free_with_notice(self):
        with mock.patch.object(usage, "PAID_DAILY_LLM_CALLS", 0):
            usage.reset_for_tests()
            with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key"}, clear=False):
                s = FreeTalkSession(self.topic, llm="mock", cost_mode="auto",
                                    llm_free="mock", llm_paid="gemini_paid", lottery=False)
                self.assertFalse(s.escalate_llm("llm_cap"))
                self.assertIn("有料", s.paid_notice)


class GenerateEscalateIntegration(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.topic = topics.load_snapshot()["topics"][0]

    def test_generate_escalates_after_rate_limit_then_succeeds(self):
        calls = {"n": 0}

        def http(method, url, headers, body, timeout):
            calls["n"] += 1
            if "gemini-paid" in headers.get("x-goog-api-key", "") or calls["n"] >= 2:
                # 有料キーでの成功レスポンス
                import json
                raw = json.dumps({
                    "candidates": [{"content": {"parts": [
                        {"text": '{"text":"はい、どうでしょう？","phase":"react","invite":true,"lang":"ja","summary_update":"x"}'}
                    ]}}],
                    "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
                }).encode()
                return 200, {}, raw
            return 429, {}, b'{"error":{"message":"quota"}}'

        with mock.patch.dict("os.environ", {
            "GEMINI_API_KEY": "free-key",
            "GEMINI_PAID_API_KEY": "gemini-paid",
        }, clear=False):
            s = FreeTalkSession(self.topic, lang="ja", llm="gemini", cost_mode="auto",
                                llm_free="gemini", llm_paid="gemini_paid", http=http, lottery=False)
            # 無料クライアントが 429 → 昇格 → 有料で成功
            chunk, ai = s._generate("react", "none")
            self.assertEqual(ai.get("state"), "ok")
            self.assertTrue(s.llm_escalated)
            self.assertTrue(ai.get("paid"))


if __name__ == "__main__":
    unittest.main()
