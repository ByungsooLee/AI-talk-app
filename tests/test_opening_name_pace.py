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

    def test_ack_is_normal_turn_no_name_nudge(self):
        snap = topics.load_snapshot()["topics"][0]
        s = FreeTalkSession(snap, lang="ja", llm="mock", lottery=False, cost_mode="free")
        open_pack = s.start()
        self.assertEqual(s.opening_stage, "done")
        self.assertIn(snap["title"], open_pack["text"])
        # 「分かった」は名乗りではない → 呼び方の聞き直しに入らない
        pack = s.next_chunk(listener="分かった")
        self.assertNotIn("呼び名を一言で", pack["text"])
        self.assertNotIn("名乗って", pack["text"])
        self.assertIn(s.guest_name, (None, ""))
        self.assertNotIn("分かったさん", pack["text"])


class OpeningSplitAndTopicTests(unittest.TestCase):
    def test_opening_title_greeting_topic_beats(self):
        s = FreeTalkSession(
            topics.load_snapshot()["topics"][0],
            lang="ja", llm="mock", lottery=False, cost_mode="free",
        )
        pack = s.start()
        speeches = [e["text"] for e in pack["events"] if e.get("kind") == "speech"]
        self.assertGreaterEqual(len(speeches), 2)
        self.assertEqual(
            speeches[0],
            "どうも。AIが司会の、十分くらいのラジオです。いつでもやめて大丈夫です。",
        )
        self.assertNotIn("ティーテンダー。", pack["text"])
        self.assertFalse(any((t or "").strip() == "ティーテンダー。" for t in speeches))
        topic_blob = "".join(speeches[1:])
        self.assertIn(s.topic["title"], topic_blob)
        self.assertNotIn("名乗って", topic_blob)
        self.assertNotIn("だいたい十分くらいのラジオ雑談", pack["text"])

    def test_opening_includes_topic_not_ambient_when_real(self):
        snap = topics.load_snapshot()["topics"][0]
        songish = next(
            (t for t in topics.load_snapshot()["topics"] if "歌" in (t.get("title") or "")),
            snap,
        )
        s = FreeTalkSession(songish, lang="ja", llm="mock", lottery=False, cost_mode="free")
        pack = s.start()
        self.assertIn(songish["title"], pack["text"])
        self.assertTrue("今日の話題" in pack["text"] or "きょうの話" in pack["text"] or "きょうの話題" in pack["text"])
        self.assertNotIn("どんな音", pack["text"])
        if "歌" in songish["title"] or "曲" in songish["title"]:
            self.assertIn("聴いてた曲", pack["text"])
        self.assertIn("？", pack["text"])

    def test_warmup_falls_back_to_ambient(self):
        warmup = {
            "id": "warmup", "title": "雑談", "summary": "",
            "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
            "source": "warmup",
        }
        s = FreeTalkSession(warmup, lang="ja", llm="mock", lottery=True)
        pack = s.start()
        self.assertIn("どんな音", pack["text"])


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
        # 名乗り依頼なし。開口に話題。最初の発話は通常会話
        reply = s.next_chunk(listener="高校のころスピッツを聴いてました")
        sample = {
            "host_opening": speeches,
            "guest_1": "高校のころスピッツを聴いてました",
            "host_reply": reply["text"],
        }
        self.assertIn("十分くらいのラジオ", sample["host_opening"][0])
        self.assertNotEqual(sample["host_opening"][0], "ティーテンダー。")
        self.assertFalse(any(t.strip() == "ティーテンダー。" for t in sample["host_opening"]))
        topic_blob = "".join(sample["host_opening"][1:])
        self.assertIn("思春期の歌", topic_blob)
        self.assertIn("聴いてた曲", topic_blob)
        self.assertIn("きょうの話", topic_blob)
        self.assertNotIn("名乗って", topic_blob)
        self.assertNotIn("呼び名を一言", sample["host_reply"])


if __name__ == "__main__":
    unittest.main()
