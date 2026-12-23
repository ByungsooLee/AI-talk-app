"""入力ゲート（確度・RMS・短片段）と開口の名乗り廃止。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import topics  # noqa: E402
from freetalk import FreeTalkSession  # noqa: E402
from freetalk import lottery_topics  # noqa: E402
from freetalk.prompts import FIXED_OPENING_HINT, SYSTEM_PROMPT  # noqa: E402
from speech.input_gate import (  # noqa: E402
    classify_rms,
    clarify_line,
    evaluate_input_gate,
    is_too_short_utterance,
)


class InputGateDecisionTests(unittest.TestCase):
    def test_empty_reject(self):
        r = evaluate_input_gate("")
        self.assertEqual(r["decision"], "reject")
        self.assertEqual(r["reason"], "empty")

    def test_one_char_hold(self):
        r = evaluate_input_gate("イ")
        self.assertEqual(r["decision"], "hold")
        self.assertEqual(r["reason"], "too_short")
        self.assertTrue(is_too_short_utterance("イ"))
        self.assertTrue(is_too_short_utterance("D"))

    def test_flat_noise_reject(self):
        # 高平均・低レンジ → 地下鉄走行音など
        rms = {"samples": 20, "min": 0.11, "max": 0.14, "avg": 0.125}
        self.assertEqual(classify_rms(rms), "flat_noise")
        r = evaluate_input_gate("次は渋谷です", confidence=0.9, rms=rms)
        self.assertEqual(r["decision"], "reject")
        self.assertEqual(r["reason"], "flat_noise")
        self.assertFalse(r["clarify"])

    def test_no_voice_energy_reject(self):
        rms = {"samples": 10, "min": 0.001, "max": 0.01, "avg": 0.005}
        r = evaluate_input_gate("何か言った", confidence=0.8, rms=rms)
        self.assertEqual(r["decision"], "reject")
        self.assertEqual(r["reason"], "no_voice_energy")

    def test_speech_like_accept(self):
        rms = {"samples": 15, "min": 0.01, "max": 0.22, "avg": 0.08}
        self.assertEqual(classify_rms(rms), "speech_like")
        r = evaluate_input_gate("昨日海に行ったんだ", confidence=0.82, rms=rms)
        self.assertEqual(r["decision"], "accept")
        self.assertEqual(r["reason"], "ok")

    def test_low_confidence_clarify_once(self):
        rms = {"samples": 12, "min": 0.02, "max": 0.18, "avg": 0.07}
        r = evaluate_input_gate("うーん", confidence=0.2, rms=rms, clarify_count=0)
        self.assertEqual(r["decision"], "reject")
        self.assertEqual(r["reason"], "low_confidence")
        self.assertTrue(r["clarify"])
        r2 = evaluate_input_gate("うーん", confidence=0.2, rms=rms, clarify_count=1)
        self.assertFalse(r2["clarify"])

    def test_unknown_rms_no_conf_accepts_normal(self):
        r = evaluate_input_gate("きょうは晴れですね", confidence=None, rms=None)
        self.assertEqual(r["decision"], "accept")

    def test_clarify_lines(self):
        self.assertIn("聞き取れ", clarify_line("ja"))
        self.assertIn("catch", clarify_line("en").lower())
        self.assertTrue(clarify_line("ko"))


class OpeningNoNameAskTests(unittest.TestCase):
    def test_intro_has_no_name_invite(self):
        for lang in ("ja", "en", "ko"):
            intro = lottery_topics.intro_lines(lang)
            blob = intro["text"]
            self.assertNotIn("名乗って", blob)
            self.assertNotIn("呼び名", blob)
            self.assertNotIn("what should I call", blob.lower())
            self.assertNotIn("호칭", blob)
            self.assertEqual(intro.get("name_invite") or "", "")
            self.assertTrue(intro.get("first_question"))

    def test_name_nudge_empty(self):
        for lang in ("ja", "en", "ko"):
            self.assertEqual(lottery_topics.name_nudge(lang), "")

    def test_start_opens_with_topic_question(self):
        snap = topics.load_snapshot()["topics"][0]
        s = FreeTalkSession(snap, lang="ja", llm="mock", lottery=False, cost_mode="free")
        pack = s.start()
        self.assertEqual(pack.get("opening_stage"), "done")
        self.assertEqual(s.opening_stage, "done")
        text = pack.get("text") or ""
        self.assertNotIn("ティーテンダー。", text)
        self.assertIn("十分", text)
        self.assertNotIn("名乗って", text)
        self.assertNotIn("呼び名を一言", text)
        self.assertIn(snap["title"], text)
        self.assertRegex(text, r"[？?]")
        speeches = [e["text"] for e in pack["events"] if e.get("kind") == "speech"]
        self.assertGreaterEqual(len(speeches), 2)
        self.assertFalse(any((t or "").strip() == "ティーテンダー。" for t in speeches))
        self.assertIn("AIが司会", speeches[0])
        self.assertFalse(any("名乗って" in (t or "") for t in speeches))

    def test_first_guest_utterance_is_normal_conversation(self):
        snap = topics.load_snapshot()["topics"][0]
        s = FreeTalkSession(snap, lang="ja", llm="mock", lottery=False, cost_mode="free")
        s.start()
        # 名乗りではない普通の返答 → 名前聞き直しに入らない
        pack = s.next_chunk(listener="学生のころよく聴いてた曲があります")
        host = pack.get("text") or ""
        self.assertNotIn("呼び名を一言", host)
        self.assertNotIn("名乗って", host)
        self.assertEqual(s.opening_stage, "done")
        listeners = [t for t in s.turns if t.get("role") == "listener"]
        self.assertEqual(listeners[-1]["text"], "学生のころよく聴いてた曲があります")

    def test_silence_does_not_ask_name(self):
        s = FreeTalkSession(
            topics.load_snapshot()["topics"][0],
            lang="ja", llm="mock", lottery=False, cost_mode="free",
        )
        s.start()
        nudge = s.next_chunk(silence=True)
        blob = nudge.get("text") or ""
        self.assertNotIn("呼び名を一言", blob)
        self.assertNotIn("名乗って", blob)

    def test_prompt_no_name_ask_and_gate_rules(self):
        self.assertIn("Do NOT ask the guest their name", SYSTEM_PROMPT)
        self.assertIn("Never invent a reply as if you understood", SYSTEM_PROMPT)
        self.assertIn("Do not stack questions", SYSTEM_PROMPT)
        for lang, hint in FIXED_OPENING_HINT.items():
            self.assertNotIn("名乗り依頼", hint)
            self.assertNotIn("name invite", hint.lower())
            self.assertIn("第一" if lang == "ja" else ("first" if lang == "en" else "첫"), hint)

    def test_play_js_wires_gate_and_export(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn("evaluateInputGate", js)
        self.assertIn("downloadGateJson", js)
        self.assertIn("downloadGateCsv", js)
        self.assertIn("sttGateLog", js)
        self.assertIn("GATE_CONFIDENCE_REJECT", js)
        self.assertIn("flat_noise", js)
        self.assertIn("gateDownloadJson", html)
        self.assertIn("gateDownloadCsv", html)
        self.assertIn("聞き取りログ", html)
        # 音声本体を保存しない旨
        self.assertIn("マイク音声は保存しません", html)


if __name__ == "__main__":
    unittest.main()
