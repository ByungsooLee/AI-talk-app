"""Gemini Live STT: 一時トークン発行・usage キャップ・キー非露出。"""
from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import usage  # noqa: E402
from speech import stt_live  # noqa: E402


class SttLiveModuleTests(unittest.TestCase):
    def test_model_and_ws_constants(self):
        self.assertEqual(stt_live.MODEL_ID, "gemini-transcribe-live-1")
        self.assertIn("BidiGenerateContentConstrained", stt_live.WS_CONSTRAINED)
        self.assertIn("auth_tokens", stt_live.AUTH_TOKENS_URL)

    def test_free_key_never_falls_back_to_paid(self):
        env = {"GEMINI_API_KEY": "", "GEMINI_PAID_API_KEY": "paid-secret"}
        with mock.patch.dict("os.environ", env, clear=False):
            self.assertEqual(stt_live.free_gemini_key(), "")

    def test_mint_posts_uses_1_and_no_paid_key(self):
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"name": "auth_tokens/test-token-xyz"}).encode()

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.headers)
            captured["body"] = json.loads(req.data.decode())
            return FakeResp()

        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "free-key-only"}, clear=False):
            with mock.patch("urllib.request.urlopen", fake_urlopen):
                out = stt_live.mint_ephemeral_token(lang="ja", vocabulary=["ストーブ"])
        self.assertEqual(out["token"], "auth_tokens/test-token-xyz")
        self.assertIn("access_token=", out["ws_url"])
        self.assertNotIn("free-key-only", json.dumps(out))
        self.assertEqual(captured["body"]["uses"], 1)
        self.assertEqual(captured["headers"].get("x-goog-api-key") or captured["headers"].get("X-goog-api-key"), "free-key-only")
        vocab = captured["body"]["liveConnectConstraints"]["config"]["inputAudioTranscription"]["customVocabulary"]
        self.assertIn("ストーブ", vocab)
        self.assertIn("ティーテンダー", vocab)
        self.assertEqual(
            captured["body"]["liveConnectConstraints"]["config"]["inputAudioTranscription"]["languageCodes"],
            ["ja-JP"],
        )


class SttUsageCapTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()

    def test_stt_session_cap(self):
        with mock.patch.object(usage, "FREE_DAILY_STT_SESSIONS", 2):
            usage.reset_for_tests()
            self.assertTrue(usage.can_use_stt_session()[0])
            usage.record_stt_session()
            usage.record_stt_session()
            ok, reason = usage.can_use_stt_session()
            self.assertFalse(ok)
            self.assertEqual(reason, "daily_cap")
        snap = usage.snapshot()
        self.assertIn("stt_sessions_cap", snap["free"])


class SttTokenHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = app.AppState(llm="mock")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(cls.state, passcode=""))
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        usage.reset_for_tests()

    def test_token_endpoint_mints_without_exposing_key(self):
        import urllib.request

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"name": "auth_tokens/http-tok"}).encode()

        real_urlopen = urllib.request.urlopen

        def selective_urlopen(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "generativelanguage.googleapis.com" in url:
                return FakeResp()
            return real_urlopen(req, timeout=timeout)

        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "free-abc"}, clear=False):
            with mock.patch("urllib.request.urlopen", selective_urlopen):
                req = urllib.request.Request(
                    self.base + "/api/stt/token",
                    data=json.dumps({"lang": "ja", "vocabulary": ["ストーブ"]}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with real_urlopen(req, timeout=5) as res:
                    body = json.loads(res.read().decode())
        self.assertTrue(body.get("ok"))
        self.assertEqual(body.get("engine"), "gemini_live")
        self.assertIn("token", body)
        blob = json.dumps(body)
        self.assertNotIn("free-abc", blob)
        self.assertNotIn("GEMINI_API_KEY", blob)

    def test_token_requires_free_key(self):
        import urllib.request
        import urllib.error

        with mock.patch.dict("os.environ", {"GEMINI_API_KEY": "", "GEMINI_PAID_API_KEY": "paid"}, clear=False):
            req = urllib.request.Request(
                self.base + "/api/stt/token",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(cm.exception.code, 400)


class FrontendLiveContract(unittest.TestCase):
    def test_static_files(self):
        js = (ROOT / "static" / "stt_live.js").read_text(encoding="utf-8")
        play = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        mixer = (ROOT / "static" / "mixer.js").read_text(encoding="utf-8")
        self.assertIn("stt_live.js", html)
        self.assertIn("setSttEngine", html)
        self.assertIn("setWebAudioVoice", html)
        self.assertIn("TTLiveStt", js)
        self.assertIn("activityStart", js)
        self.assertIn("playVoiceUrl", mixer)
        self.assertIn("stopVoice", mixer)
        self.assertIn("BARGE_FADE_MS = 80", play)
        self.assertIn("RING_BUFFER_MS", play)
        # 割り込みで認識を作り直さない（abort は stall のみ）
        self.assertIn("stall_restart", play)
        self.assertIn("webaudio_voice", play)

    def test_no_silent_fallback_to_device_stt(self):
        play = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        live_js = (ROOT / "static" / "stt_live.js").read_text(encoding="utf-8")
        self.assertIn("failLiveListening", play)
        self.assertIn("stt_live_fail", play)
        self.assertIn("live_fail", play)
        # Live 失敗後に startRec を呼ぶ旧フォールバック経路は廃止
        self.assertNotIn("stt_fallback", play)
        self.assertNotIn("liveFallback", play)
        self.assertNotIn("if (!ok) startRec()", play)
        self.assertIn("wantsLiveEngine()", play)
        self.assertIn("端末 Web Speech へはフォールバックしない", play)
        self.assertIn("端末認識へ黙って切り替えず", html)
        self.assertIn("Web Speech へ黙ってフォールバックしない", live_js)

    def test_live_capture_requires_gum_and_pcm(self):
        play = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("liveCaptureReady", play)
        self.assertIn("startListeningEngine", play)
        # Live/barge 用 startVad では audioSession を実際の getUserMedia 呼び出しより先に
        vad = play.split("async function startVad()")[1].split("function primeFromGesture")[0]
        gum = vad.find("navigator.mediaDevices.getUserMedia")
        session = vad.find("ensureAudioSession()")
        self.assertGreaterEqual(gum, 0)
        self.assertGreaterEqual(session, 0)
        self.assertLess(session, gum)


if __name__ == "__main__":
    unittest.main()
