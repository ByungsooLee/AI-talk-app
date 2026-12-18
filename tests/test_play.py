"""試す版（/play）のテスト：割り込み → 会話（hold）→ 台本へ戻る（resume）の状態、設定の切り替え、声、合言葉。
通信はしない（Gemini は偽の HTTP、AivisSpeech は呼ばない）。"""
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import llm_provider as lp  # noqa: E402
import voice  # noqa: E402
from narrator import NarratorSession, SfxCatalog  # noqa: E402
from narrator.json_script import parse_json_script  # noqa: E402
from narrator.sfx_catalog import CatalogBackend  # noqa: E402

SCRIPT = {
    "id": "play-test-01", "title": "テスト台本",
    "segments": [
        {"seg_id": "s1", "label": "オープニング", "lines": ["一行目です。", "二行目です。", "三行目です。"],
         "ask": "あなたはどうですか？", "return_line": "では、次の話です。", "mid_return_line": "では、オープニングに戻ります。",
         "cues": [{"at": 2, "type": "sfx", "mood": "はっと気づく音"}]},
        {"seg_id": "s2", "label": "ネタ1", "lines": ["四行目です。", "五行目です。", "六行目です。"],
         "ask": None, "return_line": "では、締めです。", "mid_return_line": "では、ネタ1の続きです。", "cues": []},
        {"seg_id": "s3", "label": "締め", "lines": ["おしまいです。"], "ask": None, "return_line": None, "mid_return_line": None, "cues": []},
    ],
}


def session(**kw):
    cat = SfxCatalog.load(scene_profile="dandy")
    return NarratorSession(parse_json_script(json.loads(json.dumps(SCRIPT))), backend=CatalogBackend(cat), sfx_catalog=cat, **kw)


def speech(r):
    return [e["text"] for e in r["events"] if e["kind"] == "speech"]


def step_to(s, line):
    r = None
    while True:
        r = s.step()
        if r.get("line") == line:
            return r


class HoldAndResume(unittest.TestCase):
    def test_mid_line_barge_in_rewinds_and_uses_mid_return_line(self):
        s = session()
        r = step_to(s, 1)
        r = s.interrupt("それ、わかる", hold=True, cut_line=1)
        i = r["interrupt"]
        self.assertTrue(i["held"])
        self.assertTrue(i["rewound"])
        self.assertNotIn("では、オープニングに戻ります。", speech(r))         # hold 中は戻りの一言を言わない
        self.assertFalse(any(e["kind"] == "return" for e in r["events"]))
        self.assertIsNotNone(s.held)
        r = s.resume()
        self.assertEqual(r["return_source"], "mid_return_line")
        self.assertEqual(speech(r), ["では、オープニングに戻ります。"])
        self.assertIsNone(s.held)
        self.assertEqual(s.step()["line"], 1)                                 # 言いかけの行から言い直す

    def test_without_cut_line_resumes_at_next_line(self):
        s = session()
        step_to(s, 1)
        s.interrupt("なるほど", hold=True)
        s.resume()
        self.assertEqual(s.step()["line"], 2)

    def test_cut_line_that_is_not_the_last_spoken_line_is_ignored(self):
        s = session()
        step_to(s, 2)
        r = s.interrupt("うん", hold=True, cut_line=0)
        self.assertFalse(r["interrupt"]["rewound"])
        s.resume()
        self.assertEqual(s.step()["line"], 3)

    def test_answer_at_ask_uses_return_line_and_is_not_rewound(self):
        s = session()
        r = step_to(s, 3)
        self.assertTrue(r["awaiting_listener"])                             # 問いかけの行
        r = s.interrupt("私は毎朝聞いてます", hold=True, cut_line=3)
        self.assertFalse(r["interrupt"]["rewound"])
        r = s.resume()
        self.assertEqual(r["return_source"], "return_line")
        self.assertEqual(speech(r), ["では、次の話です。"])
        self.assertEqual(s.step()["line"], 4)

    def test_multi_turn_conversation_keeps_the_first_bridge(self):
        s = session()
        step_to(s, 5)
        r1 = s.interrupt("五行目の話、いいね", hold=True, cut_line=5)
        r2 = s.interrupt("もう少し聞きたい", hold=True)
        r3 = s.interrupt("ありがとう", hold=True)
        self.assertEqual([r["interrupt"]["conversation_turn"] for r in (r1, r2, r3)], [1, 2, 3])
        self.assertEqual(r2["interrupt"]["bridge"], r1["interrupt"]["bridge"])
        r = s.resume()
        self.assertEqual(r["conversation_turns"], 3)
        self.assertEqual(r["return_source"], "mid_return_line")
        self.assertEqual(speech(r), ["では、ネタ1の続きです。"])
        self.assertEqual(s.step()["line"], 5)
        log = s.timing_log()
        rets = [x for seg in log["segments"] for x in seg["returns"]]
        self.assertEqual(len(rets), 1)                                      # 戻りは1回だけ記録

    def test_hold_false_finishes_with_the_bridge_like_before(self):
        s = session()
        step_to(s, 4)
        s.interrupt("ふむ", hold=True)
        r = s.interrupt("じゃあ続けて", hold=False)
        self.assertFalse(r["interrupt"]["held"])
        self.assertIn("では、ネタ1の続きです。", speech(r))
        self.assertIsNone(s.held)

    def test_step_while_held_says_the_bridge_first(self):
        s = session()
        step_to(s, 4)
        s.interrupt("へえ", hold=True)
        r = s.step()
        sp = speech(r)
        self.assertEqual(sp[0], "では、ネタ1の続きです。")
        self.assertEqual(r["line"], 5)

    def test_end_inside_conversation_goes_to_closing(self):
        s = session()
        step_to(s, 4)
        s.interrupt("へえ", hold=True)
        r = s.interrupt("終わり", hold=True)
        self.assertEqual(r["interrupt"]["class"], "end")
        self.assertFalse(r["interrupt"]["held"])
        self.assertIsNone(s.held)
        self.assertIn(s.step()["kind"], ("done", "line"))          # 締め（または終わり）へ進む

    def test_resume_without_conversation_is_harmless(self):
        s = session()
        step_to(s, 1)
        r = s.resume()
        self.assertFalse(r["resumed"])
        self.assertEqual(speech(r), [])
        self.assertEqual(s.step()["line"], 2)

    def test_reaction_sfx_is_still_played_in_hold(self):
        s = session()
        step_to(s, 1)
        r = s.interrupt("いい話", hold=True)
        self.assertTrue(any(e["kind"] == "sfx" and e.get("source") == "reaction" for e in r["events"]) or r["interrupt"]["sfx"].get("blocked"))

    def test_next_speech_texts_for_prefetch(self):
        s = session()
        s.step()
        self.assertEqual(s.next_speech_texts(), ["二行目です。"])


class Intro(unittest.TestCase):
    def test_intro_for_each_opening_style(self):
        a = app.intro_for("A", True)
        self.assertEqual(a[0][0], "こんばんは。")
        self.assertIn("teatender です。", a[0])
        self.assertEqual(a[1], [])
        b = app.intro_for("B", False)
        self.assertEqual(b[0][0], "おはようございます。")
        self.assertNotIn("teatender です。", b[0])
        c = app.intro_for("C", True)
        self.assertEqual(c[0], [])
        self.assertEqual(c[1][0], "teatender です。")
        for lines in (a, b, c):
            self.assertIn(app.FRAMING_LINE, lines[0] + lines[1])

    def test_intro_is_spoken_once_before_or_after_the_first_line(self):
        before, after = app.intro_for("A", True)
        s = session(intro_lines=before, intro_after_first=after)
        r = s.step()
        sp = speech(r)
        self.assertEqual(sp[:len(before)], before)
        self.assertEqual(sp[len(before)], "一行目です。")
        self.assertNotIn("こんばんは。", speech(s.step()))
        before, after = app.intro_for("C", True)
        s = session(intro_lines=before, intro_after_first=after)
        sp = speech(s.step())
        self.assertEqual(sp[0], "一行目です。")
        self.assertEqual(sp[1:], after)


class FakeHTTP:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(json.loads(body))
        text = self.replies.pop(0)
        out = {"candidates": [{"content": {"parts": [{"text": json.dumps(text, ensure_ascii=False)}]}}]}
        return 200, {}, json.dumps(out).encode()


class ReplyStyle(unittest.TestCase):
    def reactor(self, style, replies):
        http = FakeHTTP(replies)
        r = lp.Reactor("gemini", lp.GeminiClient(http=http, key_getter=lambda: "k"), max_calls=5, style=style)
        return r, http

    def test_conversation_allows_one_question_and_answers_from_script(self):
        r, http = self.reactor("conversation", [{"class": "on_topic", "reply": "部活の前の歌なんですね。どんな歌でしたか？", "sfx": "none"}])
        d, info = r.react({"listener": "部活の前によく聞いてた", "segment_label": "オープニング"})
        self.assertEqual(d["reply"], "部活の前の歌なんですね。どんな歌でしたか？")
        self.assertEqual(d["sfx"], "none")
        self.assertIn("会話モード", http.calls[0]["systemInstruction"]["parts"][0]["text"])

    def test_strict_rejects_questions(self):
        r, http = self.reactor("strict", [{"class": "on_topic", "reply": "どんな歌でしたか？"}])
        d, info = r.react({"listener": "部活の前によく聞いてた"})
        self.assertNotEqual(d["reply"], "どんな歌でしたか？")
        self.assertNotIn("会話モード", http.calls[0]["systemInstruction"]["parts"][0]["text"])

    def test_two_questions_are_rejected_even_in_conversation(self):
        self.assertIsNone(lp.clean_reply("どうですか？ 本当ですか？", allow_question=True))
        self.assertEqual(lp.clean_reply("「そうなんですね。」"), "そうなんですね。")
        self.assertEqual(lp.clean_reply("「将来」という歌です。"), "「将来」という歌です。")   # 片側だけのかぎかっこは外さない

    def test_conversation_history_is_sent_to_the_llm(self):
        http = FakeHTTP([{"class": "on_topic", "reply": "一行目の話ですね。"}, {"class": "on_topic", "reply": "続きの話ですね。"}])
        s = session(reply_mode="llm")
        s.reactor = lp.Reactor("gemini", lp.GeminiClient(http=http, key_getter=lambda: "k"), max_calls=5, style="conversation")
        step_to(s, 1)
        s.interrupt("一行目、よかった", hold=True)
        s.interrupt("続きも聞きたい", hold=True)
        ctx2 = json.loads(http.calls[1]["contents"][0]["parts"][0]["text"])
        self.assertEqual(ctx2["conversation_so_far"][0]["listener"], "一行目、よかった")

    def test_gemini_failure_falls_back_without_dead_end(self):
        def boom(*a):
            return 429, {}, b"{}"
        s = session(reply_mode="llm")
        s.reactor = lp.Reactor("gemini", lp.GeminiClient(http=boom, key_getter=lambda: "k"), max_calls=5, style="conversation")
        step_to(s, 1)
        r = s.interrupt("こんにちは", hold=True)
        self.assertTrue(speech(r))                                          # 何か返事はする（モックのあいづち）
        self.assertEqual(r["ai"]["state"], "fallback")
        self.assertTrue(s.resume()["resumed"])


class Settings(unittest.TestCase):
    def setUp(self):
        self.state = app.AppState(llm="mock")

    def start(self, **kw):
        body = {"engine": "narrator", "script": "sample_narrator.md", "llm": "mock"}
        body.update(kw)
        return self.state.start(body)

    def test_defaults(self):
        r = self.start()
        self.assertEqual(r["settings"]["scene_profile"], "dandy")
        self.assertEqual(r["settings"]["opening_style"], "A")
        self.assertTrue(r["settings"]["say_name"])
        self.assertEqual(r["settings"]["reply_style"], "conversation")
        self.assertEqual(r["settings"]["reply_mode"], "prepared")
        info = self.state.settings_info()
        self.assertEqual([p["value"] for p in info["scene_profiles"]], ["dandy", "classic", "motif_m1", "motif_m2", "motif_m3"])
        self.assertTrue(info["default_show_unapproved"])
        self.assertEqual(info["default_reply_mode"], "prepared")

    def test_each_scene_profile_switches_the_catalog(self):
        for p in app.SCENE_PROFILES:
            r = self.start(scene_profile=p)
            sess = self.state.sessions[r["session_id"]]
            self.assertEqual(sess.sfx_catalog.scene_profile, p)
            self.assertEqual(r["settings"]["scene_profile"], p)

    def test_invalid_values_are_rejected(self):
        for kw in ({"scene_profile": "rock"}, {"opening_style": "Z"}, {"reply_style": "free"}):
            with self.assertRaises(ValueError):
                self.start(**kw)

    def test_say_name_off_and_opening_b(self):
        r = self.start(say_name=False, opening_style="B")
        sess = self.state.sessions[r["session_id"]]
        first = self.state.next({"session_id": r["session_id"]})
        sp = speech(first)
        self.assertEqual(sp[0], "おはようございます。")
        self.assertFalse(any("teatender" in t for t in sp))
        self.assertIn("prefetch", first)
        self.assertEqual(sess.reactor.style, "conversation")

    def test_unapproved_script_switch(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "x-01.json").write_text(json.dumps(SCRIPT, ensure_ascii=False), encoding="utf-8")
        (d / "manifest.json").write_text(json.dumps({"scripts": [{"file": "x-01.json", "id": "x-01", "title": "t", "status": "確認待ち"}]}), encoding="utf-8")
        old = app.JSON_SCRIPTS_DIR
        app.JSON_SCRIPTS_DIR = d
        try:
            with self.assertRaises(ValueError):
                self.start(script="x-01.json", show_unapproved=False)
            r = self.start(script="x-01.json", show_unapproved=True)
            self.assertTrue(r["settings"]["show_unapproved"])
        finally:
            app.JSON_SCRIPTS_DIR = old

    def test_interrupt_and_resume_endpoints(self):
        r = self.start()
        sid = r["session_id"]
        n = self.state.next({"session_id": sid})
        n = self.state.next({"session_id": sid})
        i = self.state.interrupt({"session_id": sid, "text": "いいね", "hold": True, "cut_line": n["line"]})
        self.assertTrue(i["interrupt"]["held"])
        rs = self.state.resume({"session_id": sid})
        self.assertTrue(rs["resumed"])
        self.assertEqual(self.state.next({"session_id": sid})["line"], n["line"])
        self.assertIn("voices", self.state.status())


class Voice(unittest.TestCase):
    def test_algieba_never_calls_the_network(self):
        orig = voice._post
        voice._post = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
        try:
            with self.assertRaises(voice.VoiceUnavailable) as c:
                voice.synth("algieba", "まだ作っていない文です。")
            self.assertEqual(c.exception.reason, "not_cached")
        finally:
            voice._post = orig

    def test_invalid_input(self):
        for v, t in (("browser", "あ"), ("xai", "あ"), ("aivis_fumifumi", ""), ("aivis_fumifumi", "あ" * 600)):
            with self.assertRaises(ValueError):
                voice.synth(v, t)

    def test_cache_hit_does_not_synthesize(self):
        import tempfile
        old = voice.CACHE_DIR
        voice.CACHE_DIR = Path(tempfile.mkdtemp())
        try:
            # cache key includes speaking rate suffix (see voice.synth)
            rate = voice.clamp_speaking_rate(voice.DEFAULT_SPEAKING_RATE)
            f = voice.CACHE_DIR / "aivis_fumifumi" / (voice.key(f"こんにちは。|r{rate}") + ".wav")
            f.parent.mkdir(parents=True)
            f.write_bytes(b"RIFFxxxx")
            orig = voice._post
            voice._post = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
            try:
                self.assertEqual(voice.synth("aivis_fumifumi", "こんにちは。")[0], b"RIFFxxxx")
            finally:
                voice._post = orig
        finally:
            voice.CACHE_DIR = old


class Passcode(unittest.TestCase):
    def test_passcode_gate(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(app.AppState(llm="mock"), passcode="abc123"))
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        op = urllib.request.build_opener(NoRedirect)
        try:
            with self.assertRaises(urllib.error.HTTPError) as c:
                op.open(base + "/api/status")
            self.assertEqual(c.exception.code, 401)
            with self.assertRaises(urllib.error.HTTPError) as c:
                op.open(base + "/play?pass=wrong")
            self.assertEqual(c.exception.code, 401)
            with self.assertRaises(urllib.error.HTTPError) as c:
                op.open(base + "/play?pass=abc123")
            self.assertEqual(c.exception.code, 302)
            cookie = c.exception.headers["Set-Cookie"].split(";")[0]
            req = urllib.request.Request(base + "/api/status", headers={"Cookie": cookie})
            self.assertEqual(op.open(req).status, 200)
            req = urllib.request.Request(base + "/play", headers={"Cookie": cookie})
            self.assertIn("フリートーク", op.open(req).read().decode("utf-8"))
        finally:
            srv.shutdown()
            srv.server_close()


class BindHostAndPort(unittest.TestCase):
    """Render 向け HOST/PORT と、非ループバック時の合言葉必須。"""

    def test_host_and_port_env_defaults(self):
        self.assertEqual(app.resolve_bind_host({}), "127.0.0.1")
        self.assertEqual(app.resolve_bind_host({"HOST": ""}), "127.0.0.1")
        self.assertEqual(app.resolve_bind_host({"HOST": " 0.0.0.0 "}), "0.0.0.0")
        self.assertEqual(app.resolve_port({}), 8765)
        self.assertEqual(app.resolve_port({"PORT": "10000"}), 10000)
        with mock.patch.dict(os.environ, {"HOST": "0.0.0.0", "PORT": "9999"}, clear=False):
            self.assertEqual(app.resolve_bind_host(), "0.0.0.0")
            self.assertEqual(app.resolve_port(), 9999)

    def test_port_argparse_default_reads_env(self):
        with mock.patch.dict(os.environ, {"PORT": "7777"}, clear=False):
            ap = __import__("argparse").ArgumentParser()
            ap.add_argument("--port", type=int, default=app.resolve_port())
            self.assertEqual(ap.parse_args([]).port, 7777)
            self.assertEqual(ap.parse_args(["--port", "8768"]).port, 8768)

    def test_refuse_non_loopback_without_passcode(self):
        with self.assertRaises(SystemExit) as cm:
            app.ensure_passcode_for_bind("0.0.0.0", passcode="")
        self.assertIn("TEATENDER_PASSCODE", str(cm.exception))
        with self.assertRaises(SystemExit):
            app.ensure_passcode_for_bind("example.com", passcode=None)
        # ループバックは合言葉なしで可
        app.ensure_passcode_for_bind("127.0.0.1", passcode="")
        app.ensure_passcode_for_bind("localhost", passcode="")
        app.ensure_passcode_for_bind("::1", passcode="")
        # 非ループバックでも合言葉があれば可
        app.ensure_passcode_for_bind("0.0.0.0", passcode="secret")

    def test_main_exits_before_listen_without_passcode_on_open_host(self):
        env = {k: v for k, v in os.environ.items() if k != "TEATENDER_PASSCODE"}
        env["HOST"] = "0.0.0.0"
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(app.ThreadingHTTPServer, "__init__", side_effect=AssertionError("must not bind")), \
             self.assertRaises(SystemExit) as cm:
            app.main(["--llm", "mock"])
        self.assertIn("TEATENDER_PASSCODE", str(cm.exception))


class Frontend(unittest.TestCase):
    def test_play_page_has_the_switches_and_barge_in(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        for k in ('id="setProfile"', 'id="setVoice"', 'id="setupLang"', 'id="setupTopic"',
                  'id="talkBtn"', 'id="text"', 'id="notionSync"', 'id="setAutoMic"',
                  'id="setPushToTalk"', 'id="setVoiceBarge"', 'id="setSens"', 'id="setWindow"', 'id="setDuration"', 'id="llmFree"',
                  'id="llmPaid"', 'id="ttsFree"', 'id="ttsPaid"', 'id="setupCostMode"', 'id="sessionPaid"',
                  'id="tryLab"', 'id="tryStopAll"', 'id="llmTryCards"', 'id="voiceTryCards"',
                  'id="measureDownload"', 'id="latencyBadge"',
                  'id="paidBadge"', 'id="quotaStage"',
                  'id="vol"', 'id="setTtsVoice"', 'id="ttsTry"', 'id="wrapBtn"', 'id="showClock"',
                  'id="setRate"', 'id="setPitch"', 'id="setTalkBgm"', "ヘッドホン", "声で割り込み",
                  "話しかけ中の音楽", "小さく流す", "止める", "フリートーク", "締める", "全部止める",
                  'id="geminiVoiceList"', 'id="chirpVoiceList"', 'id="setCostMode"',
                  'id="setHum"', 'id="setHumPick"', 'id="humBtn"', 'id="humPlayAllBtn"',
                  "基本", "使い方を選ぶ", "細かく設定する", "演出", "試す", "鼻歌"):
            self.assertIn(k, html)
        self.assertEqual(html.count('id="setVoice"'), 1)
        self.assertIn('id="scenePresets"', html)
        self.assertIn("詳細", html)
        self.assertIn("読み上げコンテンツ", html)
        self.assertNotIn('id="script"', html)  # /play はフリートークのみ
        # 音量はフッターではなく設定内
        self.assertNotIn('class="vol"', html)
        self.assertNotIn("<\\/script>", html)
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        for k in ("echoCancellation: true", "/api/freetalk/chunk",
                  "webkitSpeechRecognition", "Voice.stop()", "Voice.unlock", "onstart",
                  "aiSpeakingGate", "voicebarge", "isEcho", "ignored_during_ai", "ignored_echo",
                  "rebuildRecAfterGate", "awaitingGuest",
                  "cut_timeout_resume", "lang_sync", "userTurnBgm", "beginUserTurn", "talkbgm",
                  "speakAida", "voice_src", "chunk_index", "setupTopic"):
            self.assertIn(k, js)
        # C2: クライアントは同期プリフェッチを呼ばない（サーバ互換エンドポイントは残る）
        self.assertNotIn("/api/freetalk/prefetch", js)
        mx = (ROOT / "static" / "mixer.js").read_text(encoding="utf-8")
        for k in ("LISTEN_DUCK_BGM", "beginUserTurn", "endUserTurn", "userTurnMode", 'key === "voice"'):
            self.assertIn(k, mx)
        self.assertIn('profile: "dandy"', js)
        self.assertIn('voicebarge: "0"', js)          # C3: スピーカー既定は割り込みオフ（イヤホンONで許可）
        self.assertIn("BARGE_VAD_MS", js)
        self.assertIn("BARGE_FADE_MS", js)
        self.assertIn("うん、聞いてます", js)
        self.assertIn("fadeMs", js)
        self.assertIn('talkbgm: "duck"', js)          # 話しかけ中は既定で小さく流す
        self.assertNotIn("spotify", js.lower().replace("// 商用曲は絶対に流さない", ""))

    def test_no_paid_api_in_play_path(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8").lower()
        # クライアントは /api/tts 経由のみ（有料ホストへ直接飛ばない）
        self.assertNotIn("api.x.ai", js)
        self.assertNotIn("generativelanguage", js)
        self.assertNotIn("api.openai.com", js)
        self.assertNotIn("grok_tts", js)
        # Gemini TTS は voice.py にゲート付き。既定では無効。Grok TTS は入れない
        import voice as voice_mod
        self.assertFalse(voice_mod.gemini_tts_enabled())
        vp = (ROOT / "voice.py").read_text(encoding="utf-8")
        self.assertIn("TEATENDER_GEMINI_TTS", vp)
        self.assertNotIn("api.x.ai", vp.lower())
        self.assertNotIn("grok_tts", vp.lower())


if __name__ == "__main__":
    unittest.main()
