"""聞き取り経路の契約: iPhone は getUserMedia 入口、転写失敗は明示、無音フォールバック禁止.

実マイク・有料 API・Gemini 実接続は使わない。
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class ListeningPathFrontendContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.play = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        cls.html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        cls.live = (ROOT / "static" / "stt_live.js").read_text(encoding="utf-8")

    def test_iphone_listening_entrance_is_app_capture_not_web_speech(self):
        self.assertIn("function listeningUsesAppCapture()", self.play)
        self.assertIn("function defaultSttEngine()", self.play)
        self.assertIn('isIOSLike() ? "gemini_live" : "device"', self.play)
        self.assertIn("if (isIOSLike()) return \"gemini_live\";", self.play)
        # iPhone では startRec（Web Speech）へ入らない
        m = re.search(
            r"function startRec\(\)\s*\{(?P<body>.*?)\n    async function startListeningEngine",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        body = m.group("body")
        self.assertIn("listeningUsesAppCapture()", body)
        self.assertIn("return;", body.split("listeningUsesAppCapture()")[1][:80])

    def test_iphone_prime_opens_getusermedia_not_speechrecognition(self):
        m = re.search(
            r"function primeFromGesture\(\)\s*\{(?P<body>.*?)\n    async function warmUp",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        body = m.group("body")
        self.assertIn("listeningUsesAppCapture()", body)
        # アプリ取得経路では warmUp（→ getUserMedia）し、startRec しない
        app = body.split("if (listeningUsesAppCapture())")[1].split("if (deviceSttOwnsMic())")[0]
        self.assertIn("warmUp()", app)
        self.assertNotIn("startRec()", app)

    def test_mic_start_uses_live_path_when_app_capture(self):
        m = re.search(
            r"async function start\(\)\s*\{(?P<body>.*?)\n    function setLang",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        body = m.group("body")
        self.assertIn("listeningUsesAppCapture()", body)
        self.assertIn("startListeningEngine()", body)
        self.assertIn('S.sttEngineUsed = listeningUsesAppCapture() ? "gemini_live" : "device"', body)

    def test_desktop_device_still_avoids_parallel_gum(self):
        self.assertIn("function deviceSttOwnsMic()", self.play)
        self.assertIn("releaseMicStreamForDeviceStt", self.play)
        self.assertIn("vad_skip", self.play)
        vad = self.play.split("async function startVad()")[1].split("function primeFromGesture")[0]
        self.assertRegex(vad, r"if \(deviceSttOwnsMic\(\)\)[\s\S]*?return;")

    def test_no_silent_fallback_to_device_stt(self):
        self.assertIn("failLiveListening", self.play)
        self.assertIn("stt_live_fail", self.play)
        self.assertNotIn("stt_fallback", self.play)
        self.assertNotIn("liveFallback", self.play)
        self.assertNotIn("if (!ok) startRec()", self.play)
        self.assertIn("端末 Web Speech へはフォールバックしない", self.play)
        self.assertIn("端末認識へ黙って切り替えず", self.html)
        self.assertIn("Web Speech へ黙ってフォールバックしない", self.live)

    def test_html_explains_iphone_entrance_and_privacy(self):
        self.assertIn("getUserMedia", self.html)
        self.assertIn("iPhoneではアプリがマイクを取得", self.html)
        self.assertIn("端末の Web Speech は入り口にしません", self.html)
        self.assertIn("無料枠の音声はGoogleの製品改善に使われる場合", self.html)
        self.assertIn("有料キーへは上げません", self.html)

    def test_await_mic_start_and_tts_resume_guards(self):
        self.assertIn("await Mic.start();", self.play)
        m = re.search(
            r"function resumeAfterTts\(reason\)\s*\{(?P<body>.*?)\n    function noteSegmentOpen",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        body = m.group("body")
        self.assertIn('setState("talking")', body)
        self.assertIn("ensureAudioSession()", body)

    def test_live_uses_fresh_speech_gate(self):
        m = re.search(
            r"function handleLiveHeard\(heard, isFinal\)\s*\{(?P<body>.*?)\n    async function ensureLive",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        self.assertIn("voiceGateBlocksFreshSpeech()", m.group("body"))

    def test_settings_disables_device_option_on_iphone(self):
        self.assertIn("iPhoneでは未使用・アプリがマイク取得", self.play)
        self.assertIn("o.disabled = isIOSLike()", self.play)

    def test_live_capture_requires_gum_pcm(self):
        self.assertIn("liveCaptureReady", self.play)
        vad = self.play.split("async function startVad()")[1].split("function primeFromGesture")[0]
        gum = vad.find("navigator.mediaDevices.getUserMedia")
        session = vad.find("ensureAudioSession()")
        self.assertGreaterEqual(gum, 0)
        self.assertGreaterEqual(session, 0)
        self.assertLess(session, gum)


if __name__ == "__main__":
    unittest.main()
