"""P0/P1: キー分離・Notion予算・429/5xx・自己主張/訂正/課金漏れ（全キー unset・モックのみ）。"""
from __future__ import annotations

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
import usage_cost as cost  # noqa: E402
import usage_log  # noqa: E402
from freetalk.session import FreeTalkSession  # noqa: E402


def _topic():
    return topics.load_snapshot()["topics"][0]


def _gemini_ok(text: str, *, tin: int = 10, tout: int = 5):
    raw = json.dumps({
        "candidates": [{"content": {"parts": [{"text": text}]}}],
        "usageMetadata": {
            "promptTokenCount": tin,
            "candidatesTokenCount": tout,
        },
    }).encode()
    return 200, {}, raw


class LiveToDevSwitchRejectTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        usage_log.reset_for_tests()

    def test_live_session_rejects_paid_false_switch(self):
        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "paid-key",
            "GEMINI_API_KEY": "free-key",
        }, clear=False):
            s = FreeTalkSession(
                _topic(), llm="mock", cost_mode="gachi",
                llm_free="gemini", llm_paid="gemini_paid", lottery=False,
            )
            s.session_id = "live-sid"
            s.start()
            s.turns.append({"role": "listener", "text": "こんにちは"})
            self.assertEqual(s.key_lane, "live")
            with self.assertRaises(ValueError) as cm:
                s.set_cost_mode("free")
            self.assertIn("無料に切り替えられません", str(cm.exception))
            self.assertEqual(s.key_lane, "live")
            # 履歴が残ったまま dev に落ちていない
            self.assertNotEqual(s._llm_name, "gemini")


class TranslateTopicKeyLaneTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        usage_log.reset_for_tests()

    def test_live_en_translate_uses_paid_and_meters(self):
        calls = {"n": 0, "urls": []}

        def http(method, url, headers, body, timeout):
            calls["n"] += 1
            calls["urls"].append(url)
            return _gemini_ok("Late Bus Songs", tin=40, tout=8)

        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "paid-key",
            "GEMINI_API_KEY": "free-key",
            usage_log.TOKEN_ENV: "t",
            usage_log.DB_ENV: "c" * 32,
        }, clear=False):
            usage_log.reset_for_tests()
            s = FreeTalkSession(
                _topic(), lang="en", llm="gemini_paid", cost_mode="gachi",
                llm_free="gemini", llm_paid="gemini_paid", http=http, lottery=False,
            )
            s.session_id = "tr-live"
            usage_log.bind_session("tr-live", scene="gachi", lang="en", llm="gemini_paid")
            out = s._translate_topic_title("部活帰りのウォークマン", "en")
            self.assertEqual(out, "Late Bus Songs")
            self.assertEqual(calls["n"], 1)
            # 有料エンドポイント（キーはクエリ/ヘッダ。URL に generateContent）
            self.assertTrue(any("generateContent" in u for u in calls["urls"]))
            snap = usage.snapshot()
            self.assertGreaterEqual(snap["paid"]["month_llm_in_tokens"], 40)
            acc = usage_log.get_or_create("tr-live")
            self.assertEqual(acc.paid_llm_calls, 1)
            self.assertEqual(acc.free_llm_calls, 0)
            self.assertGreaterEqual(acc.paid_llm_in_tokens, 40)


class NotionBudgetRoundTripTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        usage_log.reset_for_tests()

    def _seed_show(self, sid: str, *, paid: bool, calls: int = 30, tin: int = 5800, tout: int = 120):
        usage_log.bind_session(
            sid, scene="gachi" if paid else "practice", lang="ja",
            llm="gemini_paid" if paid else "gemini",
        )
        for _ in range(calls):
            usage_log.note_llm(
                sid, paid=paid,
                provider="gemini_paid" if paid else "gemini",
                tin=tin, candidates=tout, thoughts=0, model="x",
            )

    def test_paid_show_save_equals_restore_not_24(self):
        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "t", usage_log.DB_ENV: "d" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            self._seed_show("paid1", paid=True)
            acc = usage_log.get_or_create("paid1")
            saved = acc.estimate_jpy()
            # 旧 ¥0.8×30=24 ではない
            self.assertNotAlmostEqual(saved, 24.0, places=1)
            expected = round(cost.show_yen(
                llm_in_tokens=30 * 5800, llm_out_tokens=30 * 120,
                llm_provider="gemini_paid",
            )["total_jpy"], 1)
            self.assertAlmostEqual(saved, expected, places=1)
            self.assertAlmostEqual(saved, 9.9, places=1)
            row = acc.to_row(usage_log.KIND_END)
            restored = usage_log.yen_from_paid_row(row)
            self.assertEqual(restored, saved)

    def test_free_show_yen_zero_not_in_paid_budget(self):
        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "t", usage_log.DB_ENV: "d" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            self._seed_show("free1", paid=False)
            acc = usage_log.get_or_create("free1")
            self.assertEqual(acc.estimate_jpy(), 0.0)
            self.assertEqual(acc.free_llm_in_tokens, 30 * 5800)
            self.assertEqual(acc.paid_llm_in_tokens, 0)
            row = acc.to_row(usage_log.KIND_END)
            self.assertEqual(row["estimated_jpy"], 0.0)
            self.assertEqual(row["llm_in_tokens"], 0)  # 予算用は有料のみ
            tot = usage_log.month_total_from_rows([row])
            self.assertEqual(tot["yen_total"], 0.0)
            self.assertEqual(tot["llm_in_tokens"], 0)

    def test_fifty_paid_shows_under_1200(self):
        rows = []
        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "t", usage_log.DB_ENV: "d" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            for i in range(50):
                sid = f"p{i}"
                self._seed_show(sid, paid=True)
                rows.append(usage_log.get_or_create(sid).to_row(usage_log.KIND_END))
            tot = usage_log.month_total_from_rows(rows)
            self.assertLess(tot["yen_total"], 1200)
            self.assertAlmostEqual(tot["yen_total"], 9.9 * 50, places=0)
            # hydrate しても月予算で誤停止しない
            usage.reset_for_tests()
            with usage._lock:
                usage._state["hydrated"] = False
            with mock.patch.object(usage_log, "month_total", return_value=tot):
                self.assertTrue(usage.hydrate_month_from_notion(force=True))
            ok, reason = usage.can_use_llm(True, "gemini_paid")
            self.assertTrue(ok, reason)
            yen = usage.snapshot()["paid"]["month_yen_used_estimated"]
            self.assertLess(yen, 1200)


class Live429CooldownTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_live_429_waits_not_exhaust_day(self):
        n = {"i": 0}

        def http(method, url, headers, body, timeout):
            n["i"] += 1
            if n["i"] == 1:
                return 429, {}, b'{"error":{"message":"rate"}}'
            return _gemini_ok(
                json.dumps({
                    "text": "いま、どんな感じですか？",
                    "phase": "react", "invite": True, "lang": "ja",
                    "summary_update": "x",
                }, ensure_ascii=False),
            )

        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "paid-key",
            "GEMINI_API_KEY": "free-key",
        }, clear=False):
            s = FreeTalkSession(
                _topic(), lang="ja", llm="gemini_paid", cost_mode="gachi",
                llm_free="gemini", llm_paid="gemini_paid", http=http, lottery=False,
            )
            s.session_id = "r429"
            s.start()
            chunk, ai = s._generate("react", "none")
            self.assertEqual(ai.get("state"), "llm_retry")
            self.assertEqual(ai.get("reason"), "rate_limit")
            self.assertFalse(s.wrap_requested)
            self.assertFalse(usage.is_exhausted("gemini_paid"))
            # 新規番組も継続可能
            s2 = FreeTalkSession(
                _topic(), lang="ja", llm="gemini_paid", cost_mode="gachi",
                llm_free="gemini", llm_paid="gemini_paid", http=http, lottery=False,
            )
            s2._apply_llm_mode()
            self.assertEqual(s2._llm_name, "gemini_paid")
            ok, _ = usage.can_use_llm(True, "gemini_paid")
            self.assertTrue(ok)


class ServerRetry402AndNoteTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        usage_log.reset_for_tests()

    def test_5xx_then_402_soft_closes(self):
        n = {"i": 0}

        def http(method, url, headers, body, timeout):
            n["i"] += 1
            if n["i"] == 1:
                return 503, {}, b'{"error":{"message":"busy"}}'
            return 402, {}, b'{"error":{"message":"Payment Required","status":"RESOURCE_EXHAUSTED"}}'

        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "paid-key",
        }, clear=False):
            s = FreeTalkSession(
                _topic(), lang="ja", llm="gemini_paid", cost_mode="gachi",
                llm_paid="gemini_paid", http=http, lottery=False,
            )
            chunk, ai = s._generate("react", "none")
            self.assertEqual(ai.get("reason"), "resource_exhausted")
            self.assertTrue(s.wrap_requested)
            self.assertEqual(chunk.get("phase"), "closing")

    def test_5xx_then_200_notes_usage_log(self):
        n = {"i": 0}

        def http(method, url, headers, body, timeout):
            n["i"] += 1
            if n["i"] == 1:
                return 503, {}, b'{"error":{"message":"busy"}}'
            return _gemini_ok(
                json.dumps({
                    "text": "続きを聞かせてください。",
                    "phase": "react", "invite": True, "lang": "ja",
                    "summary_update": "ok",
                }, ensure_ascii=False),
                tin=33, tout=11,
            )

        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "paid-key",
            usage_log.TOKEN_ENV: "t",
            usage_log.DB_ENV: "e" * 32,
        }, clear=False):
            usage_log.reset_for_tests()
            s = FreeTalkSession(
                _topic(), lang="ja", llm="gemini_paid", cost_mode="gachi",
                llm_paid="gemini_paid", http=http, lottery=False,
            )
            s.session_id = "retry-ok"
            usage_log.bind_session("retry-ok", scene="gachi", lang="ja", llm="gemini_paid")
            chunk, ai = s._generate("react", "none")
            self.assertEqual(ai.get("state"), "ok")
            self.assertTrue(ai.get("retried"))
            acc = usage_log.get_or_create("retry-ok")
            self.assertGreaterEqual(acc.paid_llm_calls, 1)
            self.assertGreaterEqual(acc.paid_llm_in_tokens, 33)


class P1HostClaimAndCorrectionTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_host_claim_guard_on_ok_llm(self):
        s = FreeTalkSession(_topic(), lang="en", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "How about you?"})
        s.last_ai = {"state": "ok", "provider": "mock"}
        pack = s._emit_host(
            "I love coffee. How about you?",
            phase="react", invite=True, from_llm=True,
        )
        text = pack.get("text") or ""
        self.assertIn("don't have", text.lower())
        self.assertNotIn("I love coffee", text)

    def test_two_corrections_keep_pairs(self):
        s = FreeTalkSession(_topic(), lang="ja", llm="mock", lottery=False, cost_mode="free")
        s._note_guest_corrections("火の音じゃなくて氷の音")
        s._note_guest_corrections("石団じゃなくて石段")
        self.assertEqual(s._stt_corrections.get("火の音"), "氷の音")
        self.assertEqual(s._stt_corrections.get("石団"), "石段")
        s.turns.append({"role": "listener", "text": "氷の音と石段が好き"})
        out, over = s._constrain_stt_premise("火の音がいいですよね。石団はどうですか？")
        self.assertTrue(over)
        self.assertIn("氷の音", out)
        self.assertIn("石段", out)
        self.assertNotIn("火の音", out)
        self.assertNotIn("石団", out)


class P1MeteredNameAndR15Tests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        usage_log.reset_for_tests()

    def test_llm_extract_guest_name_meters(self):
        def http(method, url, headers, body, timeout):
            return _gemini_ok("Yuki", tin=20, tout=2)

        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "paid-key",
            usage_log.TOKEN_ENV: "t",
            usage_log.DB_ENV: "f" * 32,
        }, clear=False):
            usage_log.reset_for_tests()
            s = FreeTalkSession(
                _topic(), lang="en", llm="gemini_paid", cost_mode="gachi",
                llm_paid="gemini_paid", http=http, lottery=False,
            )
            s.session_id = "name-m"
            usage_log.bind_session("name-m", scene="gachi", lang="en", llm="gemini_paid")
            got = s._llm_extract_guest_name("I'm Yuki")
            self.assertEqual(got, "Yuki")
            snap = usage.snapshot()
            self.assertGreaterEqual(snap["paid"]["month_llm_in_tokens"], 20)
            acc = usage_log.get_or_create("name-m")
            self.assertEqual(acc.paid_llm_calls, 1)

    def test_r15_regen_meters_second_call(self):
        with mock.patch.dict("os.environ", {
            "GEMINI_PAID_API_KEY": "paid-key",
            usage_log.TOKEN_ENV: "t",
            usage_log.DB_ENV: "g" * 32,
        }, clear=False):
            usage_log.reset_for_tests()
            s = FreeTalkSession(
                _topic(), lang="en", llm="gemini_paid", cost_mode="gachi",
                llm_paid="gemini_paid", lottery=False,
            )
            s.session_id = "r15m"
            s._llm_name = "gemini_paid"
            s._llm_is_paid = True
            usage_log.bind_session("r15m", scene="gachi", lang="en", llm="gemini_paid")
            clean = {
                "text": json.dumps({
                    "text": "What else comes to mind?",
                    "phase": "react", "invite": True, "lang": "en", "summary_update": "ok",
                }, ensure_ascii=False),
                "tin": 50, "tout": 10, "candidates_tokens": 10, "model": "m", "latency_ms": 1,
            }

            def fake_request(user, phase):
                self.assertIn("lang_lock_retry", user)
                return clean, {}

            chunk = {
                "text": "Thanks ティーテンダー",
                "phase": "react", "invite": True, "lang": "en", "summary_update": "x",
            }
            with mock.patch.object(s, "_request_chunk", side_effect=fake_request):
                out, extra = s._guard_japanese_leak_in_chunk(
                    chunk, user="{}", phase="react", style_info={}, label_base="x",
                )
            self.assertEqual(extra.get("lang_leak_action"), "regenerated")
            self.assertFalse(s.contains_japanese_kana(out["text"]))
            acc = usage_log.get_or_create("r15m")
            self.assertGreaterEqual(acc.paid_llm_calls, 1)
            self.assertGreaterEqual(acc.paid_llm_in_tokens, 50)
            snap = usage.snapshot()
            self.assertGreaterEqual(snap["paid"]["month_llm_in_tokens"], 50)


class FlushWriteHealthTests(unittest.TestCase):
    def test_flush_failure_recorded(self):
        usage_log.reset_for_tests()
        with mock.patch.dict(
            "os.environ",
            {usage_log.TOKEN_ENV: "t", usage_log.DB_ENV: "h" * 32},
            clear=False,
        ):
            usage_log.reset_for_tests()
            usage_log.bind_session("wh1", scene="daily", lang="ja", llm="gemini")
            with mock.patch.object(usage_log, "create_page_sync", side_effect=RuntimeError("boom")):
                usage_log.flush_async("wh1", usage_log.KIND_END)
                # スレッド完了待ち
                import time
                for _ in range(50):
                    h = usage_log.write_health()
                    if h["consecutive_failures"] >= 1:
                        break
                    time.sleep(0.02)
            h = usage_log.write_health()
            self.assertGreaterEqual(h["consecutive_failures"], 1)
            self.assertIn("boom", h["last_error"])


if __name__ == "__main__":
    unittest.main()
