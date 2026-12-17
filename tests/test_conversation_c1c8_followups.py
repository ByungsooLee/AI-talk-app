"""PR #25 follow-ups: late name, nudge variants, echo substr, LLM fail resume."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import topics  # noqa: E402
from freetalk import FreeTalkSession, lottery_topics  # noqa: E402
from speech.echo import is_echo, is_contiguous_substr_echo  # noqa: E402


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
        pack = s.next_chunk(listener="さとしです")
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
        s.next_chunk(listener="みどり")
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
        leak = host[:12]
        self.assertTrue(is_contiguous_substr_echo(host, leak))
        self.assertTrue(is_echo(leak, host, [host]))

    def test_short_answers_kept(self):
        host = "学生のころよく聴いてた曲、ありますか？"
        for g in ("あります", "あるよ", "同じ", "別", "yes", "same"):
            self.assertFalse(is_echo(g, host, [host]), g)


class ClosingCrumbFromGuestOnlyTests(unittest.TestCase):
    def test_closing_uses_guest_words_only(self):
        s = FreeTalkSession(SONG, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどり")
        s.next_chunk(listener="曲は特にないかな")
        s.request_wrap()
        pack = s.next_chunk(silence=True)
        self.assertEqual(pack.get("phase"), "closing")
        text = pack.get("text") or ""
        self.assertIn("曲は特にないかな", text)
        self.assertNotIn("ラジオ", text)
        self.assertNotRegex(text, r"[？?]")


class LlmFailDoesNotStallTests(unittest.TestCase):
    def test_wait_please_is_not_awaiting_guest(self):
        s = FreeTalkSession(SONG, lang="ja", llm="gemini", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどり")
        # 強制的に失敗経路
        chunk = s._wait_or_resume_chunk(reason="rate_limit")
        self.assertFalse(chunk.get("invite"))
        pack = s._emit_host(
            chunk["text"], phase=chunk["phase"], invite=False, from_llm=False, reason="rate_limit",
        )
        self.assertFalse(pack.get("awaiting_guest"))
        # 2回目は定型質問で再開
        chunk2 = s._wait_or_resume_chunk(reason="rate_limit")
        self.assertTrue(chunk2.get("invite"))
        self.assertRegex(chunk2.get("text") or "", r"[？?]")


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


if __name__ == "__main__":
    unittest.main()
