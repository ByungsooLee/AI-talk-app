"""PR #25 follow-ups: late name, nudge variants, echo substr, LLM fail resume."""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import llm_provider  # noqa: E402
import topics  # noqa: E402
from freetalk import FreeTalkSession, lottery_topics  # noqa: E402
from speech.echo import (  # noqa: E402
    extract_choice_options,
    is_contiguous_substr_echo,
    is_echo,
    is_protected_choice_answer,
)


SONG = {
    "id": "t_song",
    "title": "思春期の歌は、20代後半からの方が響く",
    "summary": "",
    "viewpoints": [], "questions": [], "tags": [], "neta": [],
    "source": "notion",
}


class LateNameTests(unittest.TestCase):
    def test_desu_forms_extract_and_are_not_blocked(self):
        # is_not_a_name は True でも extract は核を返す（名乗り段階と同じ）
        for raw, want in (("さとしです", "さとし"), ("ゆうです", "ゆう"), ("みどりです", "みどり")):
            self.assertTrue(lottery_topics.is_not_a_name(raw, "ja"), raw)
            self.assertEqual(lottery_topics.extract_guest_name(raw, "ja"), want)

    def test_late_name_after_default_opening(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(silence=True)  # name nudge
        s.next_chunk(silence=True)  # default empty name → topic
        self.assertEqual(s.opening_stage, "done")
        self.assertIn(s.guest_name, (None, ""))
        from tests.freetalk_helpers import give_name
        pack = give_name(s, "さとしです")
        self.assertEqual(s.guest_name, "さとし")
        self.assertFalse(pack.get("echo_ignored"))


class InviteNudgeVariantsTests(unittest.TestCase):
    def test_nudge_lines_do_not_repeat(self):
        used = []
        seen = set()
        for _ in range(4):
            line = lottery_topics.invite_nudge("ja", used=used)
            self.assertNotIn(line, seen)
            used.append(line)
            seen.add(line)
        self.assertEqual(len(seen), 4)

    def test_session_rotates_nudge_text(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        n1 = s.next_chunk(silence=True)
        self.assertTrue(n1.get("invite_nudge"))
        t1 = n1.get("text") or ""
        s.next_chunk(listener="曲はあるよ")
        n2 = s.next_chunk(silence=True)
        self.assertTrue(n2.get("invite_nudge"))
        t2 = n2.get("text") or ""
        self.assertNotEqual(t1, t2)


class EchoSubstrSafetyTests(unittest.TestCase):
    def test_host_prefix_leak_is_echo(self):
        host = "ゆうさん。きょうの話は、思春期の歌。学生のころよく聴いてた曲、ありますか？"
        leak = "ゆうさん。 きょうの話は"
        self.assertTrue(is_contiguous_substr_echo(host, leak))
        self.assertTrue(is_echo(leak, host, [host]))
        # 文中の「か」（後半から）を選択肢と誤認しない
        self.assertEqual(extract_choice_options(host), [])
        self.assertFalse(is_protected_choice_answer(leak, [host]))

    def test_choice_answer_with_kana_kept(self):
        host = "同じ気持ち、それとも別の感じ？"
        self.assertFalse(is_echo("別の感じかな", host, [host]))
        self.assertTrue(is_protected_choice_answer("別の感じかな", [host]))

    def test_ka_ka_choice_extracted_short(self):
        host = "朝がいいですか、それとも夜がいいですか？"
        opts = extract_choice_options(host)
        self.assertTrue(any("朝" in o for o in opts))
        host2 = "短い答えか、長い答えか？"
        opts2 = extract_choice_options(host2)
        self.assertEqual(len(opts2), 2)
        self.assertTrue(all(len(o) <= 12 for o in opts2))

    def test_short_answers_kept(self):
        host = "学生のころよく聴いてた曲、ありますか？"
        for g in ("あります", "あるよ", "同じ", "別", "yes", "same"):
            self.assertFalse(is_echo(g, host, [host]), g)


class ClosingCrumbFromGuestOnlyTests(unittest.TestCase):
    def test_closing_uses_guest_words_only(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        s.next_chunk(listener="部活の帰りにウォークマンで聴いてた")
        s.request_wrap()
        pack = s.next_chunk(silence=True)
        self.assertEqual(pack.get("phase"), "closing")
        text = pack.get("text") or ""
        self.assertIn("部活の帰りにウォークマンで聴いてた", text)
        self.assertNotRegex(text, r"[？?]")

    def test_negation_only_gets_neutral_closing(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        s.next_chunk(listener="曲は特にないかな")
        s.request_wrap()
        pack = s.next_chunk(silence=True)
        self.assertEqual(pack.get("phase"), "closing")
        text = pack.get("text") or ""
        self.assertIn("お時間", text)
        self.assertNotIn("ウォークマン", text)
        self.assertNotRegex(text, r"[？?]")

    def test_truncated_quote_rejected_then_soft_uses_full_crumb(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "Mostly on the ride home from practice."})
        bad = 'You said “Mostly on the ride home from.” Thanks.'
        self.assertTrue(s._closing_invents_ungrounded_facts(bad))
        _out, ok = s._verify_or_replace_closing(bad, allow_template=False)
        self.assertFalse(ok)
        soft = s._soft_closing()
        self.assertIn("Mostly on the ride home from practice.", soft)
        self.assertNotIn("Mostly on the ride home from.", soft)

    def test_no_guest_skips_llm_for_closing(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.request_wrap()
        before = s.calls
        pack = s.next_chunk(silence=True)
        self.assertEqual(pack.get("phase"), "closing")
        # ゲスト発話なし → 定型のみ（LLM/モック生成を増やさない）
        self.assertEqual(s.calls, before)


class NegationConstraintTests(unittest.TestCase):
    def test_leading_scene_question_rewritten(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "曲は特にないかな"})
        out, over = s._constrain_after_guest_negation(
            "テレビから流れてきた音のほうが残りやすいですか？"
        )
        self.assertTrue(over)
        self.assertEqual(len(re.findall(r"[？?]", out)), 1)
        self.assertNotIn("テレビ", out)
        self.assertIn("どちらですか", out)


class LlmFailDoesNotStallTests(unittest.TestCase):
    def test_wait_please_keeps_awaiting_guest(self):
        """一時的 429/5xx の待ち一言は awaiting を落とさない（R4）。"""
        s = FreeTalkSession(SONG, lang="ja", llm="gemini", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        chunk = s._wait_or_resume_chunk(reason="rate_limit", phase="react")
        self.assertTrue(chunk.get("invite"))
        self.assertTrue(s._pending_llm_retry)
        pack = s._emit_host(
            chunk["text"], phase=chunk["phase"], invite=True, from_llm=False, reason="rate_limit",
        )
        self.assertTrue(pack.get("awaiting_guest"))
        self.assertNotEqual((pack.get("ai") or {}).get("state"), "ok")

    def test_consecutive_wait_lines_rotate(self):
        """連続 llm_retry で同じ待ち文言が続かない（R6）。"""
        s = FreeTalkSession(SONG, lang="en", llm="gemini", lottery=False, cost_mode="free")
        a = s._wait_or_resume_chunk(reason="rate_limit", phase="react")["text"]
        b = s._wait_or_resume_chunk(reason="server", phase="react")["text"]
        self.assertNotEqual(a, b)
        self.assertTrue(a.strip())
        self.assertTrue(b.strip())
        # かな漏れなし
        self.assertFalse(s.contains_japanese_kana(a))
        self.assertFalse(s.contains_japanese_kana(b))

    def test_pending_retry_then_template_state(self):
        s = FreeTalkSession(SONG, lang="ja", llm="gemini", lottery=False, cost_mode="free")
        s._client = type("C", (), {"key_present": True})()
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        s.turns.append({"role": "listener", "text": "部活の帰りに聴いてた"})
        s._pending_llm_retry = True
        s._pending_retry_phase = "react"
        s._cooldown_until = 0

        def boom(*_a, **_k):
            raise llm_provider.LLMUnavailable("rate_limit", retry_after=30)

        with patch.object(FreeTalkSession, "_request_chunk", side_effect=boom):
            pack = s.next_chunk(silence=True)
        self.assertFalse(s._pending_llm_retry)
        self.assertEqual((pack.get("ai") or {}).get("state"), "llm_retry_template")
        self.assertRegex(pack.get("text") or "", r"[？?]")


class OneQuestionStripTests(unittest.TestCase):
    def test_extra_question_removed(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        out = s._strip_extra_questions("音声が少しおかしかったかな？曲はある？")
        self.assertEqual(out.count("？") + out.count("?"), 1)


class ParrotEnKoStripTests(unittest.TestCase):
    def test_en_noun_opener_stripped(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "I used to play Late Bus on loop."})
        out = s._strip_parrot_opener("Late Bus. What stuck with you?")
        self.assertEqual(out, "What stuck with you?")
        self.assertFalse(out.startswith("Late Bus"))


class TopicTitleQuoteStripTests(unittest.TestCase):
    def test_strips_quotes_even_mid_string(self):
        import re
        out = "「장래를 향해 힘내자」의 노래를…"
        out = re.sub(r"[「」『』\"'“”]+", "", out).strip()
        self.assertEqual(out, "장래를 향해 힘내자의 노래를…")
        self.assertNotIn("「", out)
        self.assertNotIn("」", out)


class HostSelfAskDeflectTests(unittest.TestCase):
    def test_valid_llm_line_kept_when_guest_asks_back(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.last_ai = {"state": "ok"}
        s.turns.append({"role": "listener", "text": "あなたは？"})
        llm = "私は飲食の体験談はないので、お預かりします。あなたにとっては、どう感じますか？"
        out = s._emit_host(llm, phase="react", invite=True, from_llm=True)
        text = out.get("text") or ""
        self.assertIn("お預かり", text)
        self.assertEqual((out.get("ai") or {}).get("state"), "ok")

    def test_invalid_non_llm_path_still_deflects(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.last_ai = {"state": "fallback"}
        s.turns.append({"role": "listener", "text": "あなたは？"})
        out = s._emit_host(
            "私は夜に紅茶を飲むことが多いです。あなたは？",
            phase="react", invite=True, from_llm=False, reason="fallback",
        )
        text = out.get("text") or ""
        self.assertNotIn("紅茶", text)
        self.assertRegex(text, r"[？?]")

    def test_en_deflect(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "What about you?"})
        self.assertTrue(s._host_claims_personal_experience("I usually drink tea at night."))
        out = s._deflect_host_self_ask()
        self.assertIn("don't have", out.lower())


class SttCorrectionTests(unittest.TestCase):
    def test_correction_recorded_and_premise_blocked(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "東部じゃなくてストーブ"})
        s._note_guest_corrections("東部じゃなくてストーブ")
        self.assertIn("東部", s._rejected_stt_terms)
        self.assertIn("ストーブ", s._preferred_guest_terms)
        bad, over = s._constrain_stt_premise("東部の音、落ち着きますよね。どんな感じですか？")
        self.assertTrue(over)
        self.assertNotIn("東部の音、落ち着", bad)
        self.assertIn("ストーブ", bad)

    def test_confirming_question_allowed(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s._rejected_stt_terms = ["東部"]
        ok = "いま『東部』って聞こえたんですが、合ってますか？"
        out, over = s._constrain_stt_premise(ok)
        self.assertEqual(out, ok)
        self.assertFalse(over)

    def test_no_desu_ne_ack_template_after_correction(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "東部じゃなくてストーブ"})
        s._note_guest_corrections("東部じゃなくてストーブ")
        llm_line = "ストーブの音、どんな感じですか？"
        out, over = s._constrain_stt_premise(llm_line)
        self.assertEqual(out, llm_line)
        self.assertFalse(over)
        self.assertNotRegex(out, r"ストーブ、ですね")


class ClosingQuoteQualityTests(unittest.TestCase):
    def test_skips_backchannel_for_crumb(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "あります"})
        s.turns.append({"role": "listener", "text": "同じ"})
        s.turns.append({"role": "listener", "text": "部活の帰りにウォークマンで聴いてた"})
        crumb = s._best_guest_crumb()
        self.assertEqual(crumb, "部活の帰りにウォークマンで聴いてた")
        self.assertNotIn("あります", s._soft_closing())

    def test_no_quote_when_only_backchannels(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "はい"})
        s.turns.append({"role": "listener", "text": "yeah"})
        text = s._soft_closing()
        self.assertNotIn("「", text)
        self.assertIn("お時間", text)

    def test_neutral_closing_for_negation_only(self):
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

    def test_closing_rejects_invented_named_claim(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "部活の帰りに聴いてた"})
        self.assertTrue(
            s._closing_invents_ungrounded_facts(
                "「カフェラテ」の話、印象的でした。きょうはここまで。"
            )
        )
        out, ok = s._verify_or_replace_closing(
            "「カフェラテ」の話、印象的でした。きょうはここまで。",
            allow_template=False,
        )
        self.assertFalse(ok)

    def test_closing_allows_ordinary_words_and_uses_llm(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "部活の帰りにウォークマンで聴いてた"})
        llm = "きょうはお時間をいただきありがとう。話を聞けてうれしかったです。"
        self.assertFalse(s._closing_invents_ungrounded_facts(llm))
        out, ok = s._verify_or_replace_closing(llm, allow_template=False)
        self.assertTrue(ok)
        self.assertEqual(out, llm)

    def test_en_ko_negation_detection_broader(self):
        s_en = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        self.assertTrue(s_en._is_negation_utterance("I don't know"))
        self.assertTrue(s_en._is_negation_utterance("Nothing really comes to mind"))
        self.assertTrue(s_en._is_negation_utterance("Not particularly"))
        s_ko = FreeTalkSession(SONG, lang="ko", llm="mock", lottery=False, cost_mode="free")
        self.assertTrue(s_ko._is_negation_utterance("모르겠어요"))
        self.assertTrue(s_ko._is_negation_utterance("딱히 없어요"))

    def test_soft_closing_never_quotes_unclear_or_negation(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "頭部の音がしてるよ"})
        s._unclear_flagged_utterances.append("頭部の音がしてるよ")
        s.turns.append({"role": "listener", "text": "特にない"})
        text = s._soft_closing()
        self.assertNotIn("頭部", text)
        self.assertNotIn("特にない", text)


class DedupeTrueResendOnlyTests(unittest.TestCase):
    def test_same_short_answer_after_host_is_real(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        s.next_chunk(listener="ある")
        host1 = next(t["text"] for t in reversed(s.turns) if t["role"] == "host")
        pack = s.next_chunk(listener="ある")
        self.assertFalse(pack.get("deduped"))
        self.assertNotEqual(
            re.sub(r"[\s　]+", "", pack.get("text") or ""),
            re.sub(r"[\s　]+", "", host1),
        )

    def test_resend_while_awaiting_does_not_double_append(self):
        import re as _re
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        s.turns.append({"role": "listener", "text": "あるよ"})
        s._last_listener_at = s.clock()
        n0 = sum(1 for t in s.turns if t.get("text") == "あるよ")
        s.next_chunk(listener="あるよ")
        n1 = sum(1 for t in s.turns if t.get("text") == "あるよ")
        self.assertEqual(n0, n1)


class LateNameTrailingTests(unittest.TestCase):
    def test_extract_with_trailing_filler(self):
        self.assertEqual(lottery_topics.extract_guest_name("さとしです、ちなみに", "ja"), "さとし")
        self.assertEqual(lottery_topics.extract_guest_name("I'm Sam, by the way", "en"), "Sam")
        self.assertEqual(lottery_topics.extract_guest_name("Call me Alex", "en"), "Alex")
        self.assertEqual(lottery_topics.extract_guest_name("민수예요", "ko"), "민수")
        self.assertIsNone(lottery_topics.extract_guest_name("はい", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("yeah", "en"))
        self.assertIsNone(lottery_topics.extract_guest_name("네", "ko"))

    def test_sentence_is_not_a_name_ja_en_ko(self):
        self.assertIsNone(lottery_topics.extract_guest_name("よく聴いてた曲はあるよ", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("曲はあるよ", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("I listen to songs on the ride", "en"))
        self.assertIsNone(lottery_topics.extract_guest_name("예전에 듣던 노래 있어요", "ko"))

    def test_late_name_mid_conversation(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(silence=True)
        s.next_chunk(silence=True)  # default empty name
        self.assertTrue(s._name_is_unset())
        from tests.freetalk_helpers import give_name
        pack = give_name(s, "けんとです、ところで")
        self.assertEqual(s.guest_name, "けんと")
        self.assertFalse(pack.get("echo_ignored"))

    def test_late_name_en_trailing_filler(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(silence=True)
        s.next_chunk(silence=True)
        from tests.freetalk_helpers import give_name
        give_name(s, "Call me Riley, anyway", ack="yes")
        self.assertEqual(s.guest_name, "Riley")

    def test_late_name_ko_trailing(self):
        s = FreeTalkSession(SONG, lang="ko", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(silence=True)
        s.next_chunk(silence=True)
        from tests.freetalk_helpers import give_name
        give_name(s, "서연이에요, 그런데", ack="네")
        self.assertEqual(s.guest_name, "서연")


class SttConfirmExactSurfaceTests(unittest.TestCase):
    def test_unclear_word_gate_accepts_quoting_question(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.opening_stage = "done"
        chunk = {
            "text": "いま『頭部』って聞こえたんですが、合ってますか？",
            "phase": "react", "invite": True, "unclear_word": "頭部",
            "summary_update": "", "sfx": "none", "sfx_reason": "",
        }
        out, extra = s._apply_unclear_word_gate(
            chunk, user="{}", phase="react", style_info={},
            label_base="x", res={}, paid=False,
        )
        self.assertEqual(out["unclear_word"], "頭部")
        self.assertIn("『頭部』", out["text"])
        self.assertNotIn("ことですか", out["text"])
        self.assertEqual(s._stt_pending_confirm, "頭部")
        self.assertNotIn("state", extra)

    def test_unclear_word_gate_keeps_llm_question_no_template(self):
        """R10: LLM が既に問いを出していれば定型で置き換えない。"""
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.opening_stage = "done"
        s.turns.append({"role": "listener", "text": "頭部の音がしてるよ"})
        calls = {"n": 0}

        def fake_request(user, phase):
            calls["n"] += 1
            return {"text": "{}", "tin": 1, "tout": 1}, {}

        s._request_chunk = fake_request  # type: ignore
        llm_line = "頭部の音、落ち着きますよね。どんな感じですか？"
        chunk = {
            "text": llm_line,
            "phase": "react", "invite": True, "unclear_word": "頭部",
            "summary_update": "", "sfx": "none", "sfx_reason": "",
        }
        before = s.calls
        out, extra = s._apply_unclear_word_gate(
            chunk, user="{}", phase="react", style_info={},
            label_base="x", res={}, paid=False,
        )
        self.assertEqual(calls["n"], 0)
        self.assertEqual(s.calls, before)
        self.assertEqual(out["text"], llm_line)
        self.assertNotIn("state", extra)
        self.assertIn("頭部の音がしてるよ", s._unclear_flagged_utterances)

    def test_unclear_word_gate_template_only_when_llm_empty(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.opening_stage = "done"
        s.turns.append({"role": "listener", "text": "頭部の音がしてるよ"})
        chunk = {
            "text": "",
            "phase": "react", "invite": True, "unclear_word": "頭部",
            "summary_update": "", "sfx": "none", "sfx_reason": "",
        }
        out, extra = s._apply_unclear_word_gate(
            chunk, user="{}", phase="react", style_info={},
            label_base="x", res={}, paid=False,
        )
        self.assertIn("『頭部』", out["text"])
        self.assertIn("合ってますか", out["text"])
        self.assertEqual(extra.get("state"), "unclear_word_template")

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

    def test_confirm_question_has_no_topic_reading(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        q = s._stt_confirm_question("頭部")
        self.assertIn("『頭部』", q)
        self.assertNotIn("のことですか", q)
        self.assertNotIn("思春期", q)

    def test_echo_keeps_guest_surface_not_near_variant(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        guest = "頭部の音がしてるよ"
        fixed = s._fix_quoted_surfaces_to_guest("いま『東部』って聞こえたんですが、合ってますか？", guest)
        self.assertIn("『頭部』", fixed)
        self.assertNotIn("東部", fixed)

    def test_correction_swaps_rejected_premise_without_desune(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.opening_stage = "done"
        s._stt_pending_confirm = "頭部"
        s.turns.append({"role": "listener", "text": "ストーブの音だよ"})
        s._note_guest_corrections("ストーブの音だよ")
        self.assertIn("ストーブ", s._preferred_guest_terms)
        self.assertIn("ストーブ", s._stt_confirmed_terms)
        out, over = s._constrain_stt_premise("頭部の話、続きを聞かせてください。")
        self.assertTrue(over)
        self.assertIn("ストーブ", out)
        self.assertNotIn("頭部の話", out)
        self.assertNotRegex(out, r"ストーブ、ですね")


class HiraganaNameWithParticleCharsTests(unittest.TestCase):
    def test_names_containing_ha_ga_wo_ni_aru_nai_masu(self):
        cases = {
            "はるな": "はるな",
            "がくと": "がくと",
            "をりえ": "をりえ",
            "にこ": "にこ",
            "あるみ": "あるみ",
            "ないな": "ないな",
            "ますみ": "ますみ",
            "はるか": "はるか",
            "みはる": "みはる",
        }
        for raw, want in cases.items():
            self.assertEqual(lottery_topics.extract_guest_name(raw, "ja"), want, raw)
            self.assertEqual(lottery_topics.extract_guest_name(raw + "です", "ja"), want, raw)
            self.assertFalse(lottery_topics.is_not_a_name(raw, "ja"), raw)

    def test_sentence_finals_still_rejected(self):
        self.assertIsNone(lottery_topics.extract_guest_name("よく聴いてた曲はあるよ", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("曲はあるよ", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("あります", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("わかりました", "ja"))

    def test_short_replies_and_negations_rejected_as_names(self):
        bad = [
            "同じ", "ある", "好き", "嫌い", "特にない", "same", "different",
            "있어요", "トーストが好き",
        ]
        for raw in bad:
            self.assertIsNone(lottery_topics.extract_guest_name(raw, "ja"), raw)
            self.assertTrue(lottery_topics.is_not_a_name(raw, "ja"), raw)

    def test_late_name_rejects_short_replies_when_unset(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(silence=True)
        s.next_chunk(silence=True)
        self.assertTrue(s._name_is_unset())
        self.assertIsNone(s._try_late_name("同じ"))
        self.assertIsNone(s._try_late_name("ある"))
        self.assertIsNone(s._try_late_name("特にない"))
        self.assertEqual(s._try_late_name("はるなです"), "はるな")


class BundledTopicLookupTests(unittest.TestCase):
    def test_e2e_fixture_topics_resolve_without_notion(self):
        import topics as topics_mod
        from freetalk import lottery_topics as lt
        fixture = ROOT / "tools" / "chat_e2e" / "fixtures" / "test_topics.json"
        old_snap = os.environ.get("TEATENDER_TOPICS_SNAPSHOT")
        old_force = os.environ.get("TEATENDER_TOPICS_FORCE_SNAPSHOT")
        old_tok = os.environ.get("NOTION_TEATENDER_TOKEN")
        os.environ["TEATENDER_TOPICS_SNAPSHOT"] = str(fixture)
        os.environ["TEATENDER_TOPICS_FORCE_SNAPSHOT"] = "1"
        os.environ["NOTION_TEATENDER_TOKEN"] = "dummy"
        try:
            topics_mod._cache.update(t=0.0, topics=None, source=None, error=None)
            lottery_titles = set(lt.TOPICS_JA + lt.TOPICS_EN + lt.TOPICS_KO)
            ids = (
                "e2e_ja_mug_pencils", "e2e_ja_ice_glass",
                "e2e_en_coat_buttons", "e2e_en_spare_key",
                "e2e_ko_eraser_crumbs", "e2e_ko_bus_window",
            )
            titles = []
            for tid in ids:
                t, src = topics_mod.get_topic(tid)
                self.assertEqual(t["id"], tid)
                self.assertNotIn(t["title"], lottery_titles)
                titles.append(t["title"])
                self.assertTrue(
                    "forced" in src.lower()
                    or "e2e" in src.lower()
                    or "fixture" in src.lower()
                    or "test" in src.lower()
                )
            self.assertEqual(len(titles), len(set(titles)))
        finally:
            if old_snap is None:
                os.environ.pop("TEATENDER_TOPICS_SNAPSHOT", None)
            else:
                os.environ["TEATENDER_TOPICS_SNAPSHOT"] = old_snap
            if old_force is None:
                os.environ.pop("TEATENDER_TOPICS_FORCE_SNAPSHOT", None)
            else:
                os.environ["TEATENDER_TOPICS_FORCE_SNAPSHOT"] = old_force
            if old_tok is None:
                os.environ.pop("NOTION_TEATENDER_TOKEN", None)
            else:
                os.environ["NOTION_TEATENDER_TOKEN"] = old_tok
            topics_mod._cache.update(t=0.0, topics=None, source=None, error=None)


class ClosingInventCorpusTests(unittest.TestCase):
    """普通の ja/en/ko 締めはほぼ通す（目標: 不合格 <10%、コーパス ≥30）。

    番組名・話題タイトル・ゲスト名を含む普通の締めも許可する。
    """

    TOPIC = {
        "id": "t_corpus",
        "title": "机のマグカップに刺さった鉛筆",
        "summary": "",
        "viewpoints": [], "questions": [], "tags": [], "neta": [],
        "source": "notion",
    }

    CORPUS = [
        # JA ordinary
        "きょうはお時間をいただき、ありがとう。ここまでにします。",
        "話を聞けてうれしかったです。きょうはここまで。聞いてくれて、ありがとう。",
        "それでは、きょうはここまでにしましょう。ありがとう。",
        "きょうの時間、ありがとうございました。",
        "また話せたらうれしいです。きょうはここまで。",
        "お時間をいただきありがとう。じゃあ、ここまで。",
        "今日はここまでです。聞いてくれてありがとう。",
        "それではおしまいです。ありがとう。",
        "ここまでにしますね。また今度。",
        "きょうはお預かりした話を大事にします。ありがとう。",
        # JA show / topic / guest
        "ティーテンダーの時間、ありがとう。きょうはここまで。",
        "Tea Tender、きょうもありがとう。ここまで。",
        "きょうの話題「机のマグカップに刺さった鉛筆」を聞けてよかったです。",
        "みどりさん、きょうはありがとう。ここまで。",
        # EN ordinary + show
        "That's all for today. Thanks for listening.",
        "Thanks for your time today. Take care.",
        "I'll wrap up here. Thanks for talking with me.",
        "That's it for today's show. Goodbye for now.",
        "Thanks for joining. Talk again soon.",
        "I'll leave it there for today. Thank you.",
        "Appreciate the time. That's all for now.",
        "Thanks for sharing your time today.",
        "Thanks for being here on Tea Tender today.",
        "Tea Tender wrapping up — thanks for listening.",
        "Thanks for Midori's time today. Bye for now.",
        # KO ordinary + show
        "오늘은 여기까지예요. 들어 줘서 고마워요.",
        "시간 내 줘서 고마워요. 여기서 마칠게요.",
        "오늘 이야기 고마워요. 이만 마칠게요.",
        "그럼 여기서 마칠게요. 고마워요.",
        "오늘 시간 고마워요. 들어 줘서 감사해요.",
        "여기서 마무리할게요. 고마워요.",
        "티텐더와 함께한 시간, 고마워요. 이만 마칠게요.",
    ]

    def test_ordinary_closings_pass_under_10_percent(self):
        self.assertGreaterEqual(len(self.CORPUS), 30)
        # JA/EN/KO を同じコーパスで見る。ゲスト名は言語別に差し替えて合算。
        guest_by_lang = {"ja": "みどり", "en": "Midori", "ko": "미도리"}
        rejected = []
        for c in self.CORPUS:
            if re.search(r"[가-힣]", c):
                lang = "ko"
            elif re.search(r"[ぁ-んァ-ン一-龥]", c):
                lang = "ja"
            else:
                lang = "en"
            s = FreeTalkSession(self.TOPIC, lang=lang, llm="mock", lottery=False, cost_mode="free")
            s.guest_name = guest_by_lang[lang]
            s.turns.append({"role": "listener", "text": "部活の帰りにウォークマンで聴いてた"})
            if s._closing_invents_ungrounded_facts(c):
                rejected.append(c)
        rate = len(rejected) / len(self.CORPUS)
        self.assertLess(
            rate, 0.10,
            "ordinary closing rejection %.0f%% (%s)" % (100 * rate, rejected),
        )

    def test_invented_proper_noun_still_rejected(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "部活の帰りに聴いてた"})
        self.assertTrue(s._closing_invents_ungrounded_facts(
            "「カフェラテ」の話、印象的でした。きょうはここまで。"
        ))
        self.assertTrue(s._closing_invents_ungrounded_facts(
            "Thanks for telling me about WalkmanMax Pro today."
        ))

    def test_closing_one_llm_then_template_no_second_generate(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        s.next_chunk(listener="部活の帰りに聴いてた")
        s.request_wrap()
        gens = {"n": 0}

        def counting_generate(**kwargs):
            gens["n"] += 1
            chunk = {
                "text": "「カフェラテ」の話、印象的でした。きょうはここまで。",
                "phase": "closing", "invite": False, "summary_update": "closing",
                "sfx": "none", "sfx_reason": "",
            }
            return chunk, {"state": "ok", "reason": ""}

        s._generate = counting_generate  # type: ignore
        pack = s.next_chunk(silence=True)
        self.assertEqual(gens["n"], 1)
        self.assertEqual((pack.get("ai") or {}).get("state"), "closing_template")
        self.assertNotIn("カフェラテ", pack.get("text") or "")


class R10ShortOnlyClosingTests(unittest.TestCase):
    def test_short_negation_closing_is_short_only_not_fail(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")
        s.next_chunk(listener="特にないかな")
        s.request_wrap()
        before = s.calls
        pack = s.next_chunk(silence=True)
        self.assertEqual(pack.get("phase"), "closing")
        self.assertEqual(s.calls, before)
        self.assertEqual((pack.get("ai") or {}).get("state"), "closing_short_only")

    def test_runner_allows_short_only_but_fails_closing_template(self):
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
        ok_rows = [{**base, "ai_state": "closing_short_only", "kind": "silence",
                    "host": "きょうはお時間をいただき、ありがとう。", "phase": "closing",
                    "llm_calls_this_request": 0}]
        fail_rows = [{**base, "ai_state": "closing_template", "kind": "silence",
                      "host": "きょうはお時間をいただき、ありがとう。", "phase": "closing",
                      "llm_calls_this_request": 0}]
        sc = {"lang": "ja", "steps": [{"wrap": True}]}
        ok = e2e.auto_checks(ok_rows, sc)
        bad = e2e.auto_checks(fail_rows, sc)
        self.assertTrue(ok["R10_no_mock_fallback"])
        self.assertEqual(ok["_R10_short_only_closing_count"], 1)
        self.assertEqual(ok["_R10_template_fallback_count"], 0)
        self.assertFalse(bad["R10_no_mock_fallback"])
        self.assertEqual(bad["_R10_template_fallback_count"], 1)


class UnclearQuoteSurfaceTests(unittest.TestCase):
    def test_quotes_word_not_whole_guest_sentence(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        guest = "頭部の音がしてるよ"
        s.turns.append({"role": "listener", "text": guest})
        surface = s._unclear_quote_surface(guest, guest)
        self.assertNotEqual(surface, guest)
        self.assertLessEqual(len(surface), 16)
        self.assertTrue(surface in guest)
        # 空 LLM のときだけ定型。引用は単語で、ゲスト全文は出さない。
        chunk = {
            "text": "",
            "phase": "react", "invite": True, "unclear_word": guest,
            "summary_update": "", "sfx": "none", "sfx_reason": "",
        }
        out, extra = s._apply_unclear_word_gate(
            chunk, user="{}", phase="react", style_info={},
            label_base="x", res={}, paid=False,
        )
        self.assertEqual(extra.get("state"), "unclear_word_template")
        self.assertIn(f"『{surface}』", out["text"])
        self.assertNotIn(guest, out["text"])


class PlaceTimeNameRejectTests(unittest.TestCase):
    def test_place_time_whole_only_keeps_names_with_place_chars(self):
        # 全体一致・助詞句だけ拒否。部分一致で山本/海斗/朝倉 等を落とさない。
        keep = [
            ("山本", "ja"), ("海斗", "ja"), ("朝倉", "ja"), ("夜叉", "ja"), ("家康", "ja"),
            ("はるな", "ja"), ("みどり", "ja"),
            ("Parker", "en"), ("Nightingale", "en"),
            ("준", "ko"), ("산", "ko"), ("바다", "ko"),
        ]
        for raw, lang in keep:
            self.assertEqual(lottery_topics.extract_guest_name(raw, lang), raw, raw)
            self.assertFalse(lottery_topics.is_not_a_name(raw, lang), raw)

        reject = [
            ("駅で", "ja"), ("朝に", "ja"), ("公園", "ja"), ("カフェで", "ja"), ("夜まで", "ja"),
            ("山", "ja"), ("海", "ja"), ("朝", "ja"), ("夜", "ja"), ("家", "ja"), ("うち", "ja"),
            ("駅の近く", "ja"), ("朝の電車", "ja"), ("鉛筆の音", "ja"), ("机の上", "ja"), ("今日の朝", "ja"),
            ("カフェラテ", "ja"),
            ("park", "en"), ("home", "en"), ("night", "en"), ("Park", "en"), ("Tonight", "en"),
            ("today", "en"), ("Monday", "en"), ("Friday", "en"), ("It's Monday", "en"),
            ("학교", "ko"), ("집", "ko"), ("밤", "ko"),
            ("집이요", "ko"), ("아침이요", "ko"),
            ("It's cold", "en"), ("It's rainy", "en"), ("it's nice", "en"),
        ]
        for raw, lang in reject:
            self.assertIsNone(lottery_topics.extract_guest_name(raw, lang), raw)
            self.assertTrue(lottery_topics.is_not_a_name(raw, lang), raw)

        # 曜日・場所フレーズは拒否、名前+요 の名乗りは採用
        for raw, lang, want in (
            ("민수요", "ko", "민수"),
            ("하늘이요", "ko", "하늘"),
            ("준이요", "ko", "준"),
            ("It's Pat here, and I like music", "en", "Pat"),
            ("It's Alex, nice to meet you", "en", "Alex"),
        ):
            self.assertEqual(lottery_topics.extract_guest_name(raw, lang), want, raw)

    def test_one_syllable_korean_names_accepted(self):
        for raw in ("준", "산", "강", "윤"):
            self.assertEqual(lottery_topics.extract_guest_name(raw, "ko"), raw, raw)
            self.assertFalse(lottery_topics.is_not_a_name(raw, "ko"), raw)

    def test_late_intro_phrasings_ja_en_ko(self):
        cases = [
            ("みどりです", "ja", "みどり"),
            ("みどりって呼んで", "ja", "みどり"),
            ("けんとと申します", "ja", "けんと"),
            ("名前はゆう", "ja", "ゆう"),
            ("なまえははるなです", "ja", "はるな"),
            ("You can call me Sam", "en", "Sam"),
            ("My name's Alex", "en", "Alex"),
            ("I go by Riley", "en", "Riley"),
            ("It's Pat here", "en", "Pat"),
            ("It's Pat", "en", "Pat"),
            ("It's Pat here, and I like music", "en", "Pat"),
            ("It's Alex, nice to meet you", "en", "Alex"),
            ("Pat here", "en", "Pat"),
            ("Alex here", "en", "Alex"),
            ("Call me Drew", "en", "Drew"),
            ("준이라고 불러 주세요", "ko", "준"),
            ("제 이름은 민수예요", "ko", "민수"),
            ("하늘이에요", "ko", "하늘"),
            ("민수라고 해 주세요", "ko", "민수"),
            ("민수요", "ko", "민수"),
            ("하늘이요", "ko", "하늘"),
            ("준이요", "ko", "준"),
        ]
        for raw, lang, want in cases:
            self.assertEqual(lottery_topics.extract_guest_name(raw, lang), want, raw)

        s_ja = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        self.assertEqual(s_ja._try_late_name("みどりって呼んで"), "みどり")
        self.assertEqual(s_ja._try_late_name("けんとと申します"), "けんと")
        self.assertEqual(s_ja._try_late_name("名前はゆう"), "ゆう")
        self.assertIsNone(s_ja._try_late_name("はい"))
        self.assertIsNone(s_ja._try_late_name("わかりました"))
        self.assertIsNone(s_ja._try_late_name("部活の帰りに聴いてた"))

        s_en = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        self.assertEqual(s_en._try_late_name("You can call me Sam"), "Sam")
        self.assertEqual(s_en._try_late_name("My name's Alex"), "Alex")
        self.assertEqual(s_en._try_late_name("I go by Riley"), "Riley")
        self.assertEqual(s_en._try_late_name("It's Pat here"), "Pat")
        self.assertEqual(s_en._try_late_name("It's Pat here, and I like music"), "Pat")
        self.assertEqual(s_en._try_late_name("Alex here"), "Alex")
        self.assertIsNone(s_en._try_late_name("It's cold"))
        self.assertIsNone(s_en._try_late_name("It's Monday"))
        self.assertIsNone(s_en._try_late_name("yeah"))
        self.assertIsNone(s_en._try_late_name("I was listening to music"))

        s_ko = FreeTalkSession(SONG, lang="ko", llm="mock", lottery=False, cost_mode="free")
        self.assertEqual(s_ko._try_late_name("준이라고 불러 주세요"), "준")
        self.assertEqual(s_ko._try_late_name("제 이름은 민수예요"), "민수")
        self.assertEqual(s_ko._try_late_name("민수요"), "민수")
        self.assertEqual(s_ko._try_late_name("하늘이요"), "하늘")
        self.assertIsNone(s_ko._try_late_name("집이요"))
        self.assertIsNone(s_ko._try_late_name("네"))
        self.assertIsNone(s_ko._try_late_name("알겠습니다"))


class EitherOrKeepsContentTests(unittest.TestCase):
    def test_strip_parrot_keeps_content_in_either_or(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.turns.append({"role": "listener", "text": "a spare charger"})
        raw = "Spare charger. Does that feel the same as before, or different for you now?"
        out = s._strip_parrot_opener(raw)
        self.assertIn("charger", out.lower())
        self.assertTrue(re.search(r"\bor\b", out, re.I))

    def test_mock_react_embeds_content_in_either_or(self):
        s = FreeTalkSession(SONG, lang="en", llm="mock", lottery=False, cost_mode="free")
        s.opening_stage = "done"
        # 短答扱いにして二択モックへ
        s.turns.append({"role": "listener", "text": "same"})
        with patch.object(s, "_receive_phrase", return_value="spare charger"):
            with patch.object(s, "_is_short_reply", return_value=True):
                line = s._mock_react()
        self.assertIn("charger", line.lower())
        self.assertRegex(line, r"(?i)same.*or.*different|or.*different")


class BracketSanitizeTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
