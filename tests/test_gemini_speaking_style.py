"""Gemini TTS 話し方プリセット（ダンディー / Algieba）。"""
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
from tools import make_algieba_clips as clips  # noqa: E402


class SpeakingStyleResolve(unittest.TestCase):
    def test_reuses_approved_algieba_style_wording(self):
        # tools/make_algieba_clips.py の STYLE と同じ文言（ja）
        sid, text = voice.resolve_speaking_style("dandy_algieba", "ja")
        self.assertEqual(sid, "dandy_algieba")
        self.assertEqual(text, clips.STYLE)
        self.assertIn("non-native accent", text)
        self.assertIn("late 40s to 50s", text)

    def test_en_ko_omit_japanese_accent_note(self):
        for lang in ("en", "ko"):
            sid, text = voice.resolve_speaking_style("dandy_algieba", lang)
            self.assertEqual(sid, "dandy_algieba")
            self.assertIn("late 40s to 50s", text)
            self.assertNotIn("Japanese", text)
            self.assertNotIn("non-native accent", text)

    def test_none_and_invalid(self):
        self.assertEqual(voice.resolve_speaking_style("none", "ja"), ("none", ""))
        self.assertEqual(voice.resolve_speaking_style("celebrity", "ja"), ("none", ""))
        self.assertEqual(voice.resolve_speaking_style("", "ja"), ("none", ""))

    def test_dandy_forces_algieba(self):
        self.assertEqual(voice.style_forces_voice("dandy_algieba"), "Algieba")
        self.assertIsNone(voice.style_forces_voice("none"))


class SpeakingStyleSynthRequest(unittest.TestCase):
    def test_speech_metadata_not_in_transcript(self):
        seen = {}

        def fake_post(url, data=None, ctype=None, timeout=30, headers=None):
            body = json.loads(data.decode("utf-8"))
            seen["body"] = body
            # 最小の成功レスポンス
            payload = {
                "candidates": [{
                    "content": {"parts": [{"inlineData": {"data": base64_riff()}}]},
                }],
            }
            return json.dumps(payload).encode("utf-8"), {}

        import base64
        import tempfile

        def base64_riff():
            return base64.b64encode(b"RIFFxxxx").decode("ascii")

        old = voice.CACHE_DIR
        voice.CACHE_DIR = Path(tempfile.mkdtemp())
        try:
            with mock.patch.dict("os.environ", {
                "TEATENDER_GEMINI_TTS": "1", "GEMINI_API_KEY": "test-key",
            }, clear=False), mock.patch("voice._post", side_effect=fake_post), \
                 mock.patch("usage.can_use_tts", return_value=(True, "")), \
                 mock.patch("usage.record_tts"):
                voice.synth(
                    "gemini_tts", "きょうはティーテンダーです。",
                    lang="ja", paid=False, tts_voice="Kore", tts_style="dandy_algieba",
                )
        finally:
            voice.CACHE_DIR = old

        part = seen["body"]["contents"][0]["parts"][0]
        self.assertEqual(part["text"], "きょうはティーテンダーです。")
        self.assertNotIn("dandy", part["text"].lower())
        self.assertNotIn("radio host", part["text"])
        self.assertEqual(part["speechMetadata"]["style"], clips.STYLE)
        # プリセットが声を Algieba に固定
        vcfg = seen["body"]["generationConfig"]["speechConfig"]["voiceConfig"]
        self.assertEqual(vcfg["prebuiltVoiceConfig"]["voiceName"], "Algieba")

    def test_none_omits_speech_metadata(self):
        seen = {}

        def fake_post(url, data=None, ctype=None, timeout=30, headers=None):
            seen["body"] = json.loads(data.decode("utf-8"))
            import base64
            payload = {
                "candidates": [{
                    "content": {"parts": [{"inlineData": {"data": base64.b64encode(b"RIFFxxxx").decode()}}]},
                }],
            }
            return json.dumps(payload).encode("utf-8"), {}

        import tempfile
        old = voice.CACHE_DIR
        voice.CACHE_DIR = Path(tempfile.mkdtemp())
        try:
            with mock.patch.dict("os.environ", {
                "TEATENDER_GEMINI_TTS": "1", "GEMINI_API_KEY": "test-key",
            }, clear=False), mock.patch("voice._post", side_effect=fake_post), \
                 mock.patch("usage.can_use_tts", return_value=(True, "")), \
                 mock.patch("usage.record_tts"):
                voice.synth(
                    "gemini_tts", "hello teatender",
                    lang="en", paid=False, tts_voice="Puck", tts_style="none",
                )
        finally:
            voice.CACHE_DIR = old
        part = seen["body"]["contents"][0]["parts"][0]
        self.assertEqual(part["text"], "hello Tea Tender")
        self.assertNotRegex(part["text"], r"(?i)teatender")
        self.assertNotIn("speechMetadata", part)
        self.assertEqual(
            seen["body"]["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"],
            "Puck",
        )

    def test_teatender_ja_alias(self):
        seen = {}

        def fake_post(url, data=None, ctype=None, timeout=30, headers=None):
            seen["body"] = json.loads(data.decode("utf-8"))
            import base64
            payload = {
                "candidates": [{
                    "content": {"parts": [{"inlineData": {"data": base64.b64encode(b"RIFFxxxx").decode()}}]},
                }],
            }
            return json.dumps(payload).encode("utf-8"), {}

        import tempfile
        old = voice.CACHE_DIR
        voice.CACHE_DIR = Path(tempfile.mkdtemp())
        try:
            with mock.patch.dict("os.environ", {
                "TEATENDER_GEMINI_TTS": "1", "GEMINI_API_KEY": "k",
            }, clear=False), mock.patch("voice._post", side_effect=fake_post), \
                 mock.patch("usage.can_use_tts", return_value=(True, "")), \
                 mock.patch("usage.record_tts"):
                voice.synth("gemini_tts", "teatender time", lang="ja", tts_style="none")
        finally:
            voice.CACHE_DIR = old
        self.assertIn("ティーテンダー", seen["body"]["contents"][0]["parts"][0]["text"])


class SpeakingStyleApiAndUi(unittest.TestCase):
    def setUp(self):
        self.state = app.AppState(llm="mock")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.state, passcode=""))
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()

    def test_status_exposes_styles(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/status") as res:
            st = json.loads(res.read().decode())
        styles = st["voices"]["speaking_styles"]
        self.assertEqual(styles[0]["id"], "dandy_algieba")
        self.assertIn("ダンディー", styles[0]["label"])
        self.assertEqual(styles[0]["voice"], "Algieba")
        self.assertEqual(st["voices"]["default_speaking_style"], "dandy_algieba")
        self.assertTrue(any(s["id"] == "none" for s in styles))

    def test_api_tts_passes_style(self):
        seen = {}

        def fake_synth(vox, txt, *, lang="ja", paid=False, tts_voice=None, tts_style=None, **kwargs):
            seen.update(tts_style=tts_style, tts_voice=tts_voice, voice=vox)
            return b"RIFF", "audio/wav"

        q = urllib.parse.urlencode({
            "voice": "gemini_tts", "text": "hi", "lang": "ja",
            "tts_voice": "Algieba", "tts_style": "dandy_algieba", "paid": "0",
        })
        with mock.patch("voice.synth", side_effect=fake_synth):
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/tts?{q}") as res:
                self.assertEqual(res.status, 200)
        self.assertEqual(seen["tts_style"], "dandy_algieba")

    def test_ui_has_style_controls(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn('id="setSpeakingStyle"', html)
        self.assertIn('id="speakingStyleTry"', html)
        self.assertIn("スタイルは Gemini のみ", html)
        self.assertIn("Chirp 3 HD（有料既定・Algieba）", html)
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("tts_style", js)
        self.assertIn("gemini_style_", js)
        self.assertIn("previewStyle", js)
        self.assertIn("dandy_algieba", js)


if __name__ == "__main__":
    unittest.main()
