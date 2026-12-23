"""聞き取り経路のアプリ側契約: 二重キャプチャ禁止・無音フォールバック禁止・開始/停止.

実マイク・有料 API・Gemini 実接続は使わない。
Gemini Live は任意エンジンのまま（既定は端末認識）。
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

    def test_default_engine_remains_device(self):
        self.assertIn('stt_engine: "device"', self.play)
        self.assertIn("既定は端末の認識です", self.html)
        # iPhone を Gemini Live 既定に固定しない
        self.assertNotIn('isIOSLike() ? "gemini_live" : "device"', self.play)
        self.assertNotIn("stt_engine_chosen", self.play)

    def test_device_path_does_not_hold_parallel_getusermedia(self):
        self.assertIn("function deviceSttOwnsMic()", self.play)
        self.assertIn("releaseMicStreamForDeviceStt", self.play)
        self.assertIn("vad_skip", self.play)
        self.assertIn("device_stt_owns_mic", self.play)
        self.assertIn("二重キャプチャ", self.play)
        # startVad は端末専有時に早期 return してから getUserMedia する
        vad = self.play.split("async function startVad()")[1].split("function primeFromGesture")[0]
        self.assertIn("deviceSttOwnsMic()", vad)
        self.assertIn("vad_skip", vad)
        self.assertRegex(vad, r"if \(deviceSttOwnsMic\(\)\)[\s\S]*?return;")
        self.assertIn("navigator.mediaDevices.getUserMedia", vad)

    def test_prime_from_gesture_starts_device_rec_without_gum(self):
        self.assertIn("function primeFromGesture()", self.play)
        self.assertIn('Mic.primeFromGesture()', self.play)
        m = re.search(
            r"function primeFromGesture\(\)\s*\{(?P<body>.*?)\n    async function warmUp",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        body = m.group("body")
        self.assertIn("deviceSttOwnsMic()", body)
        self.assertIn("startRec()", body)
        self.assertIn("releaseMicStreamForDeviceStt()", body)
        self.assertNotIn("getUserMedia", body)

    def test_await_mic_start_before_loop(self):
        self.assertIn("await Mic.start();", self.play)

    def test_resume_after_tts_clears_speaking_state(self):
        m = re.search(
            r"function resumeAfterTts\(reason\)\s*\{(?P<body>.*?)\n    function noteSegmentOpen",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        body = m.group("body")
        self.assertIn('S.state === "speaking"', body)
        self.assertIn('setState("talking")', body)
        self.assertIn("ensureAudioSession()", body)

    def test_stall_force_clears_stuck_rec(self):
        self.assertIn("rec_stall_force_clear", self.play)
        self.assertIn("stall_force_clear", self.play)

    def test_rec_errors_are_visible(self):
        self.assertIn("audio-capture", self.play)
        self.assertIn("service-not-allowed", self.play)
        self.assertIn("rec_unavailable", self.play)
        self.assertIn("rec_error", self.play)
        self.assertIn("音声認識がマイクを取得できません", self.play)

    def test_device_interim_shown_on_now_text(self):
        # 結果がアプリに届いたことを破棄前に画面へ出す
        self.assertIn("結果がアプリに届いていることを画面でも分かるようにする", self.play)

    def test_no_silent_fallback_when_live_selected(self):
        self.assertIn("failLiveListening", self.play)
        self.assertIn("stt_live_fail", self.play)
        self.assertNotIn("stt_fallback", self.play)
        self.assertNotIn("liveFallback", self.play)
        self.assertNotIn("if (!ok) startRec()", self.play)
        self.assertIn("端末認識へはフォールバックしない", self.play)
        self.assertIn("端末認識へ黙って切り替えず", self.html)
        self.assertIn("Web Speech へ黙ってフォールバックしない", self.live)

    def test_live_uses_fresh_speech_gate(self):
        m = re.search(
            r"function handleLiveHeard\(heard, isFinal\)\s*\{(?P<body>.*?)\n    async function ensureLive",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        body = m.group("body")
        self.assertIn("voiceGateBlocksFreshSpeech()", body)

    def test_start_rec_blocked_while_live_wanted(self):
        m = re.search(
            r"function startRec\(\)\s*\{(?P<body>.*?)\n    async function startListeningEngine",
            self.play,
            re.S,
        )
        self.assertIsNotNone(m)
        self.assertIn("if (wantsLiveEngine()) return;", m.group("body"))

    def test_privacy_note_kept(self):
        self.assertIn("無料枠の音声がGoogleの製品改善に使われる場合", self.html)
        self.assertIn("有料キーへは上げません", self.html)


if __name__ == "__main__":
    unittest.main()
