"""語りモードのテスト（モックのみ・実ネットワークなし）。"""
import json
import socket
import sys
import tempfile
import threading
import unittest
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402
import radio  # noqa: E402
from narrator import (CueEngine, LocalFileBackend, MockBackend, MockMusicProvider, NarratorSession,  # noqa: E402
                      SpotifyLinkProvider, parse, load_script)
from narrator import make_placeholders  # noqa: E402
from narrator.music import MusicProvider, SPOTIFY_SEARCH  # noqa: E402
from pipeline import banned  # noqa: E402
from pipeline.agents.judge import Judge  # noqa: E402
from pipeline.llm import MockLLM  # noqa: E402

SAMPLE = ROOT / "scripts" / "sample_narrator.md"
SAMPLE_MUSIC = ROOT / "scripts" / "sample_narrator_music.md"


def nonet():
    def boom(*a, **k):
        raise AssertionError("network access attempted")
    return mock.patch.object(socket.socket, "connect", boom)


def session(path=SAMPLE, **kw):
    # 割り込み・戻り構造の既存テストは LLM/モック返事前提（用意した返事は test_aida_voice）
    kw.setdefault("reply_mode", "llm")
    return NarratorSession(load_script(path), **kw)


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.sc = load_script(SAMPLE)

    def test_fixture_is_verbatim_sample(self):
        raw = SAMPLE.read_text(encoding="utf-8")
        self.assertTrue(raw.startswith("**teatender サンプル台本：語りモード「きょう考えてたこと」**"))
        for frag in ["スヌーズという、いちばん優しい嘘", "階段を一段踏み外した、あの0.5秒", "冷蔵庫の奥にいる、賞味期限の先輩",
                     "[効果音: スヌーズの「ピピピッ」×3]", "[BGM: チープな「ゲームオーバー」のファンファーレ「テレレレ〜ン…」]",
                     "teatender、また次の休憩時間に。"]:
            self.assertIn(frag, raw)

    def test_segments(self):
        self.assertEqual([s.kind for s in self.sc.segments], ["opening", "riff", "riff", "riff", "closing"])
        self.assertEqual([s.topic for s in self.sc.segments], [
            "オープニング",
            "スヌーズという、いちばん優しい嘘",
            "階段を一段踏み外した、あの0.5秒",
            "冷蔵庫の奥にいる、賞味期限の先輩",
            "締め",
        ])
        self.assertEqual(self.sc.title, "teatender サンプル台本：語りモード「きょう考えてたこと」")
        self.assertEqual(len(self.sc.meta_notes), 1)       # 「本番の仕組みでの担当」は再生しない
        self.assertEqual([l.idx for l in self.sc.lines], list(range(len(self.sc.lines))))
        self.assertEqual(self.sc.lines[0].seg, 0)          # 見出しより前のBGMはオープニングに入る

    def test_cues(self):
        items = [i for l in self.sc.lines for i in l.items]
        sfx = [i.label for i in items if i.type == "sfx"]
        self.assertEqual(len(sfx), 6)
        self.assertIn("階段を踏み外す「ドスッ」", sfx)
        bgm = [(i.action, i.label) for i in items if i.type == "bgm"]
        self.assertEqual([a for a, _ in bgm], ["start", "start", "stop", "start", "start", "start", "start", "fade_out"])
        self.assertIn("stop", [a for a, _ in bgm])
        self.assertIn("fade_out", [a for a, _ in bgm])
        quiet = [i for i in items if i.type == "bgm" and "小さめに" in i.label]
        self.assertEqual(quiet[0].volume, 0.4)
        self.assertGreaterEqual(sum(1 for i in items if i.type == "pause"), 5)

    def test_cue_only_lines_have_no_speech(self):
        self.assertFalse(self.sc.lines[0].is_speech)
        self.assertTrue(self.sc.lines[1].is_speech)

    def test_music_cue(self):
        sc = load_script(SAMPLE_MUSIC)
        m = [i for l in sc.lines for i in l.items if i.type == "music"]
        self.assertEqual(len(m), 1)
        self.assertEqual(m[0].action, "pick")
        sc2 = parse("**A**\n[おすすめ曲: night]\n")
        self.assertEqual([i.action for i in sc2.lines[0].items], ["hint"])


class CueTimelineTests(unittest.TestCase):
    def test_timing_and_log(self):
        s = session()
        s.play_all()
        log = s.engine.timeline()
        self.assertTrue(log[0].startswith("[00:00.0] BGM"))
        ts = [e["t"] for e in s.engine.events]
        self.assertEqual(ts, sorted(ts))
        speech = [e for e in s.engine.events if e["kind"] == "speech"]
        chars = sum(len(e["text"].replace(" ", "")) for e in speech)
        self.assertAlmostEqual(sum(e["dur"] for e in speech), chars / 325 * 60, delta=1.0 + len(speech) * 0.01)
        self.assertTrue(150 < s.engine.total_seconds < 400)
        self.assertTrue(any("効果音" in l and "ドスッ" in l for l in log))

    def test_cpm_range(self):
        slow, fast = session(cpm=300), session(cpm=350)
        slow.play_all(), fast.play_all()
        self.assertGreater(slow.engine.total_seconds, fast.engine.total_seconds)

    def test_local_backend_placeholders_and_empty_mapping(self):
        with tempfile.TemporaryDirectory() as d:
            names = make_placeholders.build(d)
            self.assertIn("thud.wav", names)
            with wave.open(str(Path(d) / "sfx" / "thud.wav")) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth()), (1, 2))
            (Path(d) / "mapping.json").write_text(json.dumps(
                {"sfx": {"ドスッ": "thud.wav"}, "bgm": {"ゲームオーバー": "gameover.wav"}, "defaults": {}}), encoding="utf-8")
            s = session(backend=LocalFileBackend(d))
            s.play_all()
            sfx = [e for e in s.engine.events if e["kind"] == "sfx"]
            hit = [e for e in sfx if "ドスッ" in e["label"]][0]
            self.assertEqual((hit["file"], hit["url"]), ("sfx/thud.wav", "/assets/sfx/thud.wav"))
            self.assertIsNone([e for e in sfx if "ピピピ" in e["label"]][0]["file"])      # 対応表にないものは鳴らさない
            (Path(d) / "mapping.json").write_text("{}", encoding="utf-8")            # 空の対応表でも動く
            s2 = session(backend=LocalFileBackend(d))
            s2.play_all()
            self.assertTrue(all(e.get("file") is None for e in s2.engine.events if e["kind"] in ("sfx", "bgm")))

    def test_shipped_mapping_resolves_to_shipped_placeholders(self):
        s = session(backend=LocalFileBackend())
        s.play_all()
        cues = [e for e in s.engine.events if e["kind"] == "sfx" or (e["kind"] == "bgm" and e["action"] == "start")]
        self.assertTrue(cues and all(e["file"] for e in cues), [e["label"] for e in cues if not e["file"]])


class PickupTests(unittest.TestCase):
    def test_sample_has_one_pickup_per_segment_max(self):
        sc = load_script(SAMPLE)
        for seg in sc.segments:
            self.assertLessEqual(sum(1 for l in seg.lines if l.pickup), 1)
        self.assertEqual([l.idx for l in sc.lines if l.pickup], [12, 31])

    def test_second_pickup_in_a_segment_is_dropped(self):
        txt = ("**ネタ1：テスト**\nはじまりです。\n何か思い出すことあります？ なければ次いきますね。\n"
               "もう一度。これで何か思い出したら教えてください。なければ次へ。\n終わりです。\n")
        sc = parse(txt)
        self.assertEqual([(l.pickup, l.skipped) for l in sc.lines], [(False, False), (True, False), (False, True), (False, False)])
        s = NarratorSession(sc)
        out = [r["text"] for r in s.play_all() if r["kind"] == "line"]
        self.assertEqual(len(out), 3)
        self.assertFalse(any("もう一度" in t for t in out))
        self.assertEqual(s.pickups_used, {0: 1})

    def test_silence_moves_on(self):
        s = session()
        while True:
            r = s.step()
            if r.get("pickup"):
                break
        self.assertTrue(r["awaiting_listener"])
        nxt = s.step()
        self.assertEqual(nxt["pointer"]["pos"] if not nxt["done"] else None, 14)     # #13(BGM止まる) の次へ
        self.assertIn({"type": "silence", "pos": 13}, s.log)
        self.assertFalse(s.awaiting_pickup)


class InterruptTests(unittest.TestCase):
    def test_question_answers_and_resumes_same_line(self):
        s = session()
        while s.pos < 16:
            s.step()
        r = s.interrupt("賞味期限って、過ぎてもすぐ危なくないの？")
        i = r["interrupt"]
        self.assertEqual(i["class"], "question")
        self.assertIn("賞味期限は", i["reaction"])
        self.assertEqual((i["at"], i["resume_pos"], s.pos), (16, 16, 16))
        self.assertIn("階段", i["bridge"])
        nxt = s.step()
        self.assertEqual(nxt["line"], 16)
        self.assertEqual(nxt["text"], s.script.lines[16].display)

    def test_tangent_is_parked_and_returns(self):
        s = session()
        while s.pos < 26:
            s.step()
        r = s.interrupt("そういえば、昨日見た映画が最高でした")
        i = r["interrupt"]
        self.assertEqual((i["class"], i["parked"]), ("tangent", True))
        self.assertEqual([p["word"] for p in s.parked], ["昨日見た映画が最高でした"])
        self.assertIn("冷蔵庫", i["bridge"])
        self.assertEqual(s.pos, 26)
        self.assertEqual(s.step()["line"], 26)
        kinds = [e["kind"] for e in r["events"]]
        # sound_director が動的 SFX を先頭に付けることがある
        while kinds and kinds[0] == "sfx":
            kinds = kinds[1:]
        # 反応の「（間）」は文字で出さず pause イベントにする（Phase 1 で変更）
        self.assertEqual(kinds, ["speech", "pause", "speech", "pause", "return", "speech"])

    def test_interrupt_at_segment_boundary_goes_to_next_topic(self):
        s = session()
        while s.pos < 21:
            s.step()
        r = s.interrupt("ちょっと待って、猫が来た")
        self.assertIn("冷蔵庫", r["interrupt"]["bridge"])
        self.assertNotIn("さっきの", r["interrupt"]["bridge"].split("冷蔵庫")[0] if "さっき" in r["interrupt"]["bridge"] else "")
        self.assertEqual(s.step()["line"], 21)

    def test_reply_to_pickup_is_not_parked_when_on_topic(self):
        s = session()
        while not s.step().get("pickup"):
            pass
        r = s.interrupt("目覚ましを3個かけてます")
        i = r["interrupt"]
        self.assertTrue(i["at_pickup"])
        self.assertEqual((i["class"], i["parked"]), ("pickup_reply", False))
        self.assertFalse(s.awaiting_pickup)

    def test_bridges_vary_and_bgm_ducks(self):
        s = session()
        while s.pos < 6:
            s.step()
        seen = []
        for t in ["カフェの話なんだけど", "昨日の電車が遅れて", "ところで猫を飼いたい", "空が青かった"]:
            seen.append(s.interrupt(t)["interrupt"]["bridge"])
        self.assertGreaterEqual(len(set(seen)), 3)
        self.assertTrue(all(seen[i] != seen[i + 1] for i in range(len(seen) - 1)))
        acts = [e.get("action") for e in s.engine.events if e["kind"] == "bgm"]
        self.assertIn("duck", acts)
        self.assertIn("restore", acts)

    def test_end_jumps_to_closing(self):
        s = session()
        while s.pos < 8:
            s.step()
        r = s.interrupt("終わり")
        self.assertEqual(r["interrupt"]["class"], "end")
        self.assertEqual(s.pos, 32)
        self.assertEqual(s.step()["line"], 32)

    def test_empty_interrupt_is_silence_step(self):
        s = session()
        self.assertEqual(s.reply("")["kind"], "line")

    def test_sensitive_words_are_not_echoed_or_parked(self):
        s = session()
        while s.pos < 6:
            s.step()
        r = s.interrupt("あいつはバカだ")
        self.assertEqual(r["interrupt"]["class"], "declined")
        self.assertNotIn("バカ", r["text"])
        self.assertEqual(s.parked, [])


class CallbackTests(unittest.TestCase):
    def test_closer_calls_back_exactly_one_parked_tangent(self):
        s = session()
        while s.pos < 8:
            s.step()
        s.interrupt("そういえば、昨日見た映画が最高でした")
        s.interrupt("ところで、近所の猫が屋根にいた")
        self.assertEqual(len(s.parked), 2)
        out = s.play_all()
        cbs = [r for r in out if r["kind"] == "callback"]
        self.assertEqual(len(cbs), 1)
        self.assertIn("昨日見た映画が最高でした", cbs[0]["text"])
        self.assertNotIn("近所の猫が屋根にいた", cbs[0]["text"])
        last_speech = next(r for r in out if r["kind"] == "line" and r["line"] == 36)
        self.assertLess(out.index(cbs[0]), out.index(last_speech))      # 締めの最後の一言（#36）の直前
        self.assertEqual(out[-1]["parked_left"], ["近所の猫が屋根にいた"])

    def test_no_callback_without_parked(self):
        s = session()
        self.assertEqual([r for r in s.play_all() if r["kind"] == "callback"], [])


class BannedPatternTests(unittest.TestCase):
    TEXTS = ["賞味期限って、過ぎてもすぐ危なくないの？", "そういえば、昨日見た映画が最高でした", "目覚ましを3個かけてます",
             "ちょっと待って、猫が来た", "なぜ人は階段で転ぶんですか", "最近ジムに通い始めました", "雨の日のカフェが好き"]

    def test_all_generated_lines_are_clean(self):
        rejected = 0
        for at in range(0, 39, 3):
            for t in self.TEXTS:
                s = session()
                while s.pos < at:
                    s.step()
                i = s.interrupt(t)["interrupt"]
                for part in (i["reaction"], i["bridge"], i["reaction"] + "（間）" + i["bridge"]):
                    body = part.replace(i["word"], "") if i["word"] else part
                    self.assertEqual(banned.check(body), [], (at, t, part))
                self.assertLessEqual((i["reaction"] + i["bridge"]).count("？"), 1)
                rejected += len(i["rejected"])
        self.assertGreater(rejected, 10)       # わざと混ぜた悪い例（control_bad）を judge が却下している

    def test_callback_lines_clean(self):
        s = session()
        while s.pos < 6:
            s.step()
        s.interrupt("そういえば、昨日見た映画が最高でした")
        cb = [r for r in s.play_all() if r["kind"] == "callback"][0]
        self.assertEqual(banned.check(cb["text"].replace("昨日見た映画が最高でした", "")), [])

    def test_judge_vet_and_fallback(self):
        v = Judge.vet("いい質問ですね！承知しました。じゃあ階段はどうですか？")
        self.assertFalse(v["ok"])
        self.assertFalse(Judge.vet("どこですか？ いつですか？")["ok"])
        j = Judge(MockLLM())
        out = j.pick_reaction([{"plan": "x", "text": "承知しました。ご質問ありがとうございます。"}], [], None, "はい、聞こえてます。")
        self.assertEqual(out["pick"]["plan"], "fallback")
        self.assertTrue(Judge.vet("はい、聞こえてます。（間）その話は、あとで拾いますね。")["ok"])


class MusicTests(unittest.TestCase):
    def test_mock_catalog_spans_languages(self):
        p = MockMusicProvider(n=3)
        tr = p.recommend({"languages": ["ja", "en", "ko"]}, "night", language_any=True)
        self.assertEqual({t.language for t in tr}, {"ja", "en", "ko"})
        for t in tr:
            self.assertTrue(t.title and t.artist and t.reason)
            self.assertTrue(t.link.startswith(SPOTIFY_SEARCH))
        only_ko = p.recommend({"languages": ["ko"]}, "night", language_any=False)
        self.assertEqual({t.language for t in only_ko}, {"ko"})
        self.assertIn("listener-side only", p.play(tr[0]))
        self.assertTrue(p.log)

    def test_spotify_link_provider_builds_links_only(self):
        p = SpotifyLinkProvider()
        t = p.recommend({}, "sunny")[0]
        self.assertTrue(t.link.startswith("https://open.spotify.com/search/"))
        self.assertNotIn(" ", t.link)
        self.assertEqual(p.play(t), "listener-side only")
        self.assertTrue(issubclass(SpotifyLinkProvider, MusicProvider))

    def test_music_slot_in_script(self):
        with nonet():
            s = session(SAMPLE_MUSIC)
            out = s.play_all()
        cards = [e for e in s.engine.events if e["kind"] == "music"]
        self.assertEqual(len(cards), 1)
        self.assertTrue(cards[0]["card"]["link"].startswith("https://open.spotify.com/search/"))
        txt = " ".join(e["text"] for e in s.engine.events if e["kind"] == "speech")
        self.assertIn("ここでは流しません", txt)
        self.assertIn("おかえりなさい", txt)
        self.assertEqual([e for e in s.engine.events if e["kind"] == "music"][0]["dur"], 0.0)
        self.assertTrue(any("listener-side only" in l for l in s.music.log))

    def test_no_http_code_in_narrator_package(self):
        for f in (ROOT / "narrator").glob("*.py"):
            src = f.read_text(encoding="utf-8")
            for bad in ("urllib.request", "http.client", "import socket", "import requests", "urlopen"):
                self.assertNotIn(bad, src, f.name)


class NoNetworkTests(unittest.TestCase):
    def test_full_run_with_interrupts_makes_no_network_calls(self):
        with nonet(), mock.patch("radio.LiveClient._call_once", side_effect=AssertionError("no xAI calls")):
            s = session(SAMPLE_MUSIC, backend=LocalFileBackend())
            while s.pos < 6:
                s.step()
            s.interrupt("そういえば、昨日見た映画が最高でした")
            s.play_all()
        self.assertEqual(s.totals["requests"] > 0, True)       # モックの呼び出し（ネットワークではない）

    def test_live_llm_is_refused(self):
        class Live(MockLLM):
            is_live = True
        with self.assertRaises(RuntimeError):
            NarratorSession(load_script(SAMPLE), llm=Live())


class AppNarratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(app.AppState()))
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                raw = resp.read()
                return resp.status, resp.headers.get("Content-Type"), raw
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type"), e.read()

    def j(self, path, body=None):
        code, _, raw = self.req(path, body)
        return code, json.loads(raw.decode())

    def test_flow(self):
        code, r = self.j("/api/start", {"engine": "narrator", "script": "sample_narrator.md"})
        self.assertEqual((code, r["engine"], r["mode"], r["kind"]), (200, "narrator", "mock", "start"))
        self.assertEqual(len(r["outline"]), 5)
        sid = r["session_id"]
        for _ in range(7):
            code, r = self.j("/api/next", {"session_id": sid})
        self.assertEqual(r["kind"], "line")
        code, r = self.j("/api/interrupt", {"session_id": sid, "text": "そういえば、昨日見た映画が最高でした"})
        self.assertEqual((code, r["kind"], r["interrupt"]["parked"]), (200, "interrupt", True))
        self.assertEqual(r["parked_list"], ["昨日見た映画が最高でした"])
        code, r2 = self.j("/api/next", {"session_id": sid})
        self.assertEqual(r2["line"], r["interrupt"]["resume_pos"])
        code, r3 = self.j("/api/reply", {"session_id": sid, "text": "終わり"})
        self.assertEqual(r3["interrupt"]["class"], "end")
        self.assertEqual(self.j("/api/start", {"engine": "narrator", "script": "../app.py"})[0], 400)
        self.assertEqual(self.j("/api/start", {"engine": "narrator", "script": "nope.md"})[0], 400)
        sid2 = self.j("/api/start", {"engine": "single", "topic": "x"})[1]["session_id"]
        self.assertEqual(self.j("/api/next", {"session_id": sid2})[0], 400)

    def test_assets_route_is_whitelisted(self):
        code, ctype, raw = self.req("/assets/sfx/thud.wav")
        self.assertEqual((code, ctype), (200, "audio/wav"))
        self.assertEqual(raw[:4], b"RIFF")
        self.assertEqual(self.req("/assets/sfx/nope.wav")[0], 404)
        self.assertEqual(self.req("/assets/sfx/../../app.py")[0], 404)
        self.assertEqual(self.req("/assets/mapping.json")[0], 404)

    def test_page_has_narrator_ui(self):
        # 旧台本画面は /legacy（/ は /play へリダイレクト）
        code, _, raw = self.req("/legacy")
        html = raw.decode()
        self.assertIn('value="narrator"', html)
        self.assertIn("/static/app.js", html)
        self.assertNotIn("https://", html)  # 外部CDNなし（SpotifyリンクはJS内の文字列のみ）
        code, _, js = self.req("/static/app.js")
        self.assertEqual(code, 200)
        self.assertIn("api/interrupt", js.decode())
        self.assertIn("playCommercial", js.decode())
        self.assertIn("speechSynthesis", js.decode())


if __name__ == "__main__":
    unittest.main(verbosity=2)
