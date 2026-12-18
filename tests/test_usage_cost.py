"""利用料金の実測／推定と線形予測の単体テスト。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import usage_cost as cost  # noqa: E402


class UsageCostMathTests(unittest.TestCase):
    def test_usd_jpy_constant(self):
        self.assertEqual(cost.USD_JPY, 161.87)

    def test_gemini_tts_price_cutover(self):
        self.assertEqual(cost.gemini_tts_usd_per_1m(date(2026, 12, 31)), 9.0)
        self.assertEqual(cost.gemini_tts_usd_per_1m(date(2027, 1, 1)), 18.0)
        self.assertEqual(cost.gemini_tts_input_usd_per_1m(date(2026, 12, 31)), 0.50)
        self.assertEqual(cost.gemini_tts_input_usd_per_1m(date(2027, 1, 1)), 1.00)
        self.assertEqual(cost.gemini_tts_audio_tokens_from_sec(1.0), 25)
        self.assertEqual(cost.gemini_tts_audio_tokens_from_sec(1.01), 26)

    def test_chirp_free_then_bill(self):
        yen0, kind0 = cost.chirp_yen(500_000, month_other_chars=0)
        self.assertEqual(yen0, 0.0)
        self.assertEqual(kind0, "measured")
        yen, kind = cost.chirp_yen(1000, month_other_chars=cost.CHIRP_FREE_MONTHLY_CHARS)
        expected = round((1000 / 1_000_000.0) * 30.0 * 161.87, 2)
        self.assertEqual(yen, expected)
        self.assertEqual(kind, "measured")

    def test_gemini_tts_yen_audio_tokens(self):
        # 音声 1M トークン出力 $9 + 入力 1M $0.50（2026）
        yen, kind = cost.gemini_tts_yen(
            1_000_000, input_tokens=1_000_000, on=date(2026, 12, 1)
        )
        self.assertEqual(kind, "measured")
        self.assertEqual(yen, round((9.0 + 0.50) * 161.87, 2))
        # 秒からトークン（1秒=25）
        yen_sec, _ = cost.gemini_tts_yen(
            audio_sec=2.0, input_tokens=0, on=date(2026, 12, 1)
        )
        self.assertEqual(yen_sec, round((50 / 1_000_000.0) * 9.0 * 161.87, 2))
        # 2027 入力単価 $1
        yen27, _ = cost.gemini_tts_yen(
            0, input_tokens=1_000_000, on=date(2027, 1, 1)
        )
        self.assertEqual(yen27, round(1.0 * 161.87, 2))
        # 予約見積は実測より多め
        at, inn = cost.gemini_tts_reserve_estimate(100)
        self.assertGreaterEqual(at, cost.gemini_tts_audio_tokens_from_sec(1.0))
        self.assertGreaterEqual(inn, 100)

    def test_show_yen_mixed(self):
        d = cost.show_yen(
            paid_llm_calls=2, chirp_chars=0,
            gemini_tts_audio_tokens=1000, gemini_tts_input_tokens=100,
            on=date(2026, 12, 1),
        )
        self.assertEqual(d["llm_kind"], "estimated")
        self.assertEqual(d["gemini_tts_kind"], "measured")
        self.assertEqual(d["kind"], "mixed")
        self.assertGreater(d["total_jpy"], 0)

    def test_unit_costs(self):
        u = cost.unit_costs(yen=100, show_min=10, guest_chars=200, ai_chars=400)
        self.assertEqual(u["yen_per_show_min"], 10.0)
        self.assertEqual(u["yen_per_guest_char"], 0.5)
        self.assertEqual(u["yen_per_ai_char"], 0.25)
        empty = cost.unit_costs(yen=10, show_min=0, guest_chars=0, ai_chars=0)
        self.assertIsNone(empty["yen_per_show_min"])

    def test_linear_fit_and_correlation(self):
        xs = [1.0, 2.0, 3.0, 4.0]
        ys = [2.0, 4.0, 6.0, 8.0]
        fit = cost.linear_fit(xs, ys)
        self.assertIsNotNone(fit)
        a, b = fit
        self.assertAlmostEqual(a, 0.0, places=6)
        self.assertAlmostEqual(b, 2.0, places=6)
        self.assertEqual(cost.correlation(xs, ys), 1.0)
        self.assertIsNone(cost.linear_fit([1.0], [1.0]))
        self.assertIsNone(cost.correlation([1.0, 1.0], [2.0, 3.0]))  # 分散ゼロ

    def test_forecast_weak_under_five_shows(self):
        shows = [
            {"yen": 10, "show_min": 8, "guest_chars": 100, "ai_chars": 200, "avg_ai_reply": 40},
            {"yen": 20, "show_min": 12, "guest_chars": 150, "ai_chars": 300, "avg_ai_reply": 50},
            {"yen": 15, "show_min": 10, "guest_chars": 120, "ai_chars": 250, "avg_ai_reply": 45},
        ]
        f = cost.forecast_from_shows(shows)
        self.assertTrue(f["weak"])
        self.assertEqual(f["shows_used"], 3)
        self.assertIn("弱い", f["weak_note"])
        self.assertEqual(f["target_shows"], 60)
        self.assertEqual(f["target_min_per_show"], 10.0)
        self.assertGreaterEqual(f["month_projection_jpy"], 0)
        self.assertIn("yen_vs_ai_chars", f["correlations"])

    def test_forecast_strong_with_enough_shows(self):
        shows = []
        for i in range(6):
            m = 8 + i
            shows.append({
                "yen": m * 1.5,
                "show_min": float(m),
                "guest_chars": 100 + i * 10,
                "ai_chars": 200 + i * 20,
                "avg_ai_reply": 40 + i,
            })
        f = cost.forecast_from_shows(shows)
        self.assertFalse(f["weak"])
        self.assertEqual(f["shows_used"], 6)
        self.assertEqual(f["model"], "linear_minutes")
        self.assertIsNotNone(f["fit_minutes"])
        # 10分想定の単価 ≈ 15
        self.assertAlmostEqual(f["yen_per_show_at_target"], 15.0, places=1)
        # 予測の天井はアプリ停止予算（APP_MONTHLY_BUDGET_JPY、既定 1200）
        self.assertEqual(f["month_cap_jpy"], float(cost.MONTHLY_CAP_JPY))
        self.assertEqual(f["month_cap_jpy"], 1200.0)

    def test_per_ai_table(self):
        shows = [
            {
                "llm_provider": "gemini_paid", "yen": 12, "paid_llm_calls": 3,
                "llm_in_tokens": 100, "llm_out_tokens": 50, "thoughts_tokens": 10,
                "chirp_chars": 0, "gemini_tts_chars": 500, "stt_sec": 30,
                "show_min": 10, "guest_chars": 80, "ai_chars": 200,
            },
            {
                "conversation_ai": "groq / qwen", "yen": 5, "paid_llm_calls": 0,
                "llm_in_tokens": 0, "llm_out_tokens": 0, "thoughts_tokens": 0,
                "chirp_chars": 2000, "gemini_tts_chars": 0, "stt_sec": 0,
                "show_min": 5, "guest_chars": 40, "ai_chars": 100,
            },
        ]
        table = cost.per_ai_table(shows)
        self.assertEqual(len(table), 2)
        top = table[0]
        self.assertEqual(top["provider"], "gemini_paid")
        self.assertEqual(top["llm_tokens_kind"], "measured")
        self.assertEqual(top["tts_chars_kind"], "measured")
        self.assertIn("unit_costs", top)


if __name__ == "__main__":
    unittest.main()
