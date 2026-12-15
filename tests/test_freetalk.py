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
from freetalk.session import detect_lang, FIXED_CLOSING  # noqa: E402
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

    def test_mock_show_progresses_and_closes(self):
        s = FreeTalkSession(self.topic, lang="ja", llm="mock", max_calls=6)
        r = s.start()
        self.assertEqual(r["mode"], "freetalk")
        self.assertTrue(r["events"])
        self.assertTrue(any(e["kind"] == "speech" for e in r["events"]))
        n = 0
        while not r.get("done") and n < 20:
            r = s.next_chunk(silence=True)
            n += 1
        self.assertTrue(r.get("done") or s.calls >= s.max_calls)

    def test_listener_feeds_react(self):
        s = FreeTalkSession(self.topic, lang="en", llm="mock", max_calls=10)
        s.start()
        r = s.next_chunk("I think about the future a lot")
        self.assertIn(r["phase"], ("react", "develop", "invite", "drift", "closing"))
        self.assertEqual(r["lang"], "en")

    def test_cap_uses_fixed_closing(self):
        s = FreeTalkSession(self.topic, lang="ja", llm="mock", max_calls=1)
        s.start()  # uses 1 call
        r = s.next_chunk()
        self.assertTrue(r.get("done"))
        self.assertEqual(r["text"], FIXED_CLOSING["ja"])

    def test_prefetch_then_take(self):
        s = FreeTalkSession(self.topic, lang="ja", llm="mock", max_calls=20)
        s.start()
        info = s.prepare_prefetch()
        self.assertTrue(info and info.get("ok"))
        pack = s.take_prefetch()
        self.assertEqual(pack["kind"], "chunk")
        self.assertTrue(pack["text"])

    def test_listener_invalidates_prefetch(self):
        s = FreeTalkSession(self.topic, lang="ja", llm="mock", max_calls=20)
        s.start()
        self.assertTrue(s.prepare_prefetch())
        stale = s.prefetched
        self.assertTrue(stale)
        r = s.next_chunk("大人になってからの方が染みます")
        self.assertIsNone(s.prefetched)
        self.assertNotEqual(r.get("text"), stale.get("text"))
        self.assertIn(r["phase"], ("react", "develop", "invite", "drift", "closing"))

    def test_detect_lang(self):
        self.assertEqual(detect_lang("こんにちは"), "ja")
        self.assertEqual(detect_lang("hello there"), "en")
        self.assertEqual(detect_lang("안녕하세요"), "ko")

    def test_system_prompt_mentions_rules(self):
        self.assertIn("No real people", SYSTEM_PROMPT)
        self.assertIn("neta", SYSTEM_PROMPT)
        self.assertIn("invite", SYSTEM_PROMPT)
        self.assertIn("PLAIN WORDS", SYSTEM_PROMPT)
        self.assertIn("Never read the topic title verbatim", SYSTEM_PROMPT)
        self.assertIn("ティーテンダー", SYSTEM_PROMPT)
        self.assertIn("[ja opening]", SYSTEM_PROMPT)

    def test_mock_opening_is_structured_and_plain(self):
        topic = topics.load_snapshot()["topics"][0]
        s = FreeTalkSession(topic, lang="ja", llm="mock", max_calls=10)
        r = s.start()
        self.assertEqual(r["phase"], "opening")
        self.assertTrue(r["invite"])
        text = r["text"]
        title = topic["title"]
        self.assertNotIn(f"「「{title}」", text)
        self.assertNotIn(f"「{title}」", text)
        self.assertNotIn("思い浮かべてみてください", text)
        self.assertNotIn("一緒に置いてみたい", text)
        self.assertIn("ティーテンダー", text)
        self.assertIn("意見を交換", text)
        self.assertIn("話したいときはいつでもどうぞ", text)
        kinds = [e["kind"] for e in r["events"]]
        self.assertIn("jingle", kinds)
        self.assertGreaterEqual(kinds.count("speech"), 1)
        self.assertEqual(r["ai"]["provider"], "mock")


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
        self.assertNotIn('id="script"', html)
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("/api/freetalk/chunk", js)
        self.assertIn("voice_src", js)
        self.assertIn("chunk_index", js)


if __name__ == "__main__":
    unittest.main()
