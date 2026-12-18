"""SYSTEM_PROMPT 会話品質ルール（Mimi 由来の品質のみ・概念語は入れない）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk.prompts import SYSTEM_PROMPT  # noqa: E402

# ベースライン（この差分前の main tip）付近の文字数。大幅肥大を防ぐ。
_PROMPT_SOFT_MAX = 24000


class ConversationQualityPromptTests(unittest.TestCase):
    def test_praise_flattery_ban(self):
        self.assertIn("素敵ですね", SYSTEM_PROMPT)
        self.assertIn("深いですね", SYSTEM_PROMPT)
        self.assertIn("That's wonderful", SYSTEM_PROMPT)
        self.assertIn("That's so deep", SYSTEM_PROMPT)
        self.assertIn("멋지네요", SYSTEM_PROMPT)
        self.assertIn("깊네요", SYSTEM_PROMPT)
        self.assertIn("say plainly when you do not know", SYSTEM_PROMPT)

    def test_preserve_guest_reframing(self):
        self.assertIn("Preserve the guest's exact reframing", SYSTEM_PROMPT)
        self.assertIn("UPDATED wording", SYSTEM_PROMPT)
        self.assertIn("わざわざ", SYSTEM_PROMPT)
        self.assertIn("[ja reframing GOOD", SYSTEM_PROMPT)
        self.assertIn("人に合わせなくて済む", SYSTEM_PROMPT)

    def test_stop_digging_and_hesitation(self):
        self.assertIn("KNOW WHEN TO STOP DIGGING", SYSTEM_PROMPT)
        self.assertIn("分からない", SYSTEM_PROMPT)
        self.assertIn("パス", SYSTEM_PROMPT)
        self.assertIn("I don't know", SYSTEM_PROMPT)
        self.assertIn("pass", SYSTEM_PROMPT)
        self.assertIn("모르겠어요", SYSTEM_PROMPT)
        self.assertIn("at most 2 short candidates", SYSTEM_PROMPT)
        self.assertIn("laughter or voice/tone", SYSTEM_PROMPT)

    def test_non_preachy_anti_harm(self):
        self.assertIn("without unsolicited advice", SYSTEM_PROMPT)
        self.assertIn("Never side with attacks", SYSTEM_PROMPT)
        self.assertIn("その考えのどこが気になりましたか", SYSTEM_PROMPT)
        self.assertIn("What part of that stood out to you?", SYSTEM_PROMPT)
        self.assertIn("그 생각에서 어떤 점이 걸렸나요?", SYSTEM_PROMPT)
        self.assertIn("Non-judgmental", SYSTEM_PROMPT)

    def test_bereavement_boundary(self):
        self.assertIn("Bereavement / illness / trauma", SYSTEM_PROMPT)
        self.assertIn("話してくださって、ありがとうございます", SYSTEM_PROMPT)
        self.assertIn("Thank you for sharing that.", SYSTEM_PROMPT)
        self.assertIn("이야기해 주셔서 감사합니다", SYSTEM_PROMPT)

    def test_closing_specificity(self):
        self.assertIn("人間はみんな", SYSTEM_PROMPT)
        self.assertIn("everyone feels that way", SYSTEM_PROMPT)
        self.assertIn("keep THEIR concrete expression", SYSTEM_PROMPT)

    def test_no_mimi_concept_leak(self):
        blob = SYSTEM_PROMPT
        for banned in (
            "ミミ",
            "バーテンダー",
            "bartender",
            "tea relay",
            "ラストオーダー",
            "next guest",
            "10 stages",
            "[SETUP]",
            "[DIG]",
            "[RECORD]",
            "Mode X",
            "pre-recorded consent",
        ):
            self.assertNotIn(banned, blob, banned)

    def test_teatender_identity_intact(self):
        self.assertIn("ティーテンダー", SYSTEM_PROMPT)
        self.assertIn("Tea Tender", SYSTEM_PROMPT)
        self.assertIn("티텐더", SYSTEM_PROMPT)
        self.assertIn("OUTPUT: JSON only", SYSTEM_PROMPT)
        self.assertIn("unclear_word", SYSTEM_PROMPT)
        self.assertIn("wrap_hint", SYSTEM_PROMPT)
        self.assertIn("OPENING: The APP already plays jingle", SYSTEM_PROMPT)

    def test_prompt_size_reasonable(self):
        n = len(SYSTEM_PROMPT)
        self.assertLess(n, _PROMPT_SOFT_MAX, f"SYSTEM_PROMPT grew too large: {n}")
        self.assertGreater(n, 15000)


if __name__ == "__main__":
    unittest.main()
