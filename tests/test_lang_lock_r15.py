"""R15: en/ko 番組で日本語（かな）が漏れないこと。モックのみ。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import llm_provider  # noqa: E402
import usage  # noqa: E402
from freetalk import FreeTalkSession  # noqa: E402
from freetalk.prompts import SYSTEM_PROMPT  # noqa: E402

SONG = {
    "id": "t_song",
    "title": "応援ソング",
    "summary": "部活の応援",
    "viewpoints": [], "questions": [], "tags": [], "neta": [],
    "source": "notion",
}


class JapaneseKanaDetectTests(unittest.TestCase):
    def test_detects_hiragana_katakana(self):
        self.assertTrue(FreeTalkSession.contains_japanese_kana("ティーテンダーでお話しできて"))
        self.assertTrue(FreeTalkSession.contains_japanese_kana("またいつでもお越しください"))
        self.assertTrue(FreeTalkSession.contains_japanese_kana("hello かな mix"))
        self.assertFalse(FreeTalkSession.contains_japanese_kana("Thanks for listening on Tea Tender."))
        self.assertFalse(FreeTalkSession.contains_japanese_kana("티텐더와 함께해서 좋았어요."))
        self.assertFalse(FreeTalkSession.contains_japanese_kana(""))

    def test_prompt_locks_en_ko_from_japanese_show_name(self):
        self.assertIn("ZERO Japanese", SYSTEM_PROMPT)
        self.assertIn("never ティーテンダー", SYSTEM_PROMPT)
        self.assertIn("closing turns", SYSTEM_PROMPT.lower())


class ClosingLangLockTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_en_closing_with_japanese_falls_back(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "Alex", ack="yes")
        s.turns.append({"role": "listener", "text": "I listened on the way home"})
        s.opening_stage = "done"
        s.wrap_requested = True
        leaked = "ティーテンダーでお話しできてよかったです。 またいつでもお越しください。"
        verified, ok = s._verify_or_replace_closing(leaked, allow_template=False)
        self.assertFalse(ok)
        pack = s._emit_host(
            leaked, phase="closing", invite=False, from_llm=True, reason="ok",
        )
        text = pack.get("text") or ""
        self.assertFalse(s.contains_japanese_kana(text), text)
        self.assertNotIn("ティーテンダー", text)

    def test_ko_closing_with_japanese_falls_back(self):
        s = FreeTalkSession(SONG, lang="ko", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "서연", ack="네")
        s.turns.append({"role": "listener", "text": "퇴근길에 들었어요"})
        s.opening_stage = "done"
        leaked = "티텐더… ティーテンダーでお話しできてよかったです。"
        pack = s._emit_host(
            leaked, phase="closing", invite=False, from_llm=True, reason="ok",
        )
        text = pack.get("text") or ""
        self.assertFalse(s.contains_japanese_kana(text), text)
        self.assertNotIn("ティーテンダー", text)
        # 純韓国語の中立締め
        self.assertRegex(text, r"[가-힣]")

    def test_soft_closing_skips_japanese_crumb_in_en(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.guest_name = "Alex"
        s.turns.append({"role": "listener", "text": "ウォークマンで聴いてた"})
        out = s._soft_closing()
        self.assertFalse(s.contains_japanese_kana(out), out)


class NormalTurnLangLockTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_guard_falls_back_when_regen_budget_used(self):
        s = FreeTalkSession(SONG, lang="en", llm="gemini", lottery=False, cost_mode="free")
        s.llm_regen = 1  # すでに1回使済み → フォールバック
        chunk = {
            "text": "ティーテンダー time was fun. What do you think?",
            "phase": "react", "invite": True, "summary_update": "x",
        }
        out, extra = s._guard_japanese_leak_in_chunk(
            chunk, user="{}", phase="react", style_info={}, label_base="Gemini",
        )
        self.assertEqual(extra.get("lang_leak_action"), "fallback")
        self.assertFalse(s.contains_japanese_kana(out["text"]), out["text"])
        self.assertTrue(out.get("invite"))

    def test_guard_regenerates_once_when_budget_free(self):
        s = FreeTalkSession(SONG, lang="ko", llm="gemini", lottery=False, cost_mode="free")
        s._client = type("C", (), {"key_present": True, "name": "gemini"})()
        s._llm_name = "gemini"
        s.llm_regen = 0
        clean = {
            "text": json.dumps({
                "text": "오늘 이야기 나눠서 좋았어요. 또 뭐가 떠올라요?",
                "phase": "react", "invite": True, "lang": "ko", "summary_update": "ok",
            }, ensure_ascii=False),
            "tin": 1, "tout": 1, "model": "m", "latency_ms": 1,
        }

        def fake_request(user, phase):
            self.assertIn("lang_lock_retry", user)
            return clean, {}

        chunk = {
            "text": "ティーテンダーでお話しできてよかったです. 또 만나요?",
            "phase": "react", "invite": True, "summary_update": "x",
        }
        with mock.patch.object(s, "_request_chunk", side_effect=fake_request):
            out, extra = s._guard_japanese_leak_in_chunk(
                chunk, user="{}", phase="react", style_info={}, label_base="Gemini",
            )
        self.assertEqual(extra.get("lang_leak_action"), "regenerated")
        self.assertEqual(s.llm_regen, 1)
        self.assertFalse(s.contains_japanese_kana(out["text"]), out["text"])

    def test_closing_guard_does_not_regen_inside_generate_helper(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        chunk = {
            "text": "ティーテンダーでお話しできてよかったです。",
            "phase": "closing", "invite": False, "summary_update": "c",
        }
        out, extra = s._guard_japanese_leak_in_chunk(
            chunk, user="{}", phase="closing", style_info={}, label_base="x",
        )
        self.assertEqual(extra.get("lang_leak_action"), "closing_fallback")
        # closing は呼び出し側で置換するため、ここでは原文のまま
        self.assertTrue(s.contains_japanese_kana(out["text"]))


class LlmRetryRateLimitIntegration(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_rate_limit_dev_keeps_awaiting_and_rotates(self):
        def http(method, url, headers, body, timeout):
            return 429, {}, b'{"error":{"message":"quota"}}'

        with mock.patch.dict("os.environ", {
            "GEMINI_API_KEY": "free-key",
            "GEMINI_PAID_API_KEY": "",
        }, clear=False):
            s = FreeTalkSession(
                SONG, lang="en", llm="gemini", cost_mode="free",
                llm_free="gemini", llm_paid="gemini_paid", http=http, lottery=False,
            )
            s.start()
            from tests.freetalk_helpers import give_name
            give_name(s, "Alex", ack="yes")
            chunk1, ai1 = s._generate(phase="react", wrap_mode="none")
            self.assertEqual(ai1.get("state"), "llm_retry")
            pack_a = s._emit_host(
                chunk1["text"], phase=chunk1["phase"], invite=bool(chunk1.get("invite")),
                from_llm=False, reason="rate_limit",
            )
            self.assertTrue(pack_a.get("awaiting_guest"))
            line_a = pack_a.get("text") or ""
            # クールダウン中の2回目も待ち（exhausted でも cooldown / wait 経路）
            chunk2, ai2 = s._generate(phase="react", wrap_mode="none")
            self.assertIn(ai2.get("state"), ("llm_retry", "fallback"))
            pack_b = s._emit_host(
                chunk2["text"], phase=chunk2.get("phase") or "develop",
                invite=bool(chunk2.get("invite")),
                from_llm=False, reason=ai2.get("reason") or "rate_limit",
            )
            # 2回目が締めに落ちた場合でも awaiting は False でよいが、待ちなら True
            if ai2.get("state") == "llm_retry":
                self.assertTrue(pack_b.get("awaiting_guest"))
                line_b = pack_b.get("text") or ""
                self.assertNotEqual(line_a, line_b)
                self.assertFalse(FreeTalkSession.contains_japanese_kana(line_b))
            self.assertFalse(FreeTalkSession.contains_japanese_kana(line_a))


if __name__ == "__main__":
    unittest.main()
