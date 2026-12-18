"""発話1回LLM・質問リスト・OpenAI・比較ヘルパー・SFX（モックのみ・実有料APIなし）。"""
from __future__ import annotations

import json
import re
import unittest
from unittest import mock

import llm_provider
import topics
import usage
import voice
from freetalk.prompts import CLOSING_SFX_URL, LLM_COMPARE_SCENARIOS, SYSTEM_PROMPT
from freetalk.session import FreeTalkSession
from app import AppState


class HostQuestionsTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.topic = topics.load_snapshot()["topics"][0]

    def test_extract_and_pass_host_questions(self):
        s = FreeTalkSession(self.topic, llm="mock", cost_mode="free", lottery=False)
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")  # 名乗り後の話題質問が host_questions に載る
        self.assertTrue(s.host_questions)
        # 生成ペイロードに載ることを _generate の user JSON 経由で確認
        captured = {}

        def fake_generate(system, user, max_tokens=400, json_mode=False):
            captured["user"] = json.loads(user)
            return {
                "text": json.dumps({
                    "text": "全力、ですか。いまのあなたにとっては何がメインですか？",
                    "phase": "react", "invite": True, "lang": "ja", "summary_update": "x",
                }, ensure_ascii=False),
                "latency_ms": 12, "tin": 1, "tout": 1, "model": "mock-test", "provider": "gemini",
            }

        client = mock.Mock()
        client.key_present = True
        client.generate = fake_generate
        s._apply_llm_mode = lambda prefer=None: None  # テスト用クライアントを維持
        s._client = client
        s._llm_name = "gemini"
        s._llm_is_paid = False
        before = list(s.host_questions)
        self.assertTrue(any("？" in q or "?" in q for q in before))
        s.next_chunk("全力じゃない努力だよ")
        self.assertIn("host_questions_asked", captured["user"])
        self.assertEqual(captured["user"]["host_questions_asked"], before)
        self.assertIn("host_questions_rule", captured["user"])
        self.assertIn("Do NOT repeat", captured["user"]["host_questions_rule"])

    def test_duplicate_listener_does_not_double_llm(self):
        s = FreeTalkSession(self.topic, llm="mock", cost_mode="free", lottery=False)
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")  # 名乗りを終えてから本編
        calls0 = s.calls
        # ホスト未返答のあいだに同じ文が再送されたときだけ無視（追記しない）
        s.turns.append({"role": "listener", "text": "ある"})
        s._last_listener_at = s.clock()
        calls_before = s.calls
        r = s.next_chunk("ある")  # 再送 → 追記せず処理
        self.assertFalse(r.get("deduped"))
        self.assertEqual(
            sum(1 for t in s.turns if t.get("role") == "listener" and t.get("text") == "ある"),
            1,
        )
        # ホストが返したあとの同じ短い答えは本物（別質問への再回答）
        s.next_chunk("ある")
        calls1 = s.calls
        self.assertGreater(calls1, calls_before)
        host1 = s.turns[-1].get("text") if s.turns else ""
        r2 = s.next_chunk("ある")
        self.assertFalse(r2.get("deduped"))
        self.assertGreater(s.calls, calls1)
        self.assertNotEqual(re.sub(r"\s+", "", r2.get("text") or ""), re.sub(r"\s+", "", host1 or ""))

    def test_closing_emits_sfx_event(self):
        s = FreeTalkSession(self.topic, llm="mock", cost_mode="free", target_min=0, lottery=False)
        s.start()
        s.request_wrap()
        # firm に寄せるため elapsed を進める
        s.started_at = s.clock() - 9999
        r = s.next_chunk(force_phase="closing")
        kinds = [e.get("kind") for e in r.get("events") or []]
        self.assertIn("sfx", kinds)
        sfx = next(e for e in r["events"] if e["kind"] == "sfx")
        self.assertEqual(sfx.get("url"), CLOSING_SFX_URL)
        self.assertEqual(sfx.get("role"), "closing")

    def test_measurement_fields_on_pack(self):
        s = FreeTalkSession(self.topic, llm="mock", cost_mode="free", lottery=False)
        s.start()
        r = s.next_chunk("みどり")  # 名乗り後のパックに measurement
        self.assertIn("measurement", r)
        self.assertEqual(r["measurement"]["label"], "計測")
        self.assertIn("host_questions_asked", r)


class OpenAIClientTests(unittest.TestCase):
    def test_openai_generate_reasoning_none(self):
        bodies = []
        auths = []

        def http(method, url, headers, body, timeout):
            bodies.append(json.loads(body.decode("utf-8")))
            auths.append(headers.get("Authorization"))
            raw = json.dumps({
                "choices": [{"message": {"content": '{"text":"hi","phase":"react","invite":true,"lang":"en","summary_update":"x"}'}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 5},
            }).encode()
            return 200, {}, raw

        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}, clear=False):
            c = llm_provider.OpenAIClient(http=http, model="gpt-6-luna")
            self.assertTrue(c.key_present)
            res = c.generate("sys", "user", json_mode=True)
        self.assertEqual(res["provider"], "openai")
        self.assertEqual(res["model"], "gpt-6-luna")
        self.assertEqual(bodies[0]["reasoning_effort"], "none")
        self.assertEqual(bodies[0]["model"], "gpt-6-luna")
        self.assertEqual(auths[0], "Bearer sk-test")
        self.assertIn("***", c.scrub("leak sk-test here", key="sk-test"))

    def test_openai_option_unavailable_without_key(self):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": ""}, clear=False):
            opts = {o["value"]: o for o in llm_provider.llm_options_for_status()}
        self.assertIn("openai", opts)
        self.assertFalse(opts["openai"]["available"])

    def test_openai_option_available_with_key(self):
        with mock.patch.dict("os.environ", {"OPENAI_API_KEY": "sk"}, clear=False):
            opts = {o["value"]: o for o in llm_provider.llm_options_for_status()}
        self.assertTrue(opts["openai"]["available"])
        self.assertTrue(opts["openai"]["paid"])


class CompareHelperTests(unittest.TestCase):
    def setUp(self):
        usage.reset_for_tests()
        self.state = AppState(llm="mock")

    def test_llm_scenarios_mock(self):
        out = self.state.freetalk_llm_scenarios({"llm": "mock", "lang": "ja"})
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["scenarios"]), 3)
        ids = {s["id"] for s in out["scenarios"]}
        self.assertEqual(ids, {x["id"] for x in LLM_COMPARE_SCENARIOS["ja"]})
        for s in out["scenarios"]:
            self.assertTrue(s["ok"])
            self.assertTrue(s["text"])

    def test_voice_compare_lines_present(self):
        st = voice.status()
        self.assertIn("ja", st["compare_lines"])
        self.assertIn("en", st["compare_lines"])
        self.assertIn("ko", st["compare_lines"])

    def test_usage_official_prices_confirmed(self):
        snap = usage.snapshot()
        self.assertTrue(snap["official_prices"]["openai_gpt6_luna"]["confirmed"])
        self.assertEqual(snap["official_prices"]["openai_gpt6_luna"]["usd_per_1m_input"], 0.10)
        self.assertNotIn("grok_tts", snap["official_prices"])

    def test_no_grok_tts_provider(self):
        st = voice.status()
        vals = [o["value"] for o in st["options"]]
        self.assertNotIn("grok_tts", vals)
        self.assertNotIn("grok_tts", voice.VOICES)


class PromptRulesTests(unittest.TestCase):
    def test_system_prompt_keeps_host_rules(self):
        self.assertIn("host_questions_asked", SYSTEM_PROMPT)
        self.assertIn("RECEIVE", SYSTEM_PROMPT)
        self.assertIn("most people", SYSTEM_PROMPT.lower())
        self.assertIn("SFX: do not describe", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
