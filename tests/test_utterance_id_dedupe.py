"""Server utterance_id dedupe + supersede (PR #26 / #25 coordination)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk import FreeTalkSession  # noqa: E402

TOPIC = {
    "id": "t_uid",
    "title": "机のマグカップに刺さった鉛筆",
    "summary": "",
    "viewpoints": [], "questions": [], "tags": [], "neta": [],
    "source": "notion",
}


class UtteranceIdDedupeTests(unittest.TestCase):
    def test_same_utterance_id_not_double_appended(self):
        s = FreeTalkSession(TOPIC, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどり", utterance_id="u1")
        before = len([t for t in s.turns if t.get("role") == "listener"])
        s.next_chunk(listener="みどり", utterance_id="u1")
        after = len([t for t in s.turns if t.get("role") == "listener"])
        self.assertEqual(before, after)

    def test_same_short_text_different_ids_both_kept(self):
        s = FreeTalkSession(TOPIC, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどり", utterance_id="name")
        s.next_chunk(listener="同じ", utterance_id="a1")
        # ホストが返したあと、別質問への同じ短答
        s.next_chunk(listener="同じ", utterance_id="a2")
        listeners = [t for t in s.turns if t.get("role") == "listener" and t.get("text") == "同じ"]
        self.assertEqual(len(listeners), 2)
        self.assertEqual({t.get("utterance_id") for t in listeners}, {"a1", "a2"})

    def test_supersede_drops_cancelled_guest_and_host(self):
        s = FreeTalkSession(TOPIC, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        s.next_chunk(listener="みどり", utterance_id="name")
        s.next_chunk(listener="最初の答え", utterance_id="u_old")
        self.assertTrue(any(t.get("utterance_id") == "u_old" for t in s.turns))
        s.next_chunk(
            listener="最初の答え 追加の一言",
            utterance_id="u_new",
            supersedes="u_old",
        )
        self.assertFalse(any(t.get("utterance_id") == "u_old" for t in s.turns))
        self.assertTrue(any(
            t.get("role") == "listener" and t.get("utterance_id") == "u_new"
            for t in s.turns
        ))
        self.assertIn("追加の一言", s._last_listener())


if __name__ == "__main__":
    unittest.main()
