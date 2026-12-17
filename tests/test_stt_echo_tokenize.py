"""Phase 0: isEcho 作り直し + 日本語 tokenizeHint（レビュー再現ケース）。"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from speech.echo import is_echo, tokenize_hint  # noqa: E402


# レビュー C1 の司会セリフ風サンプル
HOST_OPEN = "こんばんは。夜の時間に、少しだけお付き合いください。"
HOST_Q1 = "いま、そこはどんな音がしますか？"
HOST_STOVE = "ストーブの音って、なんだか落ち着きますよね。どんな音がしますか？"


class EchoRewriteCases(unittest.TestCase):
    """捨ててはいけない答え / 捨ててよいフルエコー。"""

    def test_review_must_keep_short_and_borrowed_answers(self):
        recent = [HOST_OPEN, HOST_Q1, HOST_STOVE]
        cur = HOST_STOVE
        keep = [
            "そうですね",
            "そう",
            "ストーブの音",
            "ストーブの音がします",
            "ストーブの音です",
            "風の音がします",
            "どんな場面",
            "学生のころの曲",
            "はい",
            "うん",
            "冬の音",
            "頭部の音",
        ]
        for g in keep:
            self.assertFalse(
                is_echo(g, cur, recent),
                f"should KEEP guest utterance: {g!r}",
            )

    def test_near_verbatim_host_line_is_echo(self):
        cur = HOST_STOVE
        recent = [HOST_Q1, HOST_STOVE]
        # 司会の文をほぼそのまま拾った場合だけエコー
        self.assertTrue(is_echo(HOST_STOVE, cur, recent))
        self.assertTrue(is_echo(HOST_STOVE.replace("。", ""), cur, recent))

    def test_only_compares_cur_and_previous(self):
        # 古いセリフに含まれる短い句は、比較対象外なので通す
        old = "学生のころの曲を毎朝聞いていました。"
        cur = "今日の空はどう見えますか？"
        recent = [old, "別の一文です。", cur]
        self.assertFalse(is_echo("学生のころの曲", cur, recent))

    def test_short_under_6_never_echo(self):
        cur = "そうですね、わかります。"
        self.assertFalse(is_echo("そう", cur, [cur]))
        self.assertFalse(is_echo("はい", cur, [cur]))


class TokenizeHintJa(unittest.TestCase):
    def test_keeps_chōon_inside_katakana(self):
        tokens = tokenize_hint("ストーブの音って、なんだか落ち着きますよね")
        self.assertIn("ストーブ", tokens)
        # 「ー」で割れて「スト」「ブ」にならない
        self.assertNotIn("スト", tokens)
        self.assertTrue("ストーブ" in "".join(tokens))

    def test_kanji_and_katakana_runs(self):
        tokens = tokenize_hint("暖かい部屋のストーブ")
        self.assertIn("ストーブ", tokens)
        self.assertIn("部屋", tokens)
        self.assertIn("暖かい", tokens)

    def test_play_js_mirrors_tokenize_and_echo(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("isNearFullContainmentEcho", js)
        self.assertIn("echoCompareTargets", js)
        self.assertIn("[ァ-ヶー]{2,}", js)
        self.assertIn("[一-龥]{2,}[ぁ-ん]{0,3}", js)
        self.assertNotIn("fuzzyAgainst", js)
        self.assertIn("BARGE_FADE_MS = 80", js)
        self.assertIn("RING_BUFFER_MS", js)
        self.assertIn("STALL_HIGH_RMS_MS", js)
        self.assertIn("play-and-record", js)
        self.assertIn("gemini_live", js)
        self.assertIn("echo_drops", js)


class SttAccuracyScoreWithNewTokenize(unittest.TestCase):
    def _score(self, transcript, confidence, hint_text):
        conf = 0.5 if confidence is None else float(confidence)
        hints = tokenize_hint(hint_text)
        norm = re.sub(r"\s+", "", (transcript or "").lower())
        boost = 0.0
        for w in hints:
            if len(w) >= 2 and w in norm:
                boost += 0.12
        return conf + min(0.36, boost)

    def test_stove_beats_tobu_when_host_said_stove(self):
        hint = "ストーブの音って、なんだか落ち着きますよね。どんな音がしますか？"
        stove = self._score("ストーブの音", 0.70, hint)
        tobu = self._score("東部の音", 0.72, hint)
        self.assertGreater(stove, tobu)


if __name__ == "__main__":
    unittest.main()
