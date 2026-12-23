"""LLM プロバイダー（gemini / xai / mock）と語りモードの返事のテスト。HTTPはすべてモック。実APIは呼ばない。"""
import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import llm_provider as lp  # noqa: E402
import radio  # noqa: E402
from narrator import LocalFileBackend, NarratorSession  # noqa: E402
from narrator.json_script import parse_json_script  # noqa: E402
from narrator.session import NEUTRAL_ACKS  # noqa: E402

FAKE_KEY = "AIzaFAKE_KEY_FOR_TESTS_ONLY_123456"
ROOT = Path(__file__).resolve().parent.parent

SAMPLE = {
    "id": "test-01", "title": "テスト台本", "match": {}, "narrator": {}, "length_sec": 60,
    "segments": [
        {"seg_id": "s1", "label": "オープニング", "lines": ["どうも。今日は歌の話です。", "昔の歌を聞きました。", "歌詞が残っていました。"],
         "ask": "最近、昔の歌を聞きましたか？", "return_line": "聞きましたか。それでは、次の話です。",
         "mid_return_line": "では、オープニングの続きです。", "cues": [], "humor_basis": []},
        {"seg_id": "s2", "label": "ネタ1：歌詞", "lines": ["歌詞が耳に入ってきます。", "当時は聞き流していました。", "今はよく分かります。"],
         "ask": None, "return_line": "というわけで、歌詞の話でした。", "cues": [], "humor_basis": []},
    ],
    "closing": {"callback_seg": "s1", "lines": ["今日はここまで。", "またどうぞ。"]}, "avoid": [],
}


def gem_ok(text):
    return 200, {}, json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
                                "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 20}}, ensure_ascii=False).encode()


def dec(cls, reply):
    return gem_ok(json.dumps({"class": cls, "reply": reply}, ensure_ascii=False))


class FakeHTTP:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": json.loads(body), "timeout": timeout})
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return r


def err(status, message="x", headers=None):
    return status, headers or {}, json.dumps({"error": {"status": "ERR", "message": message}}).encode()


def make_session(http, key=FAKE_KEY, max_calls=None, provider="gemini", live=None):
    s = NarratorSession(parse_json_script(SAMPLE), backend=LocalFileBackend(), reply_mode="llm")
    client = lp.GeminiClient(http=http, key_getter=lambda: key)
    s.reactor = lp.Reactor(provider, client if provider == "gemini" else (lp.XAIClient(live) if live else None), max_calls)
    s.opening()
    return s


def until_pickup(s):
    while not s.step().get("pickup"):
        pass


class ProviderTests(unittest.TestCase):
    def test_default_model_is_free_tier_flash_lite(self):
        self.assertEqual(lp.DEFAULT_GEMINI_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(lp.GeminiClient(key_getter=lambda: "k").model, "gemini-3.5-flash-lite")
        with mock.patch.dict(os.environ, {"TEATENDER_GEMINI_MODEL": "gemini-3.1-flash-lite"}):
            self.assertEqual(lp.GeminiClient().model, "gemini-3.1-flash-lite")
        self.assertEqual(lp.GeminiClient(model="m1").model, "m1")

    def test_request_shape_key_only_in_header(self):
        http = FakeHTTP(gem_ok("聞かせてくれて、ありがとうございます。"))
        out = lp.GeminiClient(http=http, key_getter=lambda: FAKE_KEY, timeout=5).generate("SYS", "USER", 300)
        c = http.calls[0]
        self.assertEqual(c["method"], "POST")
        self.assertTrue(c["url"].endswith("/models/gemini-3.5-flash-lite:generateContent"))
        self.assertNotIn(FAKE_KEY, c["url"])
        self.assertEqual(c["headers"]["x-goog-api-key"], FAKE_KEY)
        self.assertNotIn(FAKE_KEY, json.dumps(c["body"]))
        self.assertEqual(c["body"]["systemInstruction"]["parts"][0]["text"], "SYS")
        self.assertEqual(c["body"]["generationConfig"]["maxOutputTokens"], 300)
        self.assertEqual(c["timeout"], 5)
        self.assertEqual((out["text"], out["tin"], out["tout"]), ("聞かせてくれて、ありがとうございます。", 120, 20))

    def test_thought_parts_are_ignored(self):
        body = {"candidates": [{"content": {"parts": [{"text": "考え中", "thought": True}, {"text": "なるほど。"}]}}]}
        http = FakeHTTP((200, {}, json.dumps(body, ensure_ascii=False).encode()))
        self.assertEqual(lp.GeminiClient(http=http, key_getter=lambda: "k").generate("s", "u")["text"], "なるほど。")

    def test_status_mapping(self):
        for status, reason in ((429, "rate_limit"), (402, "resource_exhausted"), (500, "server"), (503, "server"), (401, "auth"), (403, "auth"), (400, "bad_request")):
            with self.assertRaises(lp.LLMUnavailable) as cm:
                lp.GeminiClient(http=FakeHTTP(err(status)), key_getter=lambda: "k").generate("s", "u")
            self.assertEqual(cm.exception.reason, reason, status)

    def test_blocked_and_empty(self):
        blocked = (200, {}, json.dumps({"promptFeedback": {"blockReason": "SAFETY"}}).encode())
        with self.assertRaises(lp.LLMUnavailable) as cm:
            lp.GeminiClient(http=FakeHTTP(blocked), key_getter=lambda: "k").generate("s", "u")
        self.assertEqual(cm.exception.reason, "blocked")
        with self.assertRaises(lp.LLMUnavailable) as cm:
            lp.GeminiClient(http=FakeHTTP(gem_ok("  ")), key_getter=lambda: "k").generate("s", "u")
        self.assertEqual(cm.exception.reason, "bad_response")

    def test_default_http_maps_timeout_and_network(self):
        with mock.patch.object(urllib.request, "urlopen", side_effect=socket.timeout()):
            with self.assertRaises(lp.LLMUnavailable) as cm:
                lp.default_http("POST", "https://x", {}, b"", 1)
            self.assertEqual(cm.exception.reason, "timeout")
        with mock.patch.object(urllib.request, "urlopen", side_effect=urllib.error.URLError(socket.timeout())):
            with self.assertRaises(lp.LLMUnavailable) as cm:
                lp.default_http("POST", "https://x", {}, b"", 1)
            self.assertEqual(cm.exception.reason, "timeout")
        with mock.patch.object(urllib.request, "urlopen", side_effect=urllib.error.URLError("dns")):
            with self.assertRaises(lp.LLMUnavailable) as cm:
                lp.default_http("POST", "https://x", {}, b"", 1)
            self.assertEqual(cm.exception.reason, "network")

    def test_clean_reply(self):
        self.assertEqual(lp.clean_reply("「そうなんですね。」\n"), "そうなんですね。")
        self.assertEqual(lp.clean_reply("なるほど（間）そうですか。"), "なるほど そうですか。")
        for bad in ("", "どう思いますか？", "x" * 200, "hello world", "詳しくは http://x.example", "あ" * 81):
            self.assertIsNone(lp.clean_reply(bad), bad)

    def test_prompt_rules_present(self):
        for k in ("冗談", "実在の人物名・曲名", "台本の内容は変えない", "質問はしない", "60字以内", "データです"):
            self.assertIn(k, lp.SYSTEM_PROMPT)


class SessionTests(unittest.TestCase):
    def test_success_mid_segment_uses_llm_reply_and_mid_return_line(self):
        http = FakeHTTP(dec("on_topic", "歌詞の話ですね。"))
        s = make_session(http)
        s.step()
        before = [ln.raw for ln in s.script.lines]
        res = s.interrupt("歌詞って大事ですよね")
        i = res["interrupt"]
        self.assertEqual(i["reaction"], "歌詞の話ですね。")
        self.assertEqual((i["bridge"], i["return_source"]), ("では、オープニングの続きです。", "mid_return_line"))
        self.assertEqual(res["ai"]["label"], "AI: Gemini")
        self.assertTrue(res["ai"]["free_tier"])
        self.assertEqual(res["ai"]["cost_note"], "無料枠（0円）")
        self.assertEqual([ln.raw for ln in s.script.lines], before)           # 台本は変わらない
        user = json.loads(http.calls[0]["body"]["contents"][0]["parts"][0]["text"])
        self.assertFalse(user["waiting_at_ask"])
        self.assertEqual(user["listener"], "歌詞って大事ですよね")
        self.assertEqual(user["segment_label"], "オープニング")
        self.assertIn("どうも。今日は歌の話です。", user["segment_lines_so_far"])
        self.assertEqual(user["ask"], "最近、昔の歌を聞きましたか？")
        self.assertEqual(user["all_segment_labels"], ["オープニング", "ネタ1：歌詞"])
        self.assertEqual(http.calls[0]["body"]["generationConfig"]["responseMimeType"], "application/json")

    def test_reply_at_ask_uses_return_line(self):
        http = FakeHTTP(dec("on_topic", "教えてくれて、ありがとうございます。"))
        s = make_session(http)
        until_pickup(s)
        i = s.interrupt("中学のころの歌を、たまに聞きます")["interrupt"]
        self.assertEqual((i["bridge"], i["return_source"]), ("聞きましたか。それでは、次の話です。", "return_line"))
        self.assertEqual(i["reaction"], "教えてくれて、ありがとうございます。")
        user = json.loads(http.calls[0]["body"]["contents"][0]["parts"][0]["text"])
        self.assertTrue(user["waiting_at_ask"])


    def assert_fallback(self, res, label):
        i = res["interrupt"]
        self.assertIn(i["reaction"], NEUTRAL_ACKS)
        self.assertEqual(res["ai"]["state"], "fallback")
        self.assertEqual(res["ai"]["label"], label)
        self.assertTrue(i["bridge"])
        self.assertIn("return", [e["kind"] for e in res["events"]])           # 戻りの一言は出る

    def test_429_falls_back_then_cools_down(self):
        t = [100.0]
        http = FakeHTTP(err(429, "quota", {"retry-after": "20"}))
        s = make_session(http)
        s.reactor.clock = lambda: t[0]
        s.step()
        self.assert_fallback(s.interrupt("歌詞って大事ですよね"), "AI: 台本のみ（混雑）")
        self.assertEqual(len(http.calls), 1)
        t[0] += 5                                                              # 冷却中は呼ばない
        self.assert_fallback(s.interrupt("いい歌でした"), "AI: 台本のみ（混雑）")
        self.assertEqual(len(http.calls), 1)
        t[0] += 30                                                             # 冷却が終われば再開
        http.responses = [dec("on_topic", "聞かせてくれて、ありがとうございます。")]
        res = s.interrupt("また聞きたいです")
        self.assertEqual(res["ai"]["state"], "ok")
        self.assertEqual(len(http.calls), 2)

    def test_5xx_falls_back(self):
        s = make_session(FakeHTTP(err(503)))
        s.step()
        self.assert_fallback(s.interrupt("歌詞って大事ですよね"), "AI: 台本のみ（通信エラー）")

    def test_timeout_falls_back(self):
        s = make_session(FakeHTTP(lp.LLMUnavailable("timeout")))
        s.step()
        self.assert_fallback(s.interrupt("歌詞って大事ですよね"), "AI: 台本のみ（時間切れ）")

    def test_missing_key_falls_back_without_http(self):
        http = FakeHTTP(dec("on_topic", "使われない"))
        s = make_session(http, key="")
        s.step()
        self.assert_fallback(s.interrupt("歌詞って大事ですよね"), "AI: 台本のみ（キー未設定）")
        self.assertEqual(http.calls, [])

    def test_cap_reached(self):
        http = FakeHTTP(dec("on_topic", "聞かせてくれて、ありがとうございます。"))
        s = make_session(http, max_calls=2)
        s.step()
        for n in range(2):
            self.assertEqual(s.interrupt("いい歌ですね")["ai"]["state"], "ok")
        res = s.interrupt("もう一度、いい歌ですね")
        self.assert_fallback(res, "AI: 台本のみ（上限）")
        self.assertEqual(len(http.calls), 2)                                    # 上限を超えて呼ばない

    def test_cap_default_and_env(self):
        self.assertEqual(lp.Reactor("gemini").max_calls, 30)
        with mock.patch.dict(os.environ, {"TEATENDER_LLM_MAX_CALLS": "7"}):
            self.assertEqual(lp.Reactor("gemini").max_calls, 7)

    def test_unusable_reply_is_rejected(self):
        s = make_session(FakeHTTP(dec("on_topic", "どう思いますか？")))
        s.step()
        self.assert_fallback(s.interrupt("歌詞って大事ですか"), "AI: 台本のみ（返答を使えず）")

    def test_reply_blocked_by_house_rules_is_not_used(self):
        s = make_session(FakeHTTP(dec("on_topic", "なるほど、そのとおりです。")))
        s.step()
        self.assert_fallback(s.interrupt("歌詞って大事ですよね"), "AI: 台本のみ（返答を使えず）")

    def test_end_and_sensitive_do_not_call_llm(self):
        http = FakeHTTP(dec("on_topic", "なるほど。"))
        s = make_session(http)
        s.step()
        s.interrupt("終わり")
        self.assertEqual(http.calls, [])

    def test_mock_provider_keeps_old_behaviour_and_never_calls(self):
        http = FakeHTTP(dec("on_topic", "呼ばれない"))
        s = NarratorSession(parse_json_script(SAMPLE), backend=LocalFileBackend(), reply_mode="llm")
        s.reactor = lp.make_reactor("mock", http=http)
        s.opening()
        s.step()
        res = s.interrupt("歌詞って大事ですよね")
        self.assertEqual(http.calls, [])
        self.assertIsNone(res["ai"])
        self.assertNotIn(res["interrupt"]["reaction"], NEUTRAL_ACKS)

    def test_xai_not_enabled_without_live_and_works_with_fake_live(self):
        r = lp.make_reactor("xai")
        text, info = r.react({"listener": "こんにちは"})
        self.assertIsNone(text)
        self.assertEqual(info["label"], "AI: 台本のみ（未許可）")

        class FakeLive:
            def single(self, messages, max_tokens):
                return json.dumps({"class": "on_topic", "reply": "こんにちは、と聞こえました。"}, ensure_ascii=False), 10, 5
        r = lp.make_reactor("xai", live=FakeLive())
        text, info = r.react({"listener": "こんにちは"})
        self.assertEqual((text["reply"], info["label"]), ("こんにちは、と聞こえました。", "AI: xAI"))

        class CapLive:
            def single(self, messages, max_tokens):
                raise radio.CapReached()
        text, info = lp.make_reactor("xai", live=CapLive()).react({"listener": "こんにちは"})
        self.assertEqual((text, info["reason"]), (None, "cap"))

    def test_key_never_appears_in_output_logs_or_responses(self):
        leaky = err(500, "oops " + FAKE_KEY)
        http = FakeHTTP(dec("on_topic", "聞かせてくれて、ありがとうございます。"), leaky, err(429, "key=" + FAKE_KEY), lp.LLMUnavailable("timeout"))
        out, errb = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(out), contextlib.redirect_stderr(errb), \
                mock.patch.object(app, "LOG_DIR", Path(d)):
            s = make_session(http)
            s.session_id = "a" * 32
            s.reactor.clock = lambda: 10 ** 9                                   # 冷却を無視して全部呼ぶ
            s.step()
            results = [s.interrupt(t) for t in ("いい歌ですね", "そうですね", "なるほど", "ですよね")]
            state = app.AppState()
            state.write_log(s)
            blob = json.dumps(results, ensure_ascii=False, default=str) + json.dumps(s.reactor.history, ensure_ascii=False) \
                + json.dumps(s.reactor.last) + json.dumps(state.llm_status(), ensure_ascii=False) \
                + "".join(p.read_text(encoding="utf-8") for p in Path(d).iterdir())
        self.assertNotIn(FAKE_KEY, blob + out.getvalue() + errb.getvalue())
        try:
            lp.GeminiClient(http=FakeHTTP(leaky), key_getter=lambda: FAKE_KEY).generate("s", "u")
        except lp.LLMUnavailable as e:
            self.assertNotIn(FAKE_KEY, str(e))
            self.assertNotIn(FAKE_KEY, repr(e))


class AppTests(unittest.TestCase):
    def serve(self, state):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(state))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        (d / "t.json").write_text(json.dumps(SAMPLE, ensure_ascii=False), encoding="utf-8")
        (d / "manifest.json").write_text(json.dumps({"scripts": [{"file": "t.json", "status": "使用OK"}]}), encoding="utf-8")
        for p in (mock.patch.object(app, "JSON_SCRIPTS_DIR", d), mock.patch.object(app, "LOG_DIR", d / "logs"),
                  mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("実ネットワークは使いません"))):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def post(base, path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        return json.loads(_real_urlopen(req).read())

    def test_status_lists_three_options_mock_default_xai_unavailable(self):
        env = {k: v for k, v in os.environ.items()
               if k not in (lp.GEMINI_KEY_ENV, lp.GEMINI_PAID_KEY_ENV, lp.GROQ_KEY_ENV, lp.OPENAI_KEY_ENV, "TEATENDER_LLM")}
        with mock.patch.dict(os.environ, env, clear=True):
            state = app.AppState()
            st = json.loads(_real_urlopen(self.serve(state) + "/api/status").read())["llm"]
            self.assertEqual(st["default"], "mock")
            vals = [o["value"] for o in st["options"]]
            self.assertEqual(vals, ["mock", "gemini", "gemini_paid", "groq", "openai"])
            by = {o["value"]: o for o in st["options"]}
            self.assertTrue(by["mock"]["available"])
            self.assertFalse(by["gemini_paid"]["available"])
            self.assertFalse(by["groq"]["available"])
            self.assertFalse(by["openai"]["available"])
            self.assertEqual(by["gemini"]["cost"], "無料枠（0円）")
            self.assertEqual(st["max_calls"], 30)

    def test_status_defaults_to_gemini_when_key_present(self):
        with mock.patch.dict(os.environ, {lp.GEMINI_KEY_ENV: "test-key", "TEATENDER_LLM": ""}, clear=False):
            state = app.AppState()
            st = json.loads(_real_urlopen(self.serve(state) + "/api/status").read())["llm"]
            self.assertEqual(st["default"], "gemini")

    def test_start_gemini_without_key_falls_back_and_show_goes_on(self):
        env = {k: v for k, v in os.environ.items() if k != lp.GEMINI_KEY_ENV}
        with mock.patch.dict(os.environ, env, clear=True):
            base = self.serve(app.AppState())
            r = self.post(base, "/api/start", {"engine": "narrator", "script": "t.json", "llm": "gemini", "reply_mode": "llm"})
            self.assertEqual(r["llm"], "gemini")
            sid = r["session_id"]
            self.post(base, "/api/next", {"session_id": sid})
            res = self.post(base, "/api/interrupt", {"session_id": sid, "text": "歌詞って大事ですよね"})
            self.assertEqual(res["ai"]["label"], "AI: 台本のみ（キー未設定）")
            self.assertEqual(res["interrupt"]["bridge"], "では、オープニングの続きです。")
            self.assertEqual(self.post(base, "/api/next", {"session_id": sid})["kind"], "line")

    def test_start_gemini_with_mock_http(self):
        http = FakeHTTP(dec("on_topic", "聞かせてくれて、ありがとうございます。"))
        with mock.patch.dict(os.environ, {lp.GEMINI_KEY_ENV: FAKE_KEY}):
            state = app.AppState(llm="gemini")
            state.llm_http = http
            base = self.serve(state)
            r = self.post(base, "/api/start", {"engine": "narrator", "script": "t.json", "reply_mode": "llm"})  # Gemini 返事を検証
            self.assertEqual(r["ai"]["label"], "AI: Gemini")
            self.post(base, "/api/next", {"session_id": r["session_id"]})
            res = self.post(base, "/api/interrupt", {"session_id": r["session_id"], "text": "いい歌ですね"})
            self.assertEqual(res["interrupt"]["reaction"], "聞かせてくれて、ありがとうございます。")
            self.assertEqual(len(http.calls), 1)

    def test_session_choice_overrides_default_and_invalid_rejected(self):
        base = self.serve(app.AppState(llm="gemini"))
        r = self.post(base, "/api/start", {"engine": "narrator", "script": "t.json", "llm": "mock"})
        self.assertEqual(r["ai"]["provider"], "mock")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post(base, "/api/start", {"engine": "narrator", "script": "t.json", "llm": "bogus"})
        self.assertEqual(cm.exception.code, 400)

    def test_xai_selected_without_live_falls_back_never_calls(self):
        base = self.serve(app.AppState())
        r = self.post(base, "/api/start", {"engine": "narrator", "script": "t.json", "llm": "xai", "reply_mode": "llm"})
        self.post(base, "/api/next", {"session_id": r["session_id"]})
        res = self.post(base, "/api/interrupt", {"session_id": r["session_id"], "text": "いい歌ですね"})
        self.assertEqual(res["ai"]["label"], "AI: 台本のみ（未許可）")

    def test_default_llm_is_never_xai(self):
        # キー有無で mock/gemini は変わるが、既定が xAI になることはない
        default_llm = app.AppState().llm
        self.assertNotEqual(default_llm, "xai")
        self.assertIn(default_llm, ("mock", "gemini"))
        self.assertEqual(app.AppState(llm="xai").llm, "xai")      # 明示したときだけ
        self.assertEqual(app.AppState(llm="nonsense").llm, "mock")

    def test_ui_has_llm_selector_and_badge(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="llm"', html)
        self.assertIn('id="aiBadge"', html)
        self.assertIn("無料枠（0円）", js)
        self.assertIn("setAI(r.ai)", js)


class ReplyCheckTests(unittest.TestCase):
    BAD = ["あのころを思い出して、胸が熱くなりますよね。", "私も好きです。", "僕も聞いていました。", "泣けますよね。", "懐かしくて、いい歌です。",
           "うれしいです。", "みんなそうですよね。", "きっとそうだと思います。", "よくわかります。", "共感します。", "私は楽しいです。",
           "昔の歌って、いいですよね。", "誰でもそうなりますよ。", "懐かしいですね。", "涙が出そうです。", "同じ気持ちです。"]
    GOOD = ["昔の歌の話ですね。", "高校のころの歌を思い出したんですね。", "雨が降っているんですね。", "聞かせてくれて、ありがとうございます。",
            "応援ソングの話ですね。", "朝から雨だったんですね。"]

    def test_bad_patterns_rejected(self):
        for s in self.BAD:
            self.assertIsNotNone(lp.check_reply(s), s)

    def test_plain_reflections_accepted(self):
        for s in self.GOOD:
            self.assertIsNone(lp.check_reply(s), s)

    def test_bad_reply_in_session_is_replaced_by_echo_and_keeps_class(self):
        for bad in self.BAD[:6]:
            s = make_session(FakeHTTP(dec("on_topic", bad)))
            s.step()
            res = s.interrupt("応援ソングの話をします")
            self.assertEqual(res["interrupt"]["reaction"], "応援ソングの話をするんですね。", bad)
            self.assertEqual(res["ai"]["reply_source"], "echo")
            self.assertEqual(res["ai"]["class"], "on_topic")

    def test_bad_reply_with_unechoable_listener_falls_back_to_neutral(self):
        for bad in self.BAD[:6]:
            s = make_session(FakeHTTP(dec("on_topic", bad)))
            s.step()
            res = s.interrupt("歌詞って大事ですか")
            self.assertIn(res["interrupt"]["reaction"], NEUTRAL_ACKS, bad)
            self.assertEqual(res["ai"]["label"], "AI: 台本のみ（返答を使えず）")
            self.assertEqual(res["ai"]["class"], "on_topic")

    def test_prompt_forbids_feelings_and_overclaims(self):
        for k in ("自分（ホスト）の感情・体験・好みは言わない", "決めつけない", "実際に言ったことだけ", "「みんな」"):
            self.assertIn(k, lp.SYSTEM_PROMPT)


class DecisionTests(unittest.TestCase):
    def test_strict_json(self):
        self.assertEqual(lp.parse_decision(' {"class":"tangent","reply":"雨ですね。"} \n')["class"], "tangent")
        for bad in ("", "OK", '{"class":"tangent"}', '{"class":"maybe","reply":"x"}', '{"class":"answer","reply":3}',
                    '```json\n{"class":"answer","reply":"はい。"}\n```', '前置き {"class":"answer","reply":"x"}', "[1]"):
            with self.assertRaises(lp.LLMUnavailable, msg=bad) as cm:
                lp.parse_decision(bad)
            self.assertEqual(cm.exception.reason, "bad_json")

    def test_llm_class_on_topic_for_song_remark_in_song_segment(self):
        s = make_session(FakeHTTP(dec("on_topic", "昔の歌の話ですね。")))
        s.step()
        res = s.interrupt("昔の歌って、いいですよね")
        i = res["interrupt"]
        self.assertEqual((i["class"], i["parked"], i["ai_class"]), ("on_topic", False, "on_topic"))
        self.assertEqual(i["reaction"], "昔の歌の話ですね。")
        self.assertEqual(i["return_source"], "mid_return_line")
        self.assertIn("AIの判定", i["reason"])

    def test_llm_tangent_is_parked(self):
        s = make_session(FakeHTTP(dec("tangent", "雨が降っているんですね。")))
        s.step()
        i = s.interrupt("今日は朝から雨が降っていますね")["interrupt"]
        self.assertEqual((i["class"], i["parked"]), ("tangent", True))
        self.assertEqual(i["return_source"], "mid_return_line")

    def test_llm_answer_at_ask_is_pickup_reply_not_parked(self):
        s = make_session(FakeHTTP(dec("answer", "高校のころの歌を思い出したんですね。")))
        until_pickup(s)
        i = s.interrupt("高校のころの歌を思い出しました")["interrupt"]
        self.assertEqual((i["class"], i["parked"], i["return_source"]), ("pickup_reply", False, "return_line"))
        self.assertEqual(i["reaction"], "高校のころの歌を思い出したんですね。")

    def test_llm_answer_outside_ask_counts_as_on_topic(self):
        s = make_session(FakeHTTP(dec("answer", "歌の話ですね。")))
        s.step()
        self.assertEqual(s.interrupt("昔の歌が好きでした")["interrupt"]["class"], "on_topic")

    def test_llm_tangent_at_ask_is_still_tangent(self):
        s = make_session(FakeHTTP(dec("tangent", "雨が降っているんですね。")))
        until_pickup(s)
        i = s.interrupt("今日は雨ですね")["interrupt"]
        self.assertEqual((i["class"], i["parked"]), ("tangent", True))

    def test_llm_end_goes_to_closing(self):
        s = make_session(FakeHTTP(dec("end", "ここで終わりにしますね。")))
        s.step()
        res = s.interrupt("そろそろ番組を終わりにしてください、ありがとう")
        self.assertEqual(res["interrupt"]["class"], "end")
        self.assertEqual(s.script.segments[s.script.lines[s.pos].seg].kind, "closing")

    def test_bad_json_falls_back_to_heuristic_class_and_neutral_reply(self):
        for raw in ("これはJSONではありません", '{"class": "on_topic"}'):
            s = make_session(FakeHTTP(gem_ok(raw)))
            s.step()
            res = s.interrupt("歌詞って大事ですよね")
            self.assertEqual(res["ai"]["label"], "AI: 台本のみ（返答を読めず）")
            self.assertIn(res["interrupt"]["reaction"], NEUTRAL_ACKS)
            self.assertEqual(res["interrupt"]["class"], "on_topic")       # キーワード判定に戻る

    def test_one_call_per_listener_message(self):
        http = FakeHTTP(dec("on_topic", "歌の話ですね。"))
        s = make_session(http)
        s.step()
        for t in ("歌詞って大事ですよね", "歌が好きでした", "昔の歌ですね"):
            s.interrupt(t)
        self.assertEqual(len(http.calls), 3)


class HeuristicTests(unittest.TestCase):
    def mock_session(self, script=SAMPLE):
        s = NarratorSession(parse_json_script(script), backend=LocalFileBackend(), reply_mode="llm")
        s.opening()
        return s

    def test_song_remark_is_on_topic_without_llm(self):
        s = self.mock_session()
        s.step()
        i = s.interrupt("昔の歌って、いいですよね")["interrupt"]
        self.assertEqual((i["class"], i["parked"]), ("on_topic", False))

    def test_rain_is_still_a_tangent(self):
        s = self.mock_session()
        s.step()
        i = s.interrupt("今日は朝から雨が降っていますね")["interrupt"]
        self.assertEqual((i["class"], i["parked"]), ("tangent", True))

    def test_topic_match_function(self):
        from narrator.topic_match import topic_match
        script = "どうも。今日は、学生のころに聞いていた応援ソングの話です。歌を聞いた。歌が好き。歌詞が残っている。将来の話"
        self.assertEqual(topic_match("昔の歌って、いいですよね", script), "歌")
        self.assertEqual(topic_match("応援ソングって懐かしい", script), "応援")
        self.assertEqual(topic_match("将来が不安です", script), "将来")
        self.assertIsNone(topic_match("今日は朝から雨が降っていますね", script))
        self.assertIsNone(topic_match("お腹がすきました", script))
        self.assertIsNone(topic_match("", script))

    def test_fallback_after_429_uses_improved_heuristic_class(self):
        s = make_session(FakeHTTP(err(429)))
        s.step()
        i = s.interrupt("昔の歌って、いいですよね")["interrupt"]
        self.assertEqual((i["class"], i["parked"]), ("on_topic", False))
        self.assertIn(i["reaction"], NEUTRAL_ACKS)


class DisplayTests(unittest.TestCase):
    def test_mode_badge_and_message_meta_follow_the_provider(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for k in ("GEMINI 無料枠", "Gemini 無料枠・0円", "台本どおり", "setMode(", "metaLine(", "再生成1回", "返事は言い換えで代用"):
            self.assertIn(k, js)
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("モック既定。有料APIは呼びません", html)


CTX = {"listener": "応援ソングって、懐かしいですよね", "segment_label": "オープニング", "ask": "学生のころによく聞いていた応援ソング、思い出せますか？"}


class NoveltyTests(unittest.TestCase):
    def test_new_content_words_are_found(self):
        import reply_guard as rg
        self.assertEqual(rg.novel_words("昔よく聞いていた応援ソングを思い出したんですね。", CTX), ["昔"])
        self.assertIn("青春", rg.novel_words("青春の歌ですね。", CTX))
        self.assertIn("ギター", rg.novel_words("ギターの話ですね。", CTX))
        self.assertIn("いつも", rg.novel_words("応援ソングをいつも聞いていたんですね。", {"listener": "応援ソングを聞いていました"}))

    def test_words_from_listener_label_ask_and_connectors_pass(self):
        import reply_guard as rg
        for ok in ("応援ソングが懐かしいんですね。", "応援ソングの話ですね。", "学生のころの応援ソングの話ですね。", "聞かせてくれて、ありがとうございます。",
                   "ありがとうございます、聞こえています。", "オープニングの続きですね。"):
            self.assertEqual(rg.novel_words(ok, CTX), [], ok)

    def test_fullwidth_and_digits_are_normalised(self):
        import reply_guard as rg
        self.assertEqual(rg.novel_words("２０代の話ですね。", {"listener": "20代のころの話です"}), [])
        self.assertEqual(rg.novel_words("30代の話ですね。", {"listener": "20代のころの話です"}), ["30"])

    def test_echo_templates(self):
        import reply_guard as rg
        cases = {"応援ソングって、懐かしいですよね": "応援ソングって、懐かしいんですね。",
                 "昔の歌って、いいですよね": "昔の歌って、いいんですね。",
                 "高校のころに聞いていた歌を思い出しました": "高校のころに聞いていた歌を思い出したんですね。",
                 "今日は朝から雨が降っていますね": "今日は朝から雨が降っているんですね。",
                 "将来が不安です": "将来が不安なんですね。",
                 "お腹が空きました": "お腹が空きました、ということですね。"}
        for k, v in cases.items():
            self.assertEqual(rg.echo_reply(k), v, k)
        for k in ("", "どう思いますか？", "歌詞って大事ですか", "http://example.com の話です", "あ" * 60):
            self.assertIsNone(rg.echo_reply(k), k)
        for v in cases.values():
            self.assertIsNone(lp.check_reply(v), v)         # 言い換えも返事の検査に通る

    def test_prompt_says_only_use_listener_words(self):
        for k in ("言っていないことを足さない", "「〇〇なんですね。」", "言葉だけ"):
            self.assertIn(k, lp.SYSTEM_PROMPT)
        self.assertIn("{words}", lp.STRICT_ADDENDUM)

    def run_one(self, *responses, max_calls=None, text="歌って、懐かしいですよね", at_ask=False):
        http = FakeHTTP(*responses)
        s = make_session(http, max_calls=max_calls)
        if at_ask:
            until_pickup(s)
        else:
            s.step()
        return s, http, s.interrupt(text)

    def test_clean_reply_needs_one_call(self):
        s, http, res = self.run_one(dec("on_topic", "歌が懐かしいんですね。"))
        self.assertEqual((len(http.calls), res["ai"]["reply_source"], res["ai"]["retried"]), (1, "llm", False))
        self.assertEqual(res["interrupt"]["reaction"], "歌が懐かしいんですね。")

    def test_added_content_triggers_one_stricter_retry(self):
        s, http, res = self.run_one(dec("on_topic", "学生のころによく聞いていた歌ですね。"), dec("on_topic", "歌が懐かしいんですね。"))
        self.assertEqual(len(http.calls), 2)
        self.assertEqual((res["ai"]["reply_source"], res["ai"]["retried"], res["ai"]["state"]), ("retry", True, "ok"))
        self.assertEqual(res["interrupt"]["reaction"], "歌が懐かしいんですね。")
        second = http.calls[1]["body"]["contents"][0]["parts"][0]["text"]
        self.assertIn("やり直し", second)
        self.assertIn("学生", second)
        self.assertEqual(s.reactor.calls, 2)                       # やり直しも同じ上限に数える

    def test_retry_also_bad_uses_echo(self):
        s, http, res = self.run_one(dec("on_topic", "学生のころによく聞いていた歌ですね。"), dec("on_topic", "高校の青春の歌ですね。"))
        self.assertEqual(len(http.calls), 2)
        self.assertEqual(res["interrupt"]["reaction"], "歌って、懐かしいんですね。")
        self.assertEqual((res["ai"]["reply_source"], res["ai"]["label"]), ("echo", "AI: Gemini（返事は言い換え）"))
        self.assertEqual(res["interrupt"]["class"], "on_topic")

    def test_retry_unusable_json_uses_echo(self):
        s, http, res = self.run_one(dec("on_topic", "学生のころによく聞いていた歌ですね。"), gem_ok("OK"))
        self.assertEqual(res["interrupt"]["reaction"], "歌って、懐かしいんですね。")

    def test_retry_respects_call_cap(self):
        s, http, res = self.run_one(dec("on_topic", "学生のころによく聞いていた歌ですね。"), max_calls=1)
        self.assertEqual(len(http.calls), 1)
        self.assertEqual(res["interrupt"]["reaction"], "歌って、懐かしいんですね。")

    def test_retry_429_uses_echo_and_cools_down(self):
        s, http, res = self.run_one(dec("on_topic", "学生のころによく聞いていた歌ですね。"), err(429))
        self.assertEqual(len(http.calls), 2)
        self.assertEqual(res["interrupt"]["reaction"], "歌って、懐かしいんですね。")
        s.interrupt("歌って、いいですよね")
        self.assertEqual(len(http.calls), 2)                        # 冷却中：呼ばない

    def test_emotion_claim_is_not_retried_but_echoed(self):
        s, http, res = self.run_one(dec("on_topic", "胸が熱くなりますよね。"))
        self.assertEqual(len(http.calls), 1)
        self.assertEqual(res["interrupt"]["reaction"], "歌って、懐かしいんですね。")

    def test_nothing_echoable_falls_back_to_neutral_after_retry(self):
        s, http, res = self.run_one(dec("on_topic", "学生のころによく聞いていた歌ですね。"), dec("on_topic", "青春の歌ですね。"), text="歌詞って大事ですか")
        self.assertEqual(len(http.calls), 2)
        self.assertIn(res["interrupt"]["reaction"], NEUTRAL_ACKS)
        self.assertEqual(res["ai"]["label"], "AI: 台本のみ（返答を使えず）")

    def test_end_class_is_not_retried_or_echoed(self):
        s, http, res = self.run_one(dec("end", "ここまでありがとうございました、楽しい旅でした。"), text="そろそろ番組を終わりにしてください、ありがとう")
        self.assertEqual(len(http.calls), 1)
        self.assertNotIn("旅", res["interrupt"]["reaction"])

    def test_answer_at_ask_with_added_content_is_retried_and_keeps_return_line(self):
        s, http, res = self.run_one(dec("answer", "中学のころに毎日聞いていた歌ですね。"), dec("answer", "昔の歌を聞いたんですね。"),
                                    text="昔の歌を聞きました", at_ask=True)
        i = res["interrupt"]
        self.assertEqual((i["class"], i["return_source"]), ("pickup_reply", "return_line"))
        self.assertEqual(i["reaction"], "昔の歌を聞いたんですね。")
        self.assertEqual(len(http.calls), 2)

    def test_two_listener_messages_cost_at_most_two_calls_each(self):
        http = FakeHTTP(dec("on_topic", "学生の歌ですね。"))
        s = make_session(http)
        s.step()
        s.interrupt("歌って、懐かしいですよね")
        s.interrupt("歌って、いいですよね")
        self.assertLessEqual(len(http.calls), 4)

    def test_key_not_in_results(self):
        s, http, res = self.run_one(dec("on_topic", "学生のころによく聞いていた歌ですね。"), dec("on_topic", "高校の青春の歌ですね。"))
        self.assertNotIn(FAKE_KEY, json.dumps(res, ensure_ascii=False))
        self.assertNotIn(FAKE_KEY, json.dumps(s.reactor.history, ensure_ascii=False))


_real_urlopen = urllib.request.urlopen


if __name__ == "__main__":
    unittest.main()
