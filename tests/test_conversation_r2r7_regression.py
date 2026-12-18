"""Rounds 2–7 regression pins for FreeTalk conversation guards.

Later edits must not silently undo:
- echo「か」choice protection
- no invented preferences on negation
- misheard word only in confirming question
- corrected word not re-confirmed
- genuine repeated short answer kept
- closing quote not a backchannel/fragment
- no unbalanced brackets
- R10 short_only vs template counting
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk import FreeTalkSession  # noqa: E402
from speech.echo import (  # noqa: E402
    extract_choice_options,
    is_echo,
    is_protected_choice_answer,
)


SONG = {
    "id": "t_r2r7",
    "title": "思春期の歌は、20代後半からの方が響く",
    "summary": "",
    "viewpoints": [], "questions": [], "tags": [], "neta": [],
    "source": "notion",
}


class EchoKaChoiceProtectionTests(unittest.TestCase):
    """R2/R3: 文中の「か」を二択と誤認せず、本物の選択肢答えは守る。"""

    def test_trailing_ka_in_host_question_not_fake_choice(self):
        host = "ゆうさん。きょうの話は、思春期の歌。学生のころよく聴いてた曲、ありますか？"
        self.assertEqual(extract_choice_options(host), [])
        leak = "ゆうさん。 きょうの話は"
        self.assertTrue(is_echo(leak, host, [host]))
        self.assertFalse(is_protected_choice_answer(leak, [host]))

    def test_real_two_choice_ka_options_and_guest_answer_kept(self):
        host = "同じ気持ち、それとも別の感じ？"
        self.assertTrue(is_protected_choice_answer("別の感じかな", [host]))
        self.assertFalse(is_echo("別の感じかな", host, [host]))
        host2 = "朝がいいですか、それとも夜がいいですか？"
        opts = extract_choice_options(host2)
        self.assertTrue(any("朝" in o for o in opts))
        self.assertTrue(any("夜" in o for o in opts))


class NoInventedPreferenceTests(unittest.TestCase):
    """R3/R4: 否定・短答だけのとき好みや場面を創作しない。"""

    def test_negation_only_closing_drops_invented_named_claim(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "特にない"})
        s.turns.append({"role": "listener", "text": "思い浮かばないです"})
        self.assertTrue(s._guest_only_short_or_negation())
        out, ok = s._verify_or_replace_closing(
            "「ウォークマン」の話、ありがとう。きょうはここまで。"
        )
        self.assertTrue(ok)
        self.assertNotIn("ウォークマン", out)
        self.assertIn("お時間", out)

    def test_closing_rejects_ungrounded_proper_noun(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "部活の帰りに聴いてた"})
        self.assertTrue(
            s._closing_invents_ungrounded_facts(
                "「カフェラテ」の話、印象的でした。きょうはここまで。"
            )
        )


class MisheardWordConfirmOnlyTests(unittest.TestCase):
    """R4/R5: 誤認識語は確認質問にだけ出し、訂正後は再確認しない。"""

    def test_misheard_keeps_llm_question_without_template(self):
        """R10: 誤認識でも LLM の問いは定型で置き換えない。"""
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.opening_stage = "done"
        s.turns.append({"role": "listener", "text": "頭部の音がしてるよ"})
        llm_line = "頭部の音、落ち着きますよね。どんな感じですか？"
        chunk = {
            "text": llm_line,
            "phase": "react", "invite": True, "unclear_word": "頭部",
            "summary_update": "", "sfx": "none", "sfx_reason": "",
        }
        out, extra = s._apply_unclear_word_gate(
            chunk, user="{}", phase="react", style_info={},
            label_base="x", res={}, paid=False,
        )
        self.assertNotIn("state", extra)
        self.assertEqual(out["text"], llm_line)
        self.assertIn("落ち着きますよね", out["text"])

    def test_confirmed_word_never_reconfirmed(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s._stt_confirmed_terms = ["ストーブ"]
        chunk = {
            "text": "いま『ストーブ』って聞こえたんですが、合ってますか？",
            "phase": "react", "invite": True, "unclear_word": "ストーブ",
            "summary_update": "", "sfx": "none", "sfx_reason": "",
        }
        out, _ = s._apply_unclear_word_gate(
            chunk, user="{}", phase="react", style_info={},
            label_base="x", res={}, paid=False,
        )
        self.assertIsNone(out.get("unclear_word"))
        self.assertIsNone(s._stt_pending_confirm)

    def test_correction_swaps_rejected_without_desune_reconfirm(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.opening_stage = "done"
        s._stt_pending_confirm = "頭部"
        s.turns.append({"role": "listener", "text": "ストーブの音だよ"})
        s._note_guest_corrections("ストーブの音だよ")
        out, over = s._constrain_stt_premise("頭部の話、続きを聞かせてください。")
        self.assertTrue(over)
        self.assertIn("ストーブ", out)
        self.assertNotIn("頭部の話", out)
        self.assertNotRegex(out, r"ストーブ、ですね")


class GenuineShortAnswerKeptTests(unittest.TestCase):
    """R3/R5: ホスト語の繰り返しでも本物の短答は echo 扱いしない。"""

    def test_short_answers_not_echo(self):
        host = "学生のころよく聴いてた曲、ありますか？"
        for g in ("あります", "あるよ", "同じ", "別", "yes", "same"):
            self.assertFalse(is_echo(g, host, [host]), g)


class ClosingQuoteNotBackchannelTests(unittest.TestCase):
    """R5/R6: 締めの引用はあいづち・断片ではなく中身のあるゲスト発話。"""

    def test_crumb_skips_backchannel_and_short_replies(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "あります"})
        s.turns.append({"role": "listener", "text": "同じ"})
        s.turns.append({"role": "listener", "text": "部活の帰りにウォークマンで聴いてた"})
        crumb = s._best_guest_crumb()
        self.assertEqual(crumb, "部活の帰りにウォークマンで聴いてた")
        self.assertNotIn("あります", s._soft_closing())

    def test_only_backchannels_no_quote_brackets(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "はい"})
        s.turns.append({"role": "listener", "text": "yeah"})
        text = s._soft_closing()
        self.assertNotIn("「", text)
        self.assertIn("お時間", text)


class UnbalancedBracketTests(unittest.TestCase):
    """R6: 鉤括弧の不均衡をホスト発話から落とす。"""

    def test_unbalanced_quote_trimmed(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        bad = "さっきの「、あと別の角度はありますか？"
        out = s._sanitize_speech_brackets(bad)
        self.assertNotIn("「、", out)
        self.assertEqual(out.count("「"), out.count("」"))

    def test_second_question_cut_keeps_balance(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        raw = "短い反応です。何を話すの？ もう一つは何ですか？"
        out = s._strip_extra_questions(raw)
        self.assertEqual(out.count("？"), 1)
        self.assertEqual(out.count("「"), out.count("」"))


class R10CountingTests(unittest.TestCase):
    """R6: closing_short_only は R10 合格、closing_template は不合格として数える。"""

    def test_runner_r10_short_only_vs_template(self):
        sys.path.insert(0, str(ROOT / "tools" / "chat_e2e"))
        import chat_e2e as e2e  # noqa: E402

        base = {
            "kind": "guest_text", "guest": "x", "host": "hello?", "phase": "react",
            "invite": True, "awaiting": True, "keep_waiting": False,
            "echo_ignored": False, "done": False, "ai_reason": "",
            "guest_name": "a", "opening_stage": "done", "ms": 10,
            "llm_calls_this_request": 1, "prefetch_ready": False, "topic": "t",
            "expect": None,
        }
        ok_rows = [{
            **base, "ai_state": "closing_short_only", "kind": "silence",
            "host": "きょうはお時間をいただき、ありがとう。", "phase": "closing",
            "llm_calls_this_request": 0,
        }]
        fail_rows = [{
            **base, "ai_state": "closing_template", "kind": "silence",
            "host": "きょうはお時間をいただき、ありがとう。", "phase": "closing",
            "llm_calls_this_request": 0,
        }]
        sc = {"lang": "ja", "steps": [{"wrap": True}]}
        ok = e2e.auto_checks(ok_rows, sc)
        bad = e2e.auto_checks(fail_rows, sc)
        self.assertTrue(ok["R10_no_mock_fallback"])
        self.assertEqual(ok["_R10_short_only_closing_count"], 1)
        self.assertEqual(ok["_R10_template_fallback_count"], 0)
        self.assertFalse(bad["R10_no_mock_fallback"])
        self.assertEqual(bad["_R10_template_fallback_count"], 1)

    def test_session_short_negation_closing_is_short_only(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどり")
        s.next_chunk(listener="特にないかな")
        s.request_wrap()
        before = s.calls
        pack = s.next_chunk(silence=True)
        self.assertEqual(pack.get("phase"), "closing")
        self.assertEqual(s.calls, before)
        self.assertEqual((pack.get("ai") or {}).get("state"), "closing_short_only")


class ShowNameClosingAllowlistTests(unittest.TestCase):
    """R7/R9: 番組名・話題題・ゲスト名を含む普通の締めは創作不合格にしない。"""

    TOPIC = {
        "id": "t_show",
        "title": "机のマグカップに刺さった鉛筆",
        "summary": "",
        "viewpoints": [], "questions": [], "tags": [], "neta": [],
        "source": "notion",
    }

    def test_show_topic_guest_names_allowed_in_closing(self):
        s = FreeTalkSession(self.TOPIC, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.guest_name = "みどり"
        s.turns.append({"role": "listener", "text": "部活の帰りに聴いてた"})
        for line in (
            "ティーテンダーの時間、ありがとう。きょうはここまで。",
            "Tea Tender、きょうもありがとう。",
            "きょうの話題「机のマグカップに刺さった鉛筆」を聞けてよかったです。",
            "みどりさん、きょうはありがとう。ここまで。",
        ):
            self.assertFalse(s._closing_invents_ungrounded_facts(line), line)

        s_en = FreeTalkSession(self.TOPIC, lang="en", llm="mock", lottery=False, cost_mode="free")
        s_en.guest_name = "Midori"
        s_en.turns.append({"role": "listener", "text": "I listen on the ride home"})
        self.assertFalse(s_en._closing_invents_ungrounded_facts(
            "Thanks for being here on Tea Tender today."
        ))
        self.assertFalse(s_en._closing_invents_ungrounded_facts(
            "Thanks for Midori's time today. Bye for now."
        ))


class SubstringNameKeepTests(unittest.TestCase):
    """R7/R9: 場所/時間語の部分一致で名前を落とさない。"""

    def test_names_with_place_time_chars_kept(self):
        from freetalk import lottery_topics
        for raw, lang in (
            ("山本", "ja"), ("海斗", "ja"), ("朝倉", "ja"), ("夜叉", "ja"), ("家康", "ja"),
            ("Parker", "en"), ("Nightingale", "en"),
            ("산", "ko"), ("준", "ko"),
        ):
            self.assertEqual(lottery_topics.extract_guest_name(raw, lang), raw, raw)

    def test_whole_place_time_still_rejected(self):
        from freetalk import lottery_topics
        for raw, lang in (
            ("山", "ja"), ("海", "ja"), ("朝", "ja"), ("家", "ja"), ("うち", "ja"),
            ("park", "en"), ("home", "en"), ("night", "en"),
            ("집", "ko"), ("밤", "ko"), ("집이요", "ko"),
        ):
            self.assertIsNone(lottery_topics.extract_guest_name(raw, lang), raw)


class OkLlmNotReplacedByTemplateTests(unittest.TestCase):
    """R10: ok LLM は unclear 定型で消さない。否定・繰り返しネットは維持。"""

    def test_ok_open_either_or_kept_and_state_ok(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "特にない"})
        s.last_ai = {"state": "ok", "provider": "gemini", "calls": 1, "max_calls": 30}
        llm_line = "近いものか、まだ特にないままか、どちらですか？"
        pack = s._emit_host(
            llm_line, phase="react", invite=True, from_llm=True,
            reason="", summary_update="",
        )
        self.assertEqual(pack.get("text"), llm_line)
        self.assertEqual((pack.get("ai") or {}).get("state"), "ok")

    def test_ok_still_applies_negation_constraint(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "特にない"})
        s.last_ai = {"state": "ok", "provider": "gemini", "calls": 1, "max_calls": 30}
        # 否定後の決めつけ型は開いた二択へ（ok でもネット維持）
        bad = "やっぱり部活のほうが残りやすいですか？"
        pack = s._emit_host(
            bad, phase="react", invite=True, from_llm=True,
            reason="", summary_update="",
        )
        self.assertNotEqual(pack.get("text"), bad)
        self.assertIn("どちらですか", pack.get("text") or "")
        self.assertEqual((pack.get("ai") or {}).get("state"), "ok")


class EchoFragmentNoLlmTests(unittest.TestCase):
    """R9: ホスト断片のエコーは LLM を呼ばない。"""

    def test_host_fragment_echo_ignored_zero_calls(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどり")
        host = (s.turns[-1].get("text") if s.turns else "") or ""
        # ホスト文の前方断片
        frag = host[:12] if len(host) >= 12 else host
        if len(frag) < 6:
            self.skipTest("host too short for fragment test")
        before = s.calls
        pack = s.next_chunk(listener=frag)
        self.assertTrue(pack.get("echo_ignored"))
        self.assertEqual(s.calls, before)


if __name__ == "__main__":
    unittest.main()
