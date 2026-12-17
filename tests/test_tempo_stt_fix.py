"""話速アップ・無音トリム・発話結合・短すぎる名前拒否・二重表示防止の回帰。"""
from __future__ import annotations

import json
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import voice  # noqa: E402
from freetalk import lottery_topics  # noqa: E402
from freetalk.prompts import SYSTEM_PROMPT  # noqa: E402


def _pcm_wav(frames: list[int], sr: int = 24000, channels: int = 1) -> bytes:
    pcm = b"".join(struct.pack("<h", max(-32767, min(32767, s))) for s in frames)
    byte_rate = sr * channels * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16,
        1, channels, sr, byte_rate, channels * 2, 16, b"data", len(pcm),
    )
    return header + pcm


class SpeakingRateTests(unittest.TestCase):
    def test_default_rate_measured(self):
        # measured: DEFAULT_SPEAKING_RATE
        self.assertEqual(voice.DEFAULT_SPEAKING_RATE, 1.2)
        self.assertEqual(voice.clamp_speaking_rate(None), 1.2)
        self.assertEqual(voice.clamp_speaking_rate(0.95), 0.95)
        self.assertEqual(voice.clamp_speaking_rate(2.0), 1.4)
        self.assertEqual(voice.clamp_speaking_rate("bad"), 1.2)

    def test_dandy_style_is_brisk(self):
        _, ja = voice.resolve_speaking_style("dandy_algieba", "ja")
        self.assertIn("brisk", ja.lower())
        self.assertIn("lively", ja.lower())
        self.assertNotIn("unhurried and confident", ja)

    def test_chirp_body_includes_speaking_rate(self):
        captured = {}

        def fake_post(url, data=None, ctype=None, timeout=30, headers=None):
            captured["body"] = json.loads(data.decode("utf-8"))
            # 短い無音付き PCM（後でヘッダ付与される）
            silence = b"\x00\x00" * 800
            tone = struct.pack("<h", 8000) * 400
            raw = silence + tone + silence
            import base64
            return json.dumps({"audioContent": base64.b64encode(raw).decode()}).encode(), {}

        import tempfile
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict("os.environ", {"GOOGLE_TTS_API_KEY": "fake-key"}, clear=False):
                with mock.patch.object(voice, "_post", fake_post):
                    with mock.patch.object(voice, "CACHE_DIR", Path(td)):
                        voice.synth("chirp3_hd", "テンポ試験の一句。", lang="ja", speaking_rate=1.2)
        self.assertEqual(captured["body"]["audioConfig"]["speakingRate"], 1.2)
        self.assertIn("ティーテンダー", voice.normalize_spoken_show_name("teatender", "ja"))


class TrimSilenceTests(unittest.TestCase):
    def test_trim_leading_trailing(self):
        # measured: silence frames removed
        frames = [0] * 2000 + [9000] * 500 + [0] * 2000
        wav = _pcm_wav(frames)
        out = voice.trim_wav_silence(wav, thresh=500, pad_ms=0)
        self.assertTrue(out.startswith(b"RIFF"))
        self.assertLess(len(out), len(wav))
        # 非 WAV はそのまま
        self.assertEqual(voice.trim_wav_silence(b"not-a-wav"), b"not-a-wav")


class ShortNameRejectionTests(unittest.TestCase):
    def test_reject_one_letter_and_single_kana(self):
        # confirmed regression: phone accepted "D" / 「か」
        self.assertIsNone(lottery_topics.extract_guest_name("D", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("か", "ja"))
        self.assertIsNone(lottery_topics.extract_guest_name("Dです", "ja"))
        self.assertEqual(lottery_topics.extract_guest_name("みどり", "ja"), "みどり")
        self.assertEqual(lottery_topics.extract_guest_name("Alex", "en"), "Alex")
        self.assertIsNone(lottery_topics.extract_guest_name("A", "en"))


class PromptTempoTests(unittest.TestCase):
    def test_brisk_chunk_guidance(self):
        self.assertIn("5–8 seconds", SYSTEM_PROMPT)
        self.assertIn("one short reaction", SYSTEM_PROMPT)
        self.assertIn("Never open with slow filler", SYSTEM_PROMPT)


class FrontendTempoSttContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        cls.html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        cls.mixer = (ROOT / "static" / "mixer.js").read_text(encoding="utf-8")

    def test_tempo_defaults_measured(self):
        # measured configured defaults
        self.assertIn('tempo: "fast"', self.js)
        self.assertIn("fast: 1.2", self.js)
        self.assertIn("normal: 1.1", self.js)
        self.assertIn("slow: 0.95", self.js)
        self.assertIn('rate: "120"', self.js)
        self.assertIn('id="setTempo"', self.html)
        self.assertIn("はやい", self.html)
        self.assertIn("playbackRate", self.mixer)

    def test_dead_air_constants_measured(self):
        self.assertIn("UTTERANCE_DEBOUNCE_MS = 1100", self.js)
        self.assertIn("UTTERANCE_DEBOUNCE_SHORT_MS = 1400", self.js)
        self.assertIn("LIVE_SEGMENT_SILENCE_MS = 1000", self.js)
        self.assertIn("AI_SPEAK_GATE_START_MS = 350", self.js)
        self.assertIn("AI_SPEAK_GATE_END_MS = 600", self.js)
        self.assertIn("LOOP_IDLE_MS = 80", self.js)
        self.assertIn("fetchServerTtsBlob", self.js)  # next-sentence prefetch

    def test_stt_join_and_short_reject(self):
        self.assertIn("isTooShortUtterance", self.js)
        self.assertIn("utterance_hold_short", self.js)
        self.assertIn("utterance_drop_short", self.js)
        self.assertIn("user_text_coalesced", self.js)
        self.assertIn("updateLastGuestBubble", self.js)

    def test_no_duplicate_full_text_append(self):
        # confirmed root cause: onLog used to append full ev.text per sentence
        self.assertIn("文単位再生時は各文だけ追記", self.js)
        self.assertNotIn('onLog: () => { body.textContent = (body.textContent || "") + ev.text + " "; }', self.js)

    def test_speech_debug_copy_for_phone(self):
        self.assertIn("speechDebugCopyLast", self.html)
        self.assertIn("この番組のログをコピー", self.html)
        self.assertIn("ttp_last_speech_debug", self.js)
        self.assertIn("snapshotSpeechDebugForPhone", self.js)


class ChirpRateInAppRouteTests(unittest.TestCase):
    def test_api_tts_accepts_rate_query(self):
        src = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("speaking_rate", src)
        self.assertIn('q.get("rate")', src)


if __name__ == "__main__":
    unittest.main()
