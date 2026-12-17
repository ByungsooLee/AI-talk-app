"""開口分割・名乗り拒否・話題導入・待ち時間短縮のテスト。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import topics  # noqa: E402
from freetalk import FreeTalkSession  # noqa: E402
from freetalk import lottery_topics  # noqa: E402
from freetalk.prompts import DEFAULT_INVITE_WAIT_SEC, SYSTEM_PROMPT  # noqa: E402


class NameCaptureTests(unittest.TestCase):
    def test_rejects_acknowledgements(self):
        for raw in (
            "分かった", "分かりました", "はい", "うん", "OK", "ok", "いいよ", "yes", "okay",
            "네", "알았어", "Yeah", "了解", "えーっと", "とか よく聞いてた",
        ):
            self.assertTrue(lottery_topics.is_name_acknowledgement(raw), raw)
            self.assertIsNone(lottery_topics.extract_guest_name(raw, "ja"), raw)

    def test_accepts_real_names(self):
        self.assertEqual(lottery_topics.extract_guest_name("みどりです", "ja"), "みどり")
        self.assertEqual(lottery_topics.extract_guest_name("ゆき", "ja"), "ゆき")
        self.assertEqual(lottery_topics.extract_guest_name("Call me Alex", "en"), "Alex")

    def test_rejects_long_sentence(self):
        self.assertIsNone(
            lottery_topics.extract_guest_name("きょうは天気がよくて散歩に行きました", "ja")
        )

    def test_ack_then_clarify_then_topic(self):
        snap = topics.load_snapshot()["topics"][0]
        s = FreeTalkSession(snap, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        nudge = s.next_chunk(listener="分かった")
        self.assertEqual(s.opening_stage, "await_name")
        self.assertIsNone(s.guest_name)
        self.assertIn("呼び名を一言で", nudge["text"])
        # 再確認後も名前なし → 中立既定呼びで話題へ（捏造しない）
        q = s.next_chunk(listener="いいよ")
        self.assertEqual(s.opening_stage, "done")
        self.assertIn(s.guest_name, (None, ""))
        self.assertIn(snap["title"], q["text"])
        self.assertNotIn("あなた、ですね", q["text"])
        self.assertNotIn("分かったさん", q["text"])
        self.assertNotIn("いいよさん", q["text"])


class OpeningSplitAndTopicTests(unittest.TestCase):
    def test_opening_three_speech_beats(self):
        s = FreeTalkSession(
            topics.load_snapshot()["topics"][0],
            lang="ja", llm="mock", lottery=False, cost_mode="free",
        )
        pack = s.start()
        speeches = [e["text"] for e in pack["events"] if e.get("kind") == "speech"]
        self.assertEqual(len(speeches), 3)
        self.assertIn("ティーテンダー", speeches[0])
        self.assertEqual(
            speeches[1],
            "どうも。AIが司会の、十分くらいのラジオです。いつでもやめて大丈夫です。",
        )
        self.assertEqual(
            speeches[2],
            "偽名でも本名でも、好きなように自分を名乗ってください。私も好きに呼びます。",
        )
        self.assertNotIn("だいたい十分くらいのラジオ雑談", pack["text"])

    def test_name_then_topic_first_not_ambient_sound(self):
        snap = topics.load_snapshot()["topics"][0]
        # 歌ネタのタイトルを持つ話題を優先
        songish = next(
            (t for t in topics.load_snapshot()["topics"] if "歌" in (t.get("title") or "")),
            snap,
        )
        s = FreeTalkSession(songish, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        from tests.freetalk_helpers import give_name
        q = give_name(s, "みどり")
        self.assertIn(songish["title"], q["text"])
        self.assertTrue("今日の話題" in q["text"] or "きょうの話" in q["text"] or "きょうの話題" in q["text"])
        self.assertNotIn("どんな音", q["text"])
        if "歌" in songish["title"] or "曲" in songish["title"]:
            self.assertIn("聴いてた曲", q["text"])
        self.assertIn("？", q["text"])

    def test_warmup_falls_back_to_ambient(self):
        warmup = {
            "id": "warmup", "title": "雑談", "summary": "",
            "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
            "source": "warmup",
        }
        s = FreeTalkSession(warmup, lang="ja", llm="mock", lottery=True)
        s.start()
        from tests.freetalk_helpers import give_name
        q = give_name(s, "たろう")
        self.assertIn("どんな音", q["text"])


class PaceDefaultsTests(unittest.TestCase):
    def test_invite_wait_default_six(self):
        self.assertEqual(DEFAULT_INVITE_WAIT_SEC, 6)
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn('window: "6"', js)
        self.assertIn('value="6"', html)
        self.assertIn("UTTERANCE_DEBOUNCE_MS = 1100", js)
        self.assertIn("splitSentences", js)
        self.assertIn("topicHeader", html)
        self.assertIn("syncTopicHeader", js)

    def test_prompt_prefers_short_and_topic(self):
        self.assertIn("1–2 short sentences", SYSTEM_PROMPT)
        self.assertIn("5–8 seconds", SYSTEM_PROMPT)
        self.assertIn("Stay clearly connected to today's topic", SYSTEM_PROMPT)


class SampleOpeningTranscriptTests(unittest.TestCase):
    """レポート用：新しい開口のサンプル文字起こしを固定。"""

    def test_sample_transcript_shape(self):
        song = {
            "id": "t_song",
            "title": "思春期の歌は、20代後半からの方が響く",
            "summary": "",
            "viewpoints": [], "questions": [], "tags": [], "neta": [],
            "source": "notion",
        }
        s = FreeTalkSession(song, lang="ja", llm="mock", lottery=False, cost_mode="free")
        open_pack = s.start()
        speeches = [e["text"] for e in open_pack["events"] if e.get("kind") == "speech"]
        # Guest says 分かった → clarify
        nudge = s.next_chunk(listener="分かった")
        from tests.freetalk_helpers import give_name
        named = give_name(s, "みどり")
        sample = {
            "host_opening": speeches,
            "guest_1": "分かった",
            "host_clarify": nudge["text"],
            "guest_2": "みどり",
            "host_topic": named["text"],
        }
        self.assertEqual(sample["host_opening"][0], "ティーテンダー。")
        self.assertIn("十分くらいのラジオ", sample["host_opening"][1])
        self.assertIn("偽名でも本名でも", sample["host_opening"][2])
        self.assertIn("呼び名を一言で", sample["host_clarify"])
        self.assertIn("思春期の歌", sample["host_topic"])
        self.assertIn("聴いてた曲", sample["host_topic"])
        self.assertNotIn("分かったさん", sample["host_topic"])
        self.assertIn("きょうの話", sample["host_topic"])


if __name__ == "__main__":
    unittest.main()
