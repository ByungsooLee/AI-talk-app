"""フリートーク・話題ローダのテスト（モックLLM・ネットなし）。"""
import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import topics  # noqa: E402
from freetalk import FreeTalkSession, SYSTEM_PROMPT  # noqa: E402
from freetalk.session import detect_lang  # noqa: E402
import voice  # noqa: E402
import llm_provider  # noqa: E402


class DefaultLlmTests(unittest.TestCase):
    def test_resolve_default_llm_prefers_gemini_when_key(self):
        self.assertEqual(llm_provider.resolve_default_llm({"GEMINI_API_KEY": "k"}), "gemini")
        self.assertEqual(llm_provider.resolve_default_llm({"GEMINI_API_KEY": "", "TEATENDER_LLM": ""}), "mock")
        self.assertEqual(llm_provider.resolve_default_llm({"GEMINI_API_KEY": "k", "TEATENDER_LLM": "mock"}), "mock")


class TopicsLoaderTests(unittest.TestCase):
    def test_snapshot_loads_three_approved(self):
        snap = topics.load_snapshot()
        self.assertGreaterEqual(len(snap["topics"]), 3)
        t = snap["topics"][0]
        self.assertTrue(t["id"])
        self.assertTrue(t["title"])
        self.assertIn("viewpoints", t)
        # neta_candidates_text_only を許容
        self.assertIn("neta_candidates_text_only", t)

    def test_llm_reference_merges_neta_candidates(self):
        raw = {
            "id": "x", "title": "T", "summary": "S", "viewpoints": ["a"],
            "questions": [], "tags": [], "source_urls": [], "neta": [],
            "neta_candidates_text_only": [{"title": "c1", "summary": "sum"}],
            "extra_unknown": 123,
        }
        t = topics.normalize_topic(raw)
        ref = topics.llm_reference(t)
        self.assertEqual(ref["neta"][0]["title"], "c1")
        self.assertEqual(ref["neta_candidates_text_only"][0]["title"], "c1")
        self.assertEqual(t.get("extra_unknown"), 123)

    def test_real_snapshot_has_text_only_neta_on_one_topic(self):
        snap = topics.load_snapshot()
        with_cand = [t for t in snap["topics"] if t.get("neta_candidates_text_only")]
        self.assertTrue(with_cand, "uploaded snapshot should include neta_candidates_text_only on ≥1 topic")
        ref = topics.llm_reference(with_cand[0])
        self.assertTrue(ref["neta"])
        self.assertTrue(ref["neta_candidates_text_only"])

    def test_list_topics_falls_back_without_token(self):
        with mock.patch.dict("os.environ", {"NOTION_TEATENDER_TOKEN": ""}, clear=False):
            topics._cache.update(t=0, topics=None, source=None, error=None)
            info = topics.list_topics(force_refresh=True)
        self.assertTrue(info["topics"])
        self.assertIn("snapshot", info["source"])

    def test_notion_error_falls_back(self):
        with mock.patch.dict("os.environ", {"NOTION_TEATENDER_TOKEN": "secret"}, clear=False):
            with mock.patch.object(topics, "fetch_notion_topics", side_effect=RuntimeError("boom")):
                topics._cache.update(t=0, topics=None, source=None, error=None)
                info = topics.list_topics(force_refresh=True)
        self.assertTrue(info["topics"])
        self.assertTrue(info["error"])


class FreeTalkSessionTests(unittest.TestCase):
    def setUp(self):
        self.topic = topics.load_snapshot()["topics"][0]

    def _sess(self, **kw):
        # 既存テストは通常オープニング想定。冒頭くじは別スイートで検証。
        kw.setdefault("lottery", False)
        return FreeTalkSession(self.topic, **kw)

    def test_mock_show_progresses_and_closes(self):
        s = self._sess(lang="ja", llm="mock", max_calls=6)
        r = s.start()
        self.assertEqual(r["mode"], "freetalk")
        self.assertTrue(r["events"])
        self.assertTrue(any(e["kind"] == "speech" for e in r["events"]))
        # 沈黙だけでは番組を進めない（ゲストの代わりに答えない）。実ゲスト発話で進行。
        from tests.freetalk_helpers import give_name
        r = give_name(s, "ゆき")
        n = 0
        replies = [
            "朝の通勤でスピッツをよく聴いてました",
            "高校のころの友達を思い出すんです",
            "今は夜にゆっくり聴くことが多いです",
            "歌詞よりメロディが残ってますね",
            "また今度詳しく話せたらいいな",
        ]
        while not r.get("done") and n < 20:
            r = s.next_chunk(listener=replies[n % len(replies)])
            n += 1
        self.assertTrue(r.get("done") or s.calls >= s.max_calls)

    def test_listener_feeds_react(self):
        s = self._sess(lang="en", llm="mock", max_calls=10)
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "Alex", ack="yes")  # 名乗りを終えてから本編
        r = s.next_chunk("I think about the future a lot")
        self.assertIn(r["phase"], ("react", "develop", "invite", "drift", "closing"))
        self.assertEqual(r["lang"], "en")

    def test_cap_uses_safety_closing(self):
        s = self._sess(lang="ja", llm="mock", max_calls=1, target_min=0)
        s.start()  # ラジオ開口（calls はまだ 0・LLMなし）
        s.next_chunk(listener="好きです")  # 1 回目の LLM（枠消化）
        r = s.next_chunk(listener="また話したい")  # 上限で安全締め
        self.assertTrue(r.get("done"))
        self.assertIn("ありがとう", r["text"])

    def test_soft_wrap_after_target_and_firm_after_grace(self):
        class Clock:
            def __init__(self): self.t = 100.0
            def __call__(self): return self.t
        clock = Clock()
        s = self._sess(lang="ja", llm="mock", max_calls=48, target_min=10, clock=clock)
        r = s.start()
        self.assertEqual(r["wrap_mode"], "none")
        self.assertEqual(r["target_sec"], 600)
        from tests.freetalk_helpers import give_name
        give_name(s, "ゆき")
        clock.t = 100 + 601
        r = s.next_chunk(silence=True)
        self.assertEqual(r["wrap_mode"], "soft")
        self.assertEqual(r["phase"], "closing")
        self.assertTrue(r.get("done"))
        # new session for firm path after react
        clock.t = 0
        s2 = self._sess(lang="ja", llm="mock", max_calls=48, target_min=10, clock=clock)
        s2.start()
        from tests.freetalk_helpers import give_name
        give_name(s2, "ゆき")
        clock.t = 601
        r = s2.next_chunk("電車の話が好きです")
        self.assertEqual(r["phase"], "react")
        self.assertEqual(r["wrap_mode"], "soft")
        clock.t = 601 + 180
        r = s2.next_chunk(silence=True)
        self.assertEqual(r["wrap_mode"], "firm")
        self.assertEqual(r["phase"], "closing")
        self.assertIn("電車", r["text"])

    def test_request_wrap_button(self):
        s = self._sess(lang="en", llm="mock", max_calls=48, target_min=0)
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "Alex", ack="yes")
        info = s.request_wrap()
        self.assertTrue(info["ok"])
        r = s.next_chunk(silence=True)
        self.assertEqual(r["wrap_mode"], "soft")
        self.assertEqual(r["phase"], "closing")
        self.assertRegex(r["text"], r"(?i)thanks")

    def test_prefetch_disabled(self):
        # C2: 同期プリフェッチは廃止（互換 no-op）
        s = self._sess(lang="ja", llm="mock", max_calls=20)
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "ゆき")
        s.next_chunk(listener="朝の通勤でよく聴いてた曲があるんです")
        info = s.prepare_prefetch()
        self.assertTrue(info and info.get("disabled"))
        self.assertFalse(info.get("ok"))
        self.assertIsNone(s.take_prefetch())

    def test_listener_with_disabled_prefetch(self):
        s = self._sess(lang="ja", llm="mock", max_calls=20)
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "ゆき")
        s.next_chunk(listener="朝の通勤でよく聴いてた曲があるんです")
        self.assertTrue(s.prepare_prefetch())
        self.assertIsNone(s.prefetched)
        r = s.next_chunk("大人になってからの方が染みます")
        self.assertIsNone(s.prefetched)
        self.assertIn(r["phase"], ("react", "develop", "invite", "drift", "closing"))

    def test_detect_lang(self):
        self.assertEqual(detect_lang("こんにちは"), "ja")
        self.assertEqual(detect_lang("hello there"), "en")
        self.assertEqual(detect_lang("안녕하세요"), "ko")

    def test_system_prompt_mentions_rules(self):
        self.assertNotIn("No real people, songs, artists, brands, or works named", SYSTEM_PROMPT)
        self.assertIn("REAL NAMES / SONGS / WORKS (guest-led)", SYSTEM_PROMPT)
        self.assertIn("The guest leads", SYSTEM_PROMPT)
        self.assertIn("Never invent quotes", SYSTEM_PROMPT)
        self.assertIn("NEVER META-NARRATE", SYSTEM_PROMPT)
        self.assertIn("AFTER YOU ASK — STOP", SYSTEM_PROMPT)
        self.assertIn("SHORT GUEST REPLIES", SYSTEM_PROMPT)
        self.assertIn("REPLY PATTERN", SYSTEM_PROMPT)
        self.assertIn("neta", SYSTEM_PROMPT)
        self.assertIn("invite", SYSTEM_PROMPT)
        self.assertIn("PLAIN WORDS", SYSTEM_PROMPT)
        self.assertIn("Never read the topic title verbatim", SYSTEM_PROMPT)
        self.assertIn("ティーテンダー", SYSTEM_PROMPT)
        self.assertIn("[ja after-name GOOD]", SYSTEM_PROMPT)
        self.assertIn('Do NOT write "teatender の時間です"', SYSTEM_PROMPT)
        self.assertIn("SPEECH RECOGNITION", SYSTEM_PROMPT)
        self.assertIn("[ja insight GOOD", SYSTEM_PROMPT)
        self.assertIn("[ja guest-named place GOOD]", SYSTEM_PROMPT)
        self.assertIn("wrap_hint", SYSTEM_PROMPT)
        self.assertIn("Call back ONE word", SYSTEM_PROMPT)
        self.assertIn("X、ですね", SYSTEM_PROMPT)  # C4: parrot opener banned in prompt
        self.assertIn("すごく分かります", SYSTEM_PROMPT)  # banned filler named in prompt
        self.assertIn("[ja guest-asked GOOD]", SYSTEM_PROMPT)
        self.assertIn("TONE (hard — friend, not interviewer)", SYSTEM_PROMPT)
        self.assertIn("くだけた話し言葉", SYSTEM_PROMPT)
        self.assertIn("えー、それは焦るね。で、間に合ったの？", SYSTEM_PROMPT)
        self.assertIn("それは焦りますね。そのあと、どうなりました？", SYSTEM_PROMPT)
        self.assertNotIn("start in polite desu/masu", SYSTEM_PROMPT)
        self.assertNotIn("それで、何を話すの？", SYSTEM_PROMPT)  # E2E ja_04 と同じ見本を置かない
        self.assertNotIn("思春期の歌の話です", SYSTEM_PROMPT)

    def test_default_max_calls_allows_ten_minute_show(self):
        from freetalk import DEFAULT_MAX_CALLS
        self.assertGreaterEqual(DEFAULT_MAX_CALLS, 40)

    def test_mock_opening_is_two_beats_and_plain(self):
        topic = topics.load_snapshot()["topics"][0]
        s = FreeTalkSession(topic, lang="ja", llm="mock", max_calls=10, lottery=False)
        r = s.start()
        self.assertEqual(r["phase"], "opening")
        self.assertTrue(r["invite"])
        text = r["text"]
        title = topic["title"]
        self.assertNotIn(f"「「{title}」", text)
        self.assertNotIn(f"「{title}」", text)
        self.assertNotIn("思い浮かべてみてください", text)
        self.assertNotIn("一緒に置いてみたい", text)
        self.assertNotIn("学生のころに毎日聴いていたアルバム", text)
        self.assertNotRegex(text, r"(?i)tea\s*tender")
        self.assertNotIn("ティーテンダー。", text)
        self.assertIn("AIが司会", text)
        self.assertNotIn("名乗ってください", text)
        self.assertIn("十分", text)
        self.assertIn(title, text)  # 第一質問に話題
        kinds = [e["kind"] for e in r["events"]]
        self.assertIn("jingle", kinds)
        speeches = [e["text"] for e in r["events"] if e.get("kind") == "speech"]
        self.assertGreaterEqual(len(speeches), 2)  # greeting + topic Q
        self.assertFalse(any((t or "").strip() == "ティーテンダー。" for t in speeches))
        self.assertEqual(r.get("opening_stage"), "done")
        self.assertEqual(r["ai"]["provider"], "mock")

    def test_mock_react_short_reply_and_named_song(self):
        topic = topics.load_snapshot()["topics"][0]
        s = FreeTalkSession(topic, lang="ja", llm="mock", max_calls=20, lottery=False)
        s.start()
        from tests.freetalk_helpers import give_name
        give_name(s, "みどり")  # 名乗り
        r = s.next_chunk("ある")
        self.assertEqual(r["phase"], "react")
        self.assertTrue(r["invite"])
        # C4: 短い答えを「ある、ですか」と繰り返さない
        self.assertNotRegex(r["text"], r"^ある[、,](です|ですか|ですね)")
        self.assertNotIn("答えてもらいました", r["text"])
        self.assertNotIn("すごく分かります", r["text"])
        self.assertRegex(r["text"], r"[？?]")
        s2 = FreeTalkSession(topic, lang="ja", llm="mock", max_calls=20, lottery=False)
        s2.start()
        give_name(s2, "たろう")
        r2 = s2.next_chunk("『帰り道』って曲、受験のころよく聴いてた")
        self.assertIn("帰り道", r2["text"])
        self.assertNotIn("発売", r2["text"])

    def test_speaker_labels_exported(self):
        from freetalk import SPEAKER_LABELS
        self.assertEqual(SPEAKER_LABELS["ja"]["host"], "ティーテンダー")
        self.assertEqual(SPEAKER_LABELS["en"]["guest"], "You")
        self.assertEqual(SPEAKER_LABELS["ko"]["host"], "진행자")


class FreeTalkApiTests(unittest.TestCase):
    def setUp(self):
        self.state = app.AppState(llm="mock")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.state, passcode=""))
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()

    def _post(self, path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req) as res:
            return json.loads(res.read().decode())

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as res:
            return json.loads(res.read().decode())

    def test_status_exposes_freetalk_and_topics(self):
        st = self._get("/api/status")
        self.assertEqual(st["play_mode"], "freetalk")
        self.assertGreaterEqual(st["topics"]["count"], 2)
        self.assertEqual(st["voices"]["default"], "browser")
        self.assertFalse(st["voices"]["gemini_tts"])
        self.assertEqual(st["freetalk"]["default_target_min"], 10)
        self.assertGreaterEqual(st["freetalk"]["max_calls_default"], 40)
        self.assertEqual(st["freetalk"]["speaker_labels"]["ja"]["host"], "ティーテンダー")
        self.assertEqual(st["freetalk"]["speaker_labels"]["en"]["guest"], "You")

    def test_wrap_endpoint(self):
        r = self._post("/api/start", {"engine": "freetalk", "lang": "ja", "topic_id": "random", "llm": "mock", "target_min": 10})
        sid = r["session_id"]
        w = self._post("/api/freetalk/wrap", {"session_id": sid})
        self.assertTrue(w.get("ok"))
        c = self._post("/api/freetalk/chunk", {"session_id": sid, "silence": True})
        self.assertEqual(c["phase"], "closing")

    def test_start_and_chunk_ja(self):
        r = self._post("/api/start", {"engine": "freetalk", "lang": "ja", "topic_id": "random", "llm": "mock"})
        self.assertEqual(r["engine"], "freetalk")
        self.assertTrue(r["events"])
        sid = r["session_id"]
        c = self._post("/api/freetalk/chunk", {"session_id": sid, "text": "そう思います"})
        self.assertEqual(c["mode"], "freetalk")
        self.assertTrue(c["text"])

    def test_start_en(self):
        r = self._post("/api/start", {"engine": "freetalk", "lang": "en", "topic_id": "random", "llm": "mock"})
        self.assertEqual(r["lang"], "en")
        self.assertEqual(r["stt_lang"], "en-US")

    def test_gemini_tts_disabled_by_default(self):
        st = voice.status()
        gem = next(o for o in st["options"] if o["value"] == "gemini_tts")
        self.assertFalse(gem["available"])
        with self.assertRaises(voice.VoiceUnavailable) as cm:
            voice.synth("gemini_tts", "hello")
        self.assertEqual(cm.exception.reason, "tts_disabled")

    def test_play_html_is_freetalk(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn("フリートーク", html)
        self.assertIn('id="setupTopic"', html)
        self.assertIn('id="setupLang"', html)
        self.assertIn("冒頭くじ", html)
        self.assertIn("AI効果音", html)
        self.assertIn("もう一回引く", html)
        self.assertNotIn('id="script"', html)
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("/api/freetalk/chunk", js)
        self.assertIn("/api/freetalk/lottery_redraw", js)
        self.assertIn("voice_src", js)
        self.assertIn("chunk_index", js)
        self.assertIn("ai_sfx", js)


if __name__ == "__main__":
    unittest.main()
