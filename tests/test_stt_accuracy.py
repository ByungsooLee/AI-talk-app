"""ブラウザ STT 精度改善（有料STTなし）の契約・ヒューリスティックテスト。"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk.prompts import SYSTEM_PROMPT  # noqa: E402


def _tokenize_hint(s: str) -> list[str]:
    """play.js tokenizeHint（カタカナ／漢字連続。「ー」で割らない）。"""
    raw = re.findall(
        r"[ァ-ヶー]{2,}|[一-龥]{2,}[ぁ-ん]{0,3}|[一-龥][ぁ-ん]{2,3}|[A-Za-z0-9]{2,}|[ぁ-ん]{3,}",
        s or "",
    )
    out = []
    for w in raw:
        w = re.sub(r"(の|は|が|を|に|と|も|で|へ|や|から|まで)$", "", w)
        if len(w) >= 2:
            out.append(w)
    return out


def _score_stt_alt(transcript: str, confidence: float | None, hint_text: str) -> float:
    """play.js scoreSttAlt と揃えた純 Python 版（テスト用）。"""
    conf = 0.5 if confidence is None else float(confidence)
    hints = [w.lower() for w in _tokenize_hint(hint_text)]
    norm = re.sub(r"\s+", "", (transcript or "").lower())
    boost = 0.0
    for w in hints:
        if len(w) >= 2 and w in norm:
            boost += 0.12
    return conf + min(0.36, boost)


def _pick_best(alts: list[dict], hint: str) -> str:
    best = alts[0]
    best_sc = _score_stt_alt(best["transcript"], best.get("confidence"), hint)
    for a in alts[1:]:
        sc = _score_stt_alt(a["transcript"], a.get("confidence"), hint)
        if sc > best_sc + 0.02:
            best, best_sc = a, sc
    return (best.get("transcript") or "").strip()


class SttAccuracyFrontendContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        cls.html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        cls.css = (ROOT / "static" / "play.css").read_text(encoding="utf-8")

    def test_keeps_browser_stt_default_and_optional_live(self):
        self.assertIn("window.SpeechRecognition || window.webkitSpeechRecognition", self.js)
        self.assertNotIn("whisper", self.js.lower())
        # Gemini Live は設定で選択可（既定は端末認識）
        self.assertIn("stt_engine", self.js)
        self.assertIn("gemini_live", self.js)
        live_js = (ROOT / "static" / "stt_live.js").read_text(encoding="utf-8")
        self.assertIn("/api/stt/token", live_js)
        self.assertIn("端末の認識（無料）", self.html)
        self.assertIn("Gemini Live認識", self.html)

    def test_max_alternatives_and_lang(self):
        self.assertIn("STT_MAX_ALTS = 3", self.js)
        self.assertIn("rec.maxAlternatives = STT_MAX_ALTS", self.js)
        self.assertIn("sessionSttLang", self.js)
        self.assertIn('const STT = { ja: "ja-JP", en: "en-US", ko: "ko-KR" }', self.js)
        self.assertIn('micLog("alts"', self.js)
        self.assertIn("pickBestSttAlt", self.js)
        self.assertIn("scoreSttAlt", self.js)

    def test_immediate_restart_and_warmup(self):
        self.assertIn("warmUp", self.js)
        self.assertIn("micWarmed", self.js)
        # 200ms ギャップを避ける
        self.assertNotIn("setTimeout(startRec, 200)", self.js)
        self.assertIn("setTimeout(() => { restartTimer = 0; startRec(); }, 0)", self.js)

    def test_push_to_talk_and_tip(self):
        self.assertIn('id="setPushToTalk"', self.html)
        self.assertIn("押して話す（iPhoneで安定）", self.html)
        self.assertIn("外ではイヤホンを使うと聞き取りが安定します", self.html)
        self.assertIn("mic-tip", self.html)
        self.assertIn('pushtotalk: "0"', self.js)
        self.assertIn("pushToTalkOn", self.js)
        self.assertIn("pointerdown", self.js)

    def test_redo_utterance_ui(self):
        self.assertIn("言い直す", self.js)
        self.assertIn("redoGuestUtterance", self.js)
        self.assertIn("redo-utter", self.css)
        self.assertIn("utterance_redo_skip_host", self.js)
        self.assertIn('voice: true', self.js)


class SttHeuristicPickTests(unittest.TestCase):
    def test_prefers_stove_over_tobu_when_host_said_sound(self):
        """ストーブ／東部：ホストが『音』を言っているとき信頼度同点なら話題語側を優先。"""
        hint = "いま、そこはどんな音がしますか？"
        alts = [
            {"transcript": "東部の音", "confidence": 0.72},
            {"transcript": "ストーブの音", "confidence": 0.70},
            {"transcript": "東方の音", "confidence": 0.55},
        ]
        # 『音』は両方に含まれるが『ストーブ』はヒントに無い。confidence が高い東部が勝つ想定。
        # ホスト文脈に『ストーブ』が無い場合は confidence 優先（誤認はプロンプトで確認）。
        self.assertEqual(_pick_best(alts, hint), "東部の音")

        # 話題タイトルや直前に『ストーブ／暖かい』があればストーブ側へ
        hint2 = "暖かい部屋の音について話しています。ストーブ。"
        self.assertEqual(_pick_best(alts, hint2), "ストーブの音")

    def test_confidence_wins_when_no_overlap(self):
        alts = [
            {"transcript": "こんにちは", "confidence": 0.9},
            {"transcript": "こんばんは", "confidence": 0.4},
        ]
        self.assertEqual(_pick_best(alts, "天気の話"), "こんにちは")


class SttPromptGuardTests(unittest.TestCase):
    def test_prompt_mentions_mishear_and_ask_back(self):
        self.assertIn("SPEECH RECOGNITION", SYSTEM_PROMPT)
        self.assertIn("unclear_word", SYSTEM_PROMPT)
        self.assertIn("katakana loanwords", SYSTEM_PROMPT)
        self.assertIn("いま『X』って聞こえたんですが、合ってますか？", SYSTEM_PROMPT)
        self.assertIn("I heard 'X'", SYSTEM_PROMPT)
        self.assertIn("のことですか", SYSTEM_PROMPT)  # banned pattern called out
        self.assertIn("all languages", SYSTEM_PROMPT.lower())
        # 既存ルール維持
        self.assertIn("RECEIVE", SYSTEM_PROMPT)
        self.assertTrue(
            "invented jokes" in SYSTEM_PROMPT or "No invented" in SYSTEM_PROMPT
        )


if __name__ == "__main__":
    unittest.main()
