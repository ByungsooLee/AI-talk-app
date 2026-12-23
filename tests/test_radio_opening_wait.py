"""ラジオ開口・意見待ち・料金欄の一貫性（モックのみ）。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk import FreeTalkSession  # noqa: E402
from freetalk import lottery_topics  # noqa: E402
from freetalk.prompts import JINGLE_URL, JINGLE_WAIT_SEC, DEFAULT_INVITE_WAIT_SEC  # noqa: E402


class RadioOpeningTests(unittest.TestCase):
    def setUp(self):
        self.topic = {
            "id": "warmup", "title": "雑談", "summary": "",
            "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
            "source": "warmup",
        }

    def test_jingle_is_dandy_48(self):
        self.assertIn("jingle_dandy_a", JINGLE_URL)
        self.assertAlmostEqual(JINGLE_WAIT_SEC, 4.8, places=1)
        self.assertEqual(DEFAULT_INVITE_WAIT_SEC, 6)

    def test_intro_langs_plain(self):
        for lang in ("ja", "en", "ko"):
            intro = lottery_topics.intro_lines(lang)
            self.assertTrue(intro["invite"])
            self.assertEqual(lottery_topics.title_call(lang), "")
            self.assertTrue(lottery_topics.intro_greeting(lang))
            self.assertTrue(lottery_topics.first_question(lang))
            self.assertTrue(lottery_topics.warn_lottery_line(lang))

    def test_guest_name_in_llm_payload_path(self):
        sess = FreeTalkSession(self.topic, lang="ja", llm="mock", lottery=True)
        sess.start()
        from tests.freetalk_helpers import give_name
        give_name(sess, "ゆき")
        self.assertEqual(sess.guest_name, "ゆき")
        # 以降のモック生成でも guest_name がセッションに残る
        r = sess.next_chunk(listener="鳥の声がします")
        self.assertEqual(r.get("guest_name"), "ゆき")


class InviteWaitHtmlTests(unittest.TestCase):
    def test_set_window_defaults(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn('id="setWindow"', html)
        self.assertIn('max="30"', html)
        self.assertIn('min="6"', html)
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn('window: "6"', js)
        self.assertIn("waitInviteWindow", js)
        self.assertIn("syncCostModeFields", js)
        self.assertIn("jingle_dandy_a", js)


if __name__ == "__main__":
    unittest.main()
