"""ラジオ開口の全モード適用と teatender TTS 正規化。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import topics  # noqa: E402
import voice  # noqa: E402
from freetalk import FreeTalkSession  # noqa: E402
from freetalk import lottery_topics  # noqa: E402
from freetalk.prompts import SYSTEM_PROMPT, AIDA_GREETING_JA  # noqa: E402


class SpokenShowNameTests(unittest.TestCase):
    def test_normalize_ja_en_ko(self):
        self.assertEqual(
            voice.normalize_spoken_show_name("hello teatender time", "ja"),
            "hello ティーテンダー time",
        )
        self.assertEqual(
            voice.normalize_spoken_show_name("Hello TeaTender!", "en"),
            "Hello Tea Tender!",
        )
        self.assertEqual(
            voice.normalize_spoken_show_name("hi tea tender", "ko"),
            "hi 티텐더",
        )
        self.assertEqual(
            voice.normalize_spoken_show_name("ティーテンダーです", "ja"),
            "ティーテンダーです",
        )

    def test_chirp_pronounce_aliases(self):
        self.assertIn("ティーテンダー", voice.chirp_pronounce("teatender time", "ja"))
        self.assertIn("Tea Tender", voice.chirp_pronounce("teatender time", "en"))

    def test_aida_greeting_no_latin(self):
        self.assertNotRegex(AIDA_GREETING_JA, r"(?i)tea\s*tender")
        self.assertIn("ティーテンダー", AIDA_GREETING_JA)

    def test_prompt_forbids_latin_spoken(self):
        self.assertIn("never the Latin spelling", SYSTEM_PROMPT)
        # プロンプトは禁止例として引用する（生成させないための文面）
        self.assertIn('Do NOT write "teatender の時間です"', SYSTEM_PROMPT)
        self.assertIn("teatender", SYSTEM_PROMPT)
        self.assertIn("never Latin", SYSTEM_PROMPT)


class RadioOpeningAllModesTests(unittest.TestCase):
    def setUp(self):
        self.snap = topics.load_snapshot()["topics"][0]
        self.warmup = {
            "id": "warmup", "title": "雑談", "summary": "",
            "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
            "source": "warmup",
        }

    def _assert_new_opening(self, pack, *, lottery_enabled: bool):
        text = pack.get("text") or ""
        self.assertEqual(pack["phase"], "opening")
        self.assertEqual(pack.get("opening_stage"), "done")
        self.assertTrue(pack.get("invite"))
        self.assertNotIn("ティーテンダー。", text)
        self.assertNotIn("名乗ってください", text)
        self.assertNotIn("呼び名を一言", text)
        self.assertIn("十分", text)
        self.assertNotRegex(text, r"(?i)tea\s*tender")
        self.assertNotIn("teatender の時間です", text)
        self.assertNotIn("意見を交換するラジオ", text)  # 旧文面
        kinds = [e["kind"] for e in pack["events"]]
        self.assertEqual(kinds[0], "jingle")
        speeches = [e.get("text") or "" for e in pack["events"] if e.get("kind") == "speech"]
        self.assertGreaterEqual(len(speeches), 2)
        self.assertFalse(any(s.strip() in ("ティーテンダー。", "Tea Tender.", "티텐더.") for s in speeches))
        self.assertIn("AIが司会", speeches[0])
        self.assertFalse(any("名乗って" in s for s in speeches))
        lot = pack.get("lottery") or {}
        self.assertEqual(bool(lot.get("enabled")), lottery_enabled)

    def test_lottery_on_free(self):
        s = FreeTalkSession(self.warmup, lang="ja", llm="mock", lottery=True, cost_mode="free")
        self._assert_new_opening(s.start(), lottery_enabled=True)

    def test_lottery_off_free_keeps_radio_opening(self):
        """無料のみ＋くじOFFでも新開口（話題は選んだものを保持）。"""
        s = FreeTalkSession(self.snap, lang="ja", llm="mock", lottery=False, cost_mode="free")
        pack = s.start()
        self._assert_new_opening(pack, lottery_enabled=False)
        self.assertEqual(s.topic.get("id"), self.snap["id"])
        self.assertEqual(s.lottery_stage, "off")

    def test_gachi_and_auto(self):
        for mode in ("gachi", "auto"):
            s = FreeTalkSession(self.snap, lang="ja", llm="mock", lottery=False, cost_mode=mode)
            self._assert_new_opening(s.start(), lottery_enabled=False)

    def test_en_ko_opening_has_no_title_call(self):
        self.assertEqual(lottery_topics.title_call("en"), "")
        self.assertEqual(lottery_topics.title_call("ko"), "")
        self.assertEqual(lottery_topics.title_call("ja"), "")
        for lang in ("en", "ko"):
            s = FreeTalkSession(self.snap, lang=lang, llm="mock", lottery=False)
            pack = s.start()
            self.assertEqual(pack.get("opening_stage"), "done")
            speeches = [e.get("text") or "" for e in pack["events"] if e.get("kind") == "speech"]
            self.assertFalse(any(s.strip() in ("Tea Tender.", "티텐더.", "ティーテンダー。") for s in speeches))
            blob = pack["text"] + " " + " ".join(speeches)
            self.assertNotRegex(blob, r"(?i)(?<![\w])teatender(?![\w\s])|(?<![\w\s])teatender(?![\w])")
            self.assertNotIn("teatender", blob.lower().replace("tea tender", ""))

    def test_opening_has_topic_lottery_off(self):
        s = FreeTalkSession(self.snap, lang="ja", llm="mock", lottery=False, cost_mode="free")
        q = s.start()
        self.assertIn(self.snap["title"], q["text"])
        self.assertTrue(
            "今日の話題" in q["text"] or "きょうの話" in q["text"] or "きょうの話題" in q["text"]
        )
        self.assertNotIn("どんな音", q["text"])
        self.assertEqual(s.opening_stage, "done")
        # 自発名乗りはまだ採用できる
        from tests.freetalk_helpers import give_name
        give_name(s, "ゆき")
        self.assertEqual(s.guest_name, "ゆき")


class SttLangFreeModeTests(unittest.TestCase):
    def test_ja_stt_hint_on_packs(self):
        s = FreeTalkSession(
            topics.load_snapshot()["topics"][0],
            lang="ja", llm="mock", lottery=False, cost_mode="free",
        )
        pack = s.start()
        self.assertEqual(pack.get("stt_lang"), "ja-JP")
        self.assertEqual(pack.get("lang"), "ja")


class PlayJsSayTextTests(unittest.TestCase):
    def test_client_normalizes_tea_tender(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("tea\\s*tender", js)
        self.assertIn("Tea Tender", js)
        self.assertIn("티텐더", js)


if __name__ == "__main__":
    unittest.main()
