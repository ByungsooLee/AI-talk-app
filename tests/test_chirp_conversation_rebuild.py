"""Chirp Algieba 既定・名前状態・短答バインド（ネットワークなし）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import voice  # noqa: E402
from freetalk import lottery_topics  # noqa: E402
from freetalk.session import FreeTalkSession  # noqa: E402

_TOPIC = {
    "id": "t1",
    "title": "雨の日",
    "summary": "",
    "viewpoints": [],
    "questions": [],
    "tags": [],
    "neta": [],
    "source": "test",
}


class ChirpDefaultVoiceTests(unittest.TestCase):
    def test_resolve_chirp_defaults_to_algieba(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in (
                "TEATENDER_CHIRP_VOICE_JA",
                "TEATENDER_CHIRP_VOICE_EN",
                "TEATENDER_CHIRP_VOICE_KO",
            ):
                os.environ.pop(key, None)
            self.assertEqual(voice.resolve_chirp_voice("ja"), "ja-JP-Chirp3-HD-Algieba")
            self.assertEqual(voice.resolve_chirp_voice("en"), "en-US-Chirp3-HD-Algieba")
            self.assertEqual(voice.resolve_chirp_voice("ko"), "ko-KR-Chirp3-HD-Algieba")
            self.assertEqual(voice.resolve_chirp_voice("ja", "NotAVoice"), "ja-JP-Chirp3-HD-Algieba")

    def test_status_advertises_algieba_and_remaining(self):
        st = voice.status()
        self.assertEqual(st.get("default_chirp_speaker"), "Algieba")
        self.assertEqual(st.get("default_chirp_speaking_rate"), 0.95)
        rem = st.get("chirp_free_monthly_remaining")
        self.assertIsInstance(rem, dict)
        self.assertIn("remaining", rem)
        self.assertIn("ティーテンダー", st["compare_lines"]["ja"])
        self.assertIn("Tea Tender", st["compare_lines"]["en"])
        self.assertIn("티텐더", st["compare_lines"]["ko"])

    def test_chirp_default_speaking_rate_without_arg(self):
        captured = {}

        def fake_post(url, data=None, ctype=None, timeout=30, headers=None):
            import base64
            import json
            captured["url"] = url
            captured["headers"] = headers or {}
            captured["body"] = json.loads(data.decode("utf-8"))
            raw = b"\x00\x00" * 400
            return json.dumps({"audioContent": base64.b64encode(raw).decode()}).encode(), {}

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"GOOGLE_TTS_API_KEY": "fake-key"}, clear=False):
                with mock.patch.object(voice, "_post", fake_post):
                    with mock.patch.object(voice, "CACHE_DIR", Path(td)):
                        voice.synth("chirp3_hd", "短い一句。", lang="ja")
        self.assertEqual(captured["body"]["audioConfig"]["speakingRate"], 0.95)
        self.assertEqual(
            list(captured["body"]["audioConfig"].keys()),
            ["audioEncoding", "sampleRateHertz", "speakingRate"],
        )
        self.assertEqual(captured["body"]["voice"]["name"], "ja-JP-Chirp3-HD-Algieba")
        self.assertNotIn("key=", captured["url"])
        self.assertEqual(captured["headers"].get("x-goog-api-key"), "fake-key")

    def test_teatender_normalize_ja(self):
        self.assertEqual(
            voice.normalize_spoken_show_name("teatender time", "ja"),
            "ティーテンダー time",
        )


class NameStateMachineTests(unittest.TestCase):
    def test_hai_wakatta_not_names(self):
        for raw in ("はい", "分かった", "分かりました", "うん", "yes", "네"):
            self.assertTrue(lottery_topics.is_not_a_name(raw, "ja") or lottery_topics.is_not_a_name(raw, "en")
                            or lottery_topics.is_not_a_name(raw, "ko"), raw)
            self.assertIsNone(lottery_topics.extract_guest_name(raw, "ja"), raw)

    def test_candidate_to_confirmed_path(self):
        s = FreeTalkSession(_TOPIC, llm="mock", lottery=False)
        self.assertEqual(s.name_state, "unasked")
        s._set_name_candidate("みどり")
        self.assertEqual(s.name_state, "candidate")
        self.assertEqual(s._name_candidate, "みどり")
        got = s.confirm_guest_name()
        self.assertEqual(got, "みどり")
        self.assertEqual(s.name_state, "confirmed")
        self.assertEqual(s.guest_name, "みどり")

    def test_opening_uses_candidate_then_ack(self):
        """名乗り → candidate 確認 → 「はい」で confirmed（即確定しない）。"""
        s = FreeTalkSession(_TOPIC, llm="mock", lottery=True, cost_mode="free")
        s.start()
        pack = s.next_chunk(listener="みどりです")
        self.assertEqual(s.name_state, "candidate")
        self.assertEqual(s._name_candidate, "みどり")
        self.assertIsNone(s.guest_name)
        self.assertIn("みどり", pack.get("text") or "")
        pack2 = s.next_chunk(listener="はい")
        self.assertEqual(s.name_state, "confirmed")
        self.assertEqual(s.guest_name, "みどり")
        self.assertTrue(pack2.get("text"))

    def test_reject_ack_as_name(self):
        s = FreeTalkSession(_TOPIC, llm="mock", lottery=True, cost_mode="free")
        s.start()
        self.assertEqual(s.name_state, "unasked")
        pack = s.next_chunk(listener="分かった")
        self.assertEqual(s.name_state, "rejected")
        self.assertIsNone(s.guest_name)
        self.assertTrue(pack.get("name_state") == "rejected" or s.name_state == "rejected")


class ShortReplyBindTests(unittest.TestCase):
    def test_short_reply_binds_last_host_question(self):
        s = FreeTalkSession(_TOPIC, llm="mock", lottery=False)
        s.host_questions = ["雨の日、いちばん先にすることはありますか？"]
        self.assertEqual(s.last_host_question(), "雨の日、いちばん先にすることはありますか？")
        self.assertTrue(s.short_reply_to_last_question("はい"))
        self.assertTrue(s.short_reply_to_last_question("同じ"))
        self.assertTrue(s.short_reply_to_last_question("うん"))
        self.assertTrue(s.short_reply_to_last_question("yes"))
        self.assertTrue(s.short_reply_to_last_question("네"))
        self.assertFalse(s.short_reply_to_last_question("窓を開けてにおいを嗅ぐよ"))

    def test_no_bind_without_question(self):
        s = FreeTalkSession(_TOPIC, llm="mock", lottery=False)
        self.assertEqual(s.last_host_question(), "")
        self.assertFalse(s.short_reply_to_last_question("はい"))


class GuestFactsTests(unittest.TestCase):
    def test_unclear_confirm_deny(self):
        s = FreeTalkSession(_TOPIC, llm="mock", lottery=False)
        s._upsert_guest_fact("ストーブ", "unconfirmed")
        self.assertEqual(s.guest_facts[-1]["status"], "unconfirmed")
        s._upsert_guest_fact("ストーブ", "confirmed")
        self.assertEqual(len([f for f in s.guest_facts if f["surface"] == "ストーブ"]), 1)
        self.assertEqual(s.guest_facts[-1]["status"], "confirmed")
        s._upsert_guest_fact("ストーブ", "denied")
        self.assertEqual(s.guest_facts[-1]["status"], "denied")


if __name__ == "__main__":
    unittest.main()
