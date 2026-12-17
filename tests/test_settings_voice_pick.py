"""設定の再編と Gemini/Chirp 声ピッカー。"""
import json
import sys
import threading
import unittest
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import voice  # noqa: E402


class SettingsReorgHtml(unittest.TestCase):
    def test_six_sections_and_single_voice_place(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        for label in ("基本", "演出", "試す", "詳細", "使い方を選ぶ", "細かく設定する"):
            self.assertIn(label, html)
        for sid in ("secBasic", "secLlm", "secVoice", "secFx", "secTry", "advanced", "fineTune", "scenePresets"):
            self.assertIn(f'id="{sid}"', html)
        # 声セレクトは setVoice が1つ（無料）+ ttsPaid。重複の「読み上げの声」は無い
        self.assertEqual(html.count('id="setVoice"'), 1)
        self.assertEqual(html.count('id="ttsPaid"'), 1)
        self.assertIn('id="geminiVoiceList"', html)
        self.assertIn('id="chirpVoiceList"', html)
        # 開始画面は最小（話題は⚙）
        setup = html.split('id="setup"', 1)[1].split('id="stage"', 1)[0]
        self.assertIn('id="setupLang"', setup)
        self.assertIn('id="setupCostMode"', setup)
        self.assertIn('id="startBtn"', setup)
        self.assertNotIn('id="setupTopic"', setup)
        self.assertIn('id="setupTopic"', html)  # ⚙側へ移動
        self.assertIn('id="secBasic" open', html)
        # 端末の声ピッカーは声（無料時）の直後
        free_pos = html.find('id="setVoice"')
        browser_pos = html.find('id="browserVoiceOpts"')
        paid_pos = html.find('id="ttsPaid"')
        self.assertTrue(0 < free_pos < browser_pos < paid_pos)

    def test_play_js_voice_param_and_pick(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("tts_voice", js)
        self.assertIn("gemini_voice_", js)
        self.assertIn("chirp_voice_", js)
        self.assertIn("VoicePick", js)
        self.assertIn("migrateLs", js)
        self.assertIn("ティーテンダー", js)


class VoiceAllowlist(unittest.TestCase):
    def test_gemini_resolve(self):
        self.assertEqual(voice.resolve_gemini_voice("Kore"), "Kore")
        self.assertEqual(voice.resolve_gemini_voice("Celebrity"), voice.resolve_gemini_voice(None))
        self.assertIn(voice.resolve_gemini_voice(""), voice.GEMINI_TTS_VOICE_NAMES)

    def test_chirp_resolve_per_lang(self):
        self.assertEqual(voice.resolve_chirp_voice("ja", "Aoede"), "ja-JP-Chirp3-HD-Aoede")
        self.assertEqual(voice.resolve_chirp_voice("en", "Puck"), "en-US-Chirp3-HD-Puck")
        self.assertEqual(voice.resolve_chirp_voice("ko", "Kore"), "ko-KR-Chirp3-HD-Kore")
        # 別ロケールのフル名 → 要求言語へ
        self.assertEqual(
            voice.resolve_chirp_voice("en", "ja-JP-Chirp3-HD-Leda"),
            "en-US-Chirp3-HD-Leda",
        )
        bad = voice.resolve_chirp_voice("ja", "NotAVoice")
        self.assertTrue(bad.startswith("ja-JP-Chirp3-HD-"))
        self.assertIn(bad.split("-")[-1], voice.CHIRP_HD_SPEAKER_NAMES)

    def test_status_exposes_lists_from_docs(self):
        st = voice.status()
        self.assertEqual(len(st["gemini_tts_voices"]), 30)
        self.assertEqual(len(st["chirp_speakers"]), 30)
        names = {v["name"] for v in st["gemini_tts_voices"]}
        self.assertIn("Algieba", names)
        self.assertIn("Zephyr", names)
        # 公式 note のみ（創作しない）
        alg = next(v for v in st["gemini_tts_voices"] if v["name"] == "Algieba")
        self.assertEqual(alg["note"], "Smooth")
        self.assertEqual(alg["note_ja"], "なめらか")
        self.assertIn("docs.cloud.google.com/text-to-speech/docs/chirp3-hd", st["voice_docs"]["chirp3_hd"])
        self.assertIn("speech-generation", st["voice_docs"]["gemini_tts"])
        self.assertEqual(st["voice_docs"]["checked"], "2026-12-15")

    def test_teatender_pronounce_on_gemini_path(self):
        self.assertIn("ティーテンダー", voice.chirp_pronounce("teatender time", "ja"))


class TtsVoiceQueryParam(unittest.TestCase):
    def setUp(self):
        self.state = app.AppState(llm="mock")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.state, passcode=""))
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()

    def test_api_tts_passes_validated_voice(self):
        seen = {}

        def fake_synth(vox, txt, *, lang="ja", paid=False, tts_voice=None, tts_style=None, **kwargs):
            seen["tts_voice"] = tts_voice
            seen["tts_style"] = tts_style
            seen["voice"] = vox
            seen["speaking_rate"] = kwargs.get("speaking_rate")
            return b"RIFF", "audio/wav"

        q = urllib.parse.urlencode({
            "voice": "gemini_tts", "text": "こんにちは", "lang": "ja",
            "tts_voice": "Kore", "paid": "0",
        })
        with mock.patch("voice.synth", side_effect=fake_synth):
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/tts?{q}") as res:
                self.assertEqual(res.status, 200)
                self.assertEqual(res.read(), b"RIFF")
        self.assertEqual(seen["tts_voice"], "Kore")
        self.assertEqual(seen["voice"], "gemini_tts")

    def test_status_json_has_pickers(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/status") as res:
            st = json.loads(res.read().decode())
        self.assertEqual(len(st["voices"]["gemini_tts_voices"]), 30)
        self.assertEqual(len(st["voices"]["chirp_speakers"]), 30)


if __name__ == "__main__":
    unittest.main()
