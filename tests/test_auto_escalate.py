"""キーレーン固定・自動昇格なしのモックテスト。実APIは呼ばない。"""
import json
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
from freetalk.session import normalize_cost_mode, resolve_key_lane  # noqa: E402


class NormalizeModeTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_cost_mode("auto"), "auto")
        self.assertEqual(normalize_cost_mode("free"), "free")
        self.assertEqual(normalize_cost_mode("gachi"), "gachi")
        self.assertEqual(normalize_cost_mode("paid"), "gachi")
        self.assertEqual(normalize_cost_mode(""), "free")


class KeyLaneTests(unittest.TestCase):
    def test_free_is_dev(self):
        self.assertEqual(resolve_key_lane("free", env={}), "dev")

    def test_gachi_is_live(self):
        self.assertEqual(resolve_key_lane("gachi", env={}), "live")

    def test_auto_live_when_paid_key(self):
        env = {"GEMINI_PAID_API_KEY": "paid-key"}
        self.assertEqual(resolve_key_lane("auto", env=env), "live")

    def test_auto_stays_live_lane_even_without_paid_key(self):
        """auto は黙って free レーンに落とさない（開始ゲートで拒否する）。"""
        from freetalk.session import live_mode_key_gate
        env = {"GEMINI_PAID_API_KEY": ""}
        self.assertEqual(resolve_key_lane("auto", env=env), "live")
        ok, err = live_mode_key_gate("auto", env=env)
        self.assertFalse(ok)
        self.assertIn("有料キーが未設定", err)
        ok2, err2 = live_mode_key_gate("gachi", env=env)
        self.assertFalse(ok2)
        self.assertIn("本番ゲストでは始められない", err2)
        ok3, _ = live_mode_key_gate("free", env=env)
        self.assertTrue(ok3)

    def test_play_js_does_not_silently_downgrade_auto_to_free(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("有料キーが未設定なので本番ゲストでは始められない", js)
        self.assertIn("開発・テストは⚙で明示的に選ぶ", js)
        self.assertNotIn("costMode === \"auto\") costMode = \"free\"", js)
        self.assertIn("available_paid", js)


class NoAutoEscalateTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.topic = topics.load_snapshot()["topics"][0]

    def test_can_escalate_always_false(self):
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key"}, clear=False):
            s = FreeTalkSession(self.topic, llm="mock", cost_mode="auto",
                                llm_free="mock", llm_paid="gemini_paid", lottery=False)
            self.assertFalse(s._can_escalate())
            self.assertFalse(s.escalate_llm("llm_cap"))
            self.assertFalse(s.escalate_tts("tts_cap"))

    def test_free_only_never_escalates(self):
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key"}, clear=False):
            s = FreeTalkSession(self.topic, llm="mock", cost_mode="free",
                                llm_free="mock", llm_paid="gemini_paid", lottery=False)
            s.start()
            self.assertEqual(s.key_lane, "dev")
            self.assertFalse(s.escalate_llm("llm_cap"))
            self.assertFalse(s.llm_escalated)
            self.assertFalse(s.note_llm_failure("rate_limit"))
            self.assertFalse(s.llm_escalated)
            self.assertEqual(s.mode_fields()["paid_badge"], "無料")

    def test_gachi_starts_paid_intent(self):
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
            self.assertEqual(s.key_lane, "live")
            self.assertTrue(s.llm_escalated)
            self.assertTrue(s.tts_escalated)
            self.assertEqual(s._llm_name, "gemini_paid")
            self.assertTrue(s._llm_is_paid)
            r = s.start()
            self.assertEqual(r["cost_mode"], "gachi")
            self.assertEqual(r["paid_badge"], "有料")
            self.assertTrue(r.get("ai", {}).get("paid"))

    def test_auto_with_paid_key_starts_live_no_mid_escalate(self):
        with mock.patch.dict("os.environ", {
            "GEMINI_API_KEY": "free-key",
            "GEMINI_PAID_API_KEY": "paid-key",
        }, clear=False):
            s = FreeTalkSession(self.topic, llm="gemini", cost_mode="auto",
                                llm_free="gemini", llm_paid="gemini_paid", lottery=False)
            self.assertEqual(s.key_lane, "live")
            self.assertTrue(s._want_llm_paid())
            # 失敗しても昇格コールは効かない（既に live）
            self.assertFalse(s.note_llm_failure("rate_limit"))
            self.assertFalse(s._can_escalate())

    def test_auto_without_paid_key_does_not_use_free_gemini(self):
        """有料キー無しの auto は live レーンのまま、無料 Gemini に落とさない。"""
        usage.reset_for_tests()
        with mock.patch.dict("os.environ", {
            "GEMINI_API_KEY": "free-key",
            "GEMINI_PAID_API_KEY": "",
        }, clear=False):
            s = FreeTalkSession(self.topic, llm="gemini", cost_mode="auto",
                                llm_free="gemini", llm_paid="gemini_paid", lottery=False)
            self.assertEqual(s.key_lane, "live")
            s._apply_llm_mode()
            self.assertNotEqual(s._llm_name, "gemini")
            self.assertFalse(s._llm_is_paid)
            s.start()
            self.assertTrue(s.wrap_requested)

    def test_gachi_paid_exhausted_does_not_fall_to_free(self):
        usage.reset_for_tests()
        with mock.patch.object(usage, "PAID_DAILY_LLM_CALLS", 0):
            usage.reset_for_tests()
            with mock.patch.dict("os.environ", {
                "GEMINI_API_KEY": "free-key",
                "GEMINI_PAID_API_KEY": "paid-key",
            }, clear=False):
                s = FreeTalkSession(self.topic, llm="mock", cost_mode="gachi",
                                    llm_free="gemini", llm_paid="gemini_paid", lottery=False)
                s.start()
                self.assertEqual(s.key_lane, "live")
                self.assertNotEqual(s._llm_name, "gemini")
                self.assertTrue(s.wrap_requested)

    def test_resource_exhausted_soft_closes(self):
        def http(method, url, headers, body, timeout):
            return 402, {}, b'{"error":{"message":"Payment Required"}}'

        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key"}, clear=False):
            s = FreeTalkSession(self.topic, lang="ja", llm="gemini_paid", cost_mode="gachi",
                                llm_free="mock", llm_paid="gemini_paid", http=http, lottery=False)
            chunk, ai = s._generate("react", "none")
            self.assertEqual(ai.get("reason"), "resource_exhausted")
            self.assertTrue(s.wrap_requested)
            self.assertEqual(chunk.get("phase"), "closing")
            # 有料への再試行なし（1 回の 402 のみ）
            self.assertEqual(s._llm_name, "gemini_paid")

    def test_conversation_kept_across_mode_switch(self):
        with mock.patch.dict("os.environ", {"GEMINI_PAID_API_KEY": "paid-key"}, clear=False):
            s = FreeTalkSession(self.topic, llm="mock", cost_mode="free", llm_free="mock",
                                llm_paid="gemini_paid", lottery=False)
            s.start()
            s.next_chunk("ある")
            n = len(s.turns)
            s.set_cost_mode("gachi")
            self.assertEqual(len(s.turns), n)
            self.assertEqual(s.key_lane, "live")

    def test_paid_exhausted_notice_without_escalate(self):
        with mock.patch.object(usage, "PAID_DAILY_LLM_CALLS", 0):
            usage.reset_for_tests()
            with mock.patch.dict("os.environ", {
                "GEMINI_PAID_API_KEY": "paid-key",
                "GEMINI_API_KEY": "free-key",
            }, clear=False):
                s = FreeTalkSession(self.topic, llm="mock", cost_mode="gachi",
                                    llm_free="gemini", llm_paid="gemini_paid", lottery=False)
                self.assertFalse(s.escalate_llm("llm_cap"))
                self.assertEqual(s.key_lane, "live")
                s._apply_llm_mode()
                self.assertNotEqual(s._llm_name, "gemini")


class GenerateNoEscalateIntegration(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.topic = topics.load_snapshot()["topics"][0]

    def test_generate_429_does_not_switch_to_paid(self):
        calls = {"n": 0}

        def http(method, url, headers, body, timeout):
            calls["n"] += 1
            return 429, {}, b'{"error":{"message":"quota"}}'

        with mock.patch.dict("os.environ", {
            "GEMINI_API_KEY": "free-key",
            "GEMINI_PAID_API_KEY": "gemini-paid",
        }, clear=False):
            # paid key 無し扱いの auto→ 実際は paid key があるので live になる。
            # 明示的に free で 429 を確認。
            s = FreeTalkSession(self.topic, lang="ja", llm="gemini", cost_mode="free",
                                llm_free="gemini", llm_paid="gemini_paid", http=http, lottery=False)
            chunk, ai = s._generate("react", "none")
            self.assertEqual(ai.get("reason"), "rate_limit")
            self.assertEqual(s.key_lane, "dev")
            self.assertFalse(s._llm_is_paid)
            self.assertNotEqual(s._llm_name, "gemini_paid")


if __name__ == "__main__":
    unittest.main()
