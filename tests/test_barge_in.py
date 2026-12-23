"""Barge-in（ゲスト発話でホスト TTS を止める）の静的・サーバ契約テスト。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import topics  # noqa: E402
from freetalk import FreeTalkSession  # noqa: E402
from speech import BrowserSTTHint  # noqa: E402


class BargeInFrontendContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        cls.html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        cls.css = (ROOT / "static" / "play.css").read_text(encoding="utf-8")

    def test_default_off_headphones_toggle(self):
        # C3: スピーカー既定は割り込みOFF。イヤホン使用中トグルでON。
        self.assertIn('voicebarge: "0"', self.js)
        self.assertIn('id="setVoiceBarge"', self.html)
        self.assertIn('id="setSens"', self.html)
        self.assertIn("イヤホン使用中", self.html)
        self.assertIn("既定オフ", self.html)
        self.assertIn('sens: "5"', self.js)
        self.assertIn("rebuildRecAfterGate", self.js)
        self.assertIn("AI_SPEAK_GATE_END_MS = 900", self.js)

    def test_vad_min_duration_and_fade(self):
        self.assertIn("BARGE_VAD_MS = 300", self.js)
        self.assertIn("BARGE_FADE_MS = 80", self.js)
        self.assertIn("fadeMs: BARGE_FADE_MS", self.js)
        self.assertIn("echoCancellation: true", self.js)
        self.assertIn("noiseSuppression: true", self.js)
        self.assertIn("autoGainControl: true", self.js)

    def test_listening_cue_no_extra_tts_string_path(self):
        self.assertIn('LISTENING_CUE = "うん、聞いてます"', self.js)
        self.assertIn("showListeningCue", self.js)
        self.assertIn("listening-cue", self.css)
        # 割り込み時は Voice.speak でキュー文言を読まない（UI のみ）
        self.assertNotRegex(
            self.js,
            r"Voice\.speak\(\s*LISTENING_CUE|Voice\.speak\(\s*[\"']うん、聞いてます",
        )

    def test_stops_hum_and_sfx_on_barge(self):
        # onSpeechStart 先頭で hum / 全 SFX を止める
        idx = self.js.index("function onSpeechStart")
        body = self.js[idx : idx + 900]
        self.assertIn('stopHum("guest_speech")', body)
        self.assertIn("Mixer.stopSfx()", body)
        self.assertIn("Voice.stop({ fadeMs: BARGE_FADE_MS })", body)

    def test_cut_does_not_replay_remaining_speech_events(self):
        # performChunk は cutPending / cut で残り speech を捨てる
        self.assertIn("if (S.cutPending) return { cut: true }", self.js)
        self.assertIn('if (res === "cut") return { cut: true }', self.js)


class SttPerSceneModeReport(unittest.TestCase):
    """シーンモード別 STT 設定の現状報告用アサーション（エンジンは変更しない）。"""

    def test_browser_stt_hint(self):
        h = BrowserSTTHint().to_dict()
        self.assertEqual(h["provider"], "web_speech_api")
        self.assertEqual(h["lang"], "ja-JP")

    def test_all_scene_modes_share_same_stt_stack(self):
        """
        シーンプリセット（practice/daily/gachi/device/custom）は
        cost_mode / LLM / TTS のみ変え、STT エンジンは⚙の共通設定:
          - 既定: ブラウザ Web Speech API (SpeechRecognition)
          - 任意: Gemini Live（無料枠）— シーン別には切り替えない
          - 言語ヒント: UI 言語に追従 (ja-JP / en-US / ko-KR)
          - マイク制約 (VAD/getUserMedia): echoCancellation/noiseSuppression/autoGainControl=true
        """
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn('const STT = { ja: "ja-JP", en: "en-US", ko: "ko-KR" }', js)
        self.assertIn("window.SpeechRecognition || window.webkitSpeechRecognition", js)
        # STT エンジンはシーンプリセットではなく⚙（stt_engine）で選ぶ
        self.assertIn("stt_engine", js)
        self.assertNotIn("stt_provider", js)
        for p in ("practice", "daily", "gachi", "device", "custom"):
            # シーン定義ブロックにエンジン強制が無いこと（文字列の素朴チェック）
            self.assertNotIn(f'id: "{p}",\n      stt', js)
        for lang, hint in (("ja", "ja-JP"), ("en", "en-US"), ("ko", "ko-KR")):
            s = FreeTalkSession(
                topics.load_snapshot()["topics"][0],
                lang=lang, llm="mock", lottery=False, cost_mode="free",
            )
            pack = s.start()
            self.assertEqual(pack.get("stt_lang"), hint)
            self.assertEqual(pack.get("lang"), lang)

    def test_free_only_ja_uses_ja_jp_hint(self):
        """free-only ja で『ストーブ』→『東部』誤認しうるのはブラウザ STT（ja-JP）側。"""
        s = FreeTalkSession(
            topics.load_snapshot()["topics"][0],
            lang="ja", llm="mock", lottery=False, cost_mode="free",
        )
        pack = s.start()
        self.assertEqual(pack.get("stt_lang"), "ja-JP")
        self.assertEqual(BrowserSTTHint().provider, "web_speech_api")


class BargeCutServerReply(unittest.TestCase):
    def test_guest_turn_after_host_does_not_repeat_opening(self):
        """ゲスト発話後のホスト返答はゲスト内容への応答であり、開口全文の再読ではない。"""
        s = FreeTalkSession(
            topics.load_snapshot()["topics"][0],
            lang="ja", llm="mock", lottery=False, cost_mode="free",
        )
        open_pack = s.start()
        open_text = open_pack.get("text") or ""
        named = s.next_chunk(listener="ゆき")
        reply = s.next_chunk(listener="ストーブの音が好きです")
        self.assertNotEqual(reply.get("text"), open_text)
        # 開口の長い固定文を丸ごと繰り返さない
        self.assertNotIn("名乗ってください", reply.get("text") or "")
        self.assertTrue(reply.get("text"))
        self.assertGreaterEqual(named.get("chunk_index") or 0, 1)


if __name__ == "__main__":
    unittest.main()
