"""isEcho：ほぼ全文一致のみ。短い答え・部分フレーズは捨てない + 日本語 tokenizeHint。"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from speech.echo import is_echo, tokenize_hint  # noqa: E402


HOST_OPEN = "こんばんは。夜の時間に、少しだけお付き合いください。"
HOST_Q1 = "いま、そこはどんな音がしますか？"
HOST_STOVE = "ストーブの音って、なんだか落ち着きますよね。どんな音がしますか？"
HOST_CHOICE = "いま聴き直すと、昔と同じ気持ちになりますか？ それとも違う感じですか？"
HOST_CHANGE = "昔と今で、その曲を聴いたときの受け取り方はどう変わりましたか？"
HOST_OVERLAP = "あのころの曲と今の暮らし、重なるところは何かありますか？"
HOST_ARU = "学生のころよく聴いてた曲、ありますか？"


class EchoRewriteCases(unittest.TestCase):
    def test_short_and_partial_are_kept(self):
        # C3: 部分フレーズ・短い答えは文字列で捨てない
        self.assertFalse(is_echo("違う感じ", HOST_CHOICE, [HOST_CHOICE]))
        self.assertFalse(is_echo("変わった", HOST_CHANGE, [HOST_CHANGE]))
        self.assertFalse(is_echo("重なるところ", HOST_OVERLAP, [HOST_OVERLAP]))
        self.assertFalse(is_echo("あるよ", HOST_ARU, [HOST_ARU]))
        self.assertFalse(is_echo("ある", HOST_ARU, [HOST_ARU]))
        self.assertFalse(is_echo("same", "Same feeling, or different?", ["Same feeling, or different?"]))
        self.assertFalse(is_echo("YES", "Do you still feel the same?", ["Do you still feel the same?"]))

    def test_near_verbatim_host_line_is_echo(self):
        cur = HOST_STOVE
        recent = [HOST_Q1, HOST_STOVE]
        self.assertTrue(is_echo(HOST_STOVE, cur, recent))
        self.assertTrue(is_echo(HOST_STOVE.replace("。", ""), cur, recent))

    def test_short_host_substring_kept(self):
        recent = [HOST_OPEN, HOST_Q1, HOST_STOVE]
        cur = HOST_STOVE
        # 短い部分フレーズ（正規化後 <8）はゲスト答えとして残す
        self.assertFalse(is_echo("ストーブの音", cur, recent))
        # 連続 ≥8 字のホスト断片は TTS 漏れとしてエコー
        self.assertTrue(is_echo("どんな音がしますか", cur, recent))

    def test_guest_elaboration_kept(self):
        recent = [HOST_OPEN, HOST_Q1, HOST_STOVE]
        cur = HOST_STOVE
        keep = [
            "風の音がします",
            "学生のころ毎朝ストーブの音を聞いてました",
            "冬の朝はストーブをつけてから勉強してた",
        ]
        for g in keep:
            self.assertFalse(is_echo(g, cur, recent), f"should KEEP guest utterance: {g!r}")

    def test_short_ack_not_in_host_kept(self):
        cur = HOST_STOVE
        self.assertFalse(is_echo("そう", cur, [cur]))
        self.assertFalse(is_echo("はい", cur, [cur]))

    def test_choice_option_protected(self):
        # 選択肢そのものは保護（ほぼ全文一致でも通す）
        host = "いま同じ気持ちになりますか？それとも違う感じですか？"
        # 「違う感じですか」はホスト側語なので短い「違う感じ」は保護
        self.assertFalse(is_echo("違う感じ", host, [host]))

    def test_compares_recent_window_not_ancient(self):
        ancient = "学生のころの曲を毎朝聞いていました。"
        cur = "今日の空はどう見えますか？"
        mid = "みっつ目の文章はここまで続いています。"
        recent = [ancient, "ひとつ目の文です。", "ふたつ目の文です。", mid, cur]
        self.assertFalse(is_echo("学生のころの曲", cur, recent, limit=4))
        self.assertTrue(is_echo(mid, cur, recent, limit=4))


class TokenizeHintJa(unittest.TestCase):
    def test_keeps_chōon_inside_katakana(self):
        tokens = tokenize_hint("ストーブの音って、なんだか落ち着きますよね")
        self.assertIn("ストーブ", tokens)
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
        self.assertIn("AI_SPEAK_GATE_END_MS = 900", js)
        self.assertIn("awaitingGuest", js)
        self.assertIn("echo_drops", js)
        self.assertIn("rebuildRecAfterGate", js)
        self.assertIn('voicebarge: "0"', js)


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
