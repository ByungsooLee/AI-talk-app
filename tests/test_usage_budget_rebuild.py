"""Rebuild billing: アプリ予算 1200・reserve/settle・トークン円・402 reason（モックのみ）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import llm_provider as lp  # noqa: E402
import usage  # noqa: E402
import usage_cost as cost  # noqa: E402


class AppBudgetStopTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_app_budget_default_1200(self):
        self.assertEqual(usage.APP_MONTHLY_BUDGET_JPY, 1200)
        self.assertEqual(usage.PAID_MONTHLY_BUDGET_JPY, 1500)
        snap = usage.snapshot()
        self.assertEqual(snap["app_budget_jpy"], 1200)
        self.assertEqual(snap["paid"]["app_budget_jpy"], 1200)
        self.assertEqual(snap["paid"]["month_budget_jpy"], 1500)
        self.assertIn("chirp_free_chars_remaining", snap)

    def test_app_stops_at_1200_not_1500(self):
        with mock.patch.object(usage, "APP_MONTHLY_BUDGET_JPY", 1200):
            with mock.patch.object(usage, "PAID_MONTHLY_BUDGET_JPY", 1500):
                usage.reset_for_tests()
                # seed でちょうど 1200 まで使う
                with usage._lock:
                    usage._roll()
                    usage._state["paid"]["month_yen_seed"] = 1200.0
                ok, reason = usage.can_use_llm(True, "gemini_paid")
                self.assertFalse(ok)
                self.assertEqual(reason, "monthly_budget")
                # 表示天井 1500 より手前で止まること
                yen = usage.snapshot()["paid"]["month_yen_used_estimated"]
                self.assertGreaterEqual(yen, 1200)
                self.assertLess(yen, 1500)


class ReserveSettleTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_reserve_then_settle_success(self):
        ok, reason, reserved = usage.reserve_llm(True, "gemini_paid", 1000)
        self.assertTrue(ok)
        self.assertEqual(reason, "")
        self.assertGreater(reserved, 0)
        with usage._lock:
            self.assertGreater(usage._state["paid"]["reserved_yen"], 0)
        usage.settle_llm(True, "gemini_paid", reserved_yen=reserved, tin=700, tout=300)
        with usage._lock:
            self.assertEqual(usage._state["paid"]["reserved_yen"], 0.0)
            self.assertEqual(usage._state["paid"]["month_llm_in_tokens"], 700)
            self.assertEqual(usage._state["paid"]["month_llm_out_tokens"], 300)
        # トークン円が入っている
        yen = usage.snapshot()["paid"]["month_yen_used_estimated"]
        self.assertGreater(yen, 0)

    def test_reserve_release_on_failure(self):
        ok, _, reserved = usage.reserve_llm(True, "gemini_paid", 5000)
        self.assertTrue(ok)
        usage.settle_llm(True, "gemini_paid", reserved_yen=reserved, failed=True)
        with usage._lock:
            self.assertEqual(usage._state["paid"]["reserved_yen"], 0.0)
            self.assertEqual(usage._state["paid"]["month_llm_calls"], 0)

    def test_reserve_tts_and_settle(self):
        ok, reason, reserved = usage.reserve_tts(True, "chirp3_hd", 2000)
        self.assertTrue(ok)
        usage.settle_tts(True, "chirp3_hd", 2000, reserved_yen=reserved)
        with usage._lock:
            self.assertEqual(usage._state["paid"]["month_chirp_chars"], 2000)
            self.assertEqual(usage._state["paid"]["reserved_yen"], 0.0)

    def test_tts_from_cache_adds_no_yen(self):
        usage.record_tts(True, "chirp3_hd", 5000, from_cache=True)
        with usage._lock:
            self.assertEqual(usage._state["paid"]["month_chirp_chars"], 0)
            self.assertEqual(usage._state["paid"]["month_tts_chars"], 0)


class TokenYenNotFixedCallTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_no_08_yen_when_tokens_provided(self):
        """トークンがあるとき ¥0.8/call パスを使わない。"""
        usage.record_llm(True, "gemini_paid", tin=1_000_000, tout=0)
        yen = usage.snapshot()["paid"]["month_yen_used_estimated"]
        # 1M input × $0.30 × 161.87 ≈ 48.56
        expected, kind = cost.llm_token_yen(1_000_000, 0, provider="gemini_paid")
        self.assertEqual(kind, "estimated")
        self.assertAlmostEqual(yen, round(expected, 1), places=1)
        # ¥0.8 なら 0.8 になるはず → 大きく異なること
        self.assertNotAlmostEqual(yen, 0.8, places=1)

    def test_flash_lite_rates_documented(self):
        self.assertEqual(cost.GEMINI_FLASH_LITE_USD_PER_1M_INPUT, 0.30)
        self.assertEqual(cost.GEMINI_FLASH_LITE_USD_PER_1M_OUTPUT, 2.50)
        self.assertEqual(cost.GEMINI_FLASH_LITE_USD_PER_1M_CACHED_INPUT, 0.03)

    def test_cached_input_cheaper_than_full_input(self):
        full, _ = cost.llm_token_yen(100_000, 0, provider="gemini_paid")
        cached, _ = cost.llm_token_yen(100_000, 0, provider="gemini_paid", cached_tin=100_000)
        self.assertLess(cached, full)
        self.assertGreater(cached, 0.0)


class Http402ReasonTests(unittest.TestCase):
    def test_gemini_402_is_resource_exhausted_not_rate_limit(self):
        def http(method, url, headers, body, timeout):
            return 402, {}, b'{"error":{"message":"Payment Required","status":"RESOURCE_EXHAUSTED"}}'

        client = lp.GeminiClient(http=http, key_getter=lambda: "k", paid=True)
        with self.assertRaises(lp.LLMUnavailable) as cm:
            client.generate("s", "u")
        self.assertEqual(cm.exception.reason, "resource_exhausted")
        self.assertNotEqual(cm.exception.reason, "rate_limit")

    def test_gemini_429_still_rate_limit(self):
        usage.reset_for_tests()

        def http(method, url, headers, body, timeout):
            return 429, {}, b'{"error":{"message":"rate"}}'

        client = lp.GeminiClient(http=http, key_getter=lambda: "k", paid=True)
        with self.assertRaises(lp.LLMUnavailable) as cm:
            client.generate("s", "u")
        self.assertEqual(cm.exception.reason, "rate_limit")

    def test_gemini_5xx_is_server(self):
        def http(method, url, headers, body, timeout):
            return 503, {}, b'{"error":{"message":"busy"}}'

        client = lp.GeminiClient(http=http, key_getter=lambda: "k")
        with self.assertRaises(lp.LLMUnavailable) as cm:
            client.generate("s", "u")
        self.assertEqual(cm.exception.reason, "server")

    def test_temperature_not_sent_to_gemini(self):
        bodies = []

        def http(method, url, headers, body, timeout):
            bodies.append(json.loads(body.decode()))
            raw = json.dumps({
                "candidates": [{"content": {"parts": [{"text": '{"class":"tangent","reply":"雨ですね。"}'}]}}],
                "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
            }).encode()
            return 200, {}, raw

        client = lp.GeminiClient(http=http, key_getter=lambda: "k")
        client.generate("sys", "user", json_mode=True)
        gen = bodies[0]["generationConfig"]
        self.assertNotIn("temperature", gen)


class ReactorRegenCapTests(unittest.TestCase):
    def test_regenerate_count_capped_at_one(self):
        usage.reset_for_tests()
        calls = {"n": 0}

        def http(method, url, headers, body, timeout):
            calls["n"] += 1
            if calls["n"] == 1:
                # novel word を足す返事
                text = '{"class":"on_topic","reply":"昔よく聞いていた応援ソングを思い出したんですね。"}'
            else:
                text = '{"class":"on_topic","reply":"応援ソングの話ですね。"}'
            raw = json.dumps({
                "candidates": [{"content": {"parts": [{"text": text}]}}],
                "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 2},
            }).encode()
            return 200, {}, raw

        client = lp.GeminiClient(http=http, key_getter=lambda: "paid", paid=True)
        r = lp.Reactor("gemini_paid", client, max_calls=10, style="strict")
        ctx = {
            "listener": "応援ソングを聞いていました",
            "waiting_at_ask": False,
            "segment_label": "歌",
            "segment_lines_so_far": ["応援ソングの話"],
            "ask": "",
        }
        decision, info = r.react(ctx)
        self.assertEqual(info.get("regenerate_count"), 1)
        self.assertEqual(r.regenerate_count, 1)
        self.assertLessEqual(calls["n"], 2)  # 初回 + 最大1 regenerate


class HydrateFailClosedTests(unittest.TestCase):
    """Notion が読めないとき有料呼び出しを止める（常時実行・モックのみ）。"""

    def test_notion_unreadable_blocks_all_paid_calls(self):
        usage.reset_for_tests()
        with usage._lock:
            usage._state["hydrated"] = False
            usage._state["hydrate_next_at"] = 0.0
            usage._state["hydrate_backoff_sec"] = usage._HYDRATE_BACKOFF_INITIAL
        with mock.patch("usage_log.month_total", side_effect=RuntimeError("no network")):
            self.assertFalse(usage.hydrate_month_from_notion())
        self.assertFalse(usage.paid_budget_ready())
        ok_llm, reason_llm = usage.can_use_llm(True, "gemini_paid")
        self.assertFalse(ok_llm)
        self.assertEqual(reason_llm, "hydrate_pending")
        ok_tts, reason_tts = usage.can_use_tts(True, "chirp3_hd", 100)
        self.assertFalse(ok_tts)
        self.assertEqual(reason_tts, "hydrate_pending")
        ok_r, reason_r, yen_r = usage.reserve_llm(True, "gemini_paid", 200)
        self.assertFalse(ok_r)
        self.assertEqual(reason_r, "hydrate_pending")
        self.assertEqual(yen_r, 0.0)
        ok_tr, reason_tr, yen_tr = usage.reserve_tts(True, "gemini_tts", 80)
        self.assertFalse(ok_tr)
        self.assertEqual(reason_tr, "hydrate_pending")
        self.assertEqual(yen_tr, 0.0)
        # バックオフ中は再照会しない
        with mock.patch("usage_log.month_total") as mt:
            self.assertFalse(usage.hydrate_month_from_notion())
            mt.assert_not_called()
        with usage._lock:
            usage._state["hydrate_next_at"] = 0.0
        with mock.patch("usage_log.month_total", return_value={"ok": False, "reason": "disabled"}):
            self.assertFalse(usage.hydrate_month_from_notion())
        with usage._lock:
            usage._state["hydrate_next_at"] = 0.0
        with mock.patch("usage_log.month_total", return_value={
            "ok": True, "yen_total": 42.5, "chirp_chars": 100, "gemini_tts_chars": 0,
            "llm_in_tokens": 10, "llm_out_tokens": 5, "paid_llm_calls": 1,
        }):
            self.assertTrue(usage.hydrate_month_from_notion())
            self.assertTrue(usage.paid_budget_ready())
            snap = usage.snapshot()
            self.assertGreaterEqual(snap["paid"]["month_yen_used_estimated"], 0)
            self.assertTrue(usage.can_use_llm(True, "gemini_paid")[0])
            self.assertTrue(usage.can_use_tts(True, "chirp3_hd", 50)[0])


if __name__ == "__main__":
    unittest.main()
