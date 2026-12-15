"""sound_director / SFXライブラリ / キュー制限 / 好みプロファイル / 自動再生禁止。"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from narrator.script import load_script  # noqa: E402
from narrator.session import NarratorSession  # noqa: E402
from narrator.sound_library import KeywordTagMatcher, SoundLibrary, SoundMatcher  # noqa: E402
from narrator.taste import TasteBuilder  # noqa: E402
from narrator.music import MockMusicProvider, SpotifyLinkProvider, search_link  # noqa: E402
from pipeline.agents.cue_guard import CueGuard  # noqa: E402
from pipeline.agents.sound_director import SoundDirector, strip_play_sfx  # noqa: E402
from speech.stt import LiveSTTAdapter  # noqa: E402
from speech.tts import LiveTTSAdapter  # noqa: E402

SAMPLE = ROOT / "scripts" / "sample_narrator.md"
SAMPLE_MUSIC = ROOT / "scripts" / "sample_narrator_music.md"


class SoundLibraryTests(unittest.TestCase):
    def setUp(self):
        self.lib = SoundLibrary()

    def test_keyword_match_stairs(self):
        hits = self.lib.find("階段を踏み外した", tags=["impact"])
        self.assertTrue(hits)
        self.assertEqual(hits[0].id, "thud")

    def test_resolve_play_sfx(self):
        ev = self.lib.resolve_play("beep3", 0.5)
        self.assertEqual(ev["kind"], "sfx")
        self.assertEqual(ev["url"], "/assets/sfx/beep3.wav")
        self.assertFalse(ev["autoplay_music"])

    def test_matcher_interface_swappable(self):
        self.assertIsInstance(self.lib.matcher, SoundMatcher)
        empty = KeywordTagMatcher([])
        lib = SoundLibrary(matcher=empty)
        self.assertEqual(lib.find("thud"), [])


class SoundDirectorTests(unittest.TestCase):
    def test_strip_play_sfx(self):
        text, cues = strip_play_sfx("あ、そこです play_sfx('thud', 0.9) ね。")
        self.assertEqual(cues, [{"tag": "thud", "intensity": 0.9}])
        self.assertNotIn("play_sfx", text)

    def test_enrich_from_context(self):
        sd = SoundDirector(llm=None)
        out = sd.enrich_reaction("階段の話ですね。", listener_text="踏み外しそうになった", segment_title="階段")
        self.assertTrue(out["cues"])
        self.assertEqual(out["cues"][0]["label"], "thud")
        self.assertFalse(out["autoplay_music"])

    def test_interrupt_emits_dynamic_sfx(self):
        s = NarratorSession(load_script(SAMPLE))
        while s.pos < 16:
            s.step()
        r = s.interrupt("賞味期限って、過ぎてもすぐ危なくないの？")
        # 質問でもコンテキスト次第。dynamic_sfx キーはある
        self.assertIn("dynamic_sfx", r)
        self.assertFalse(r.get("autoplay_music"))


class CueGuardTests(unittest.TestCase):
    def test_rate_limit_two_per_minute(self):
        g = CueGuard(max_per_minute=2)
        cues = [{"label": "a"}, {"label": "b"}, {"label": "c"}]
        r1 = g.allow(now_t=10.0, topic_text="朝の話", cues=cues)
        self.assertEqual(len(r1["allowed"]), 2)
        self.assertEqual(len(r1["rejected"]), 1)
        r2 = g.allow(now_t=20.0, topic_text="朝の話", cues=[{"label": "d"}])
        self.assertEqual(r2["allowed"], [])
        self.assertEqual(r2["rejected"][0]["why"], "rate_limit")

    def test_heavy_topic_blocks(self):
        g = CueGuard()
        r = g.allow(now_t=0, topic_text="悲しい話で沈んだ気持ち", cues=[{"label": "ding"}])
        self.assertEqual(r["allowed"], [])
        self.assertEqual(r["reason"], "heavy_topic")

    def test_rejects_autoplay_music_flag(self):
        g = CueGuard()
        r = g.allow(now_t=0, topic_text="明るい朝", cues=[{"label": "x", "autoplay_music": True}])
        self.assertEqual(r["allowed"], [])
        self.assertTrue(any(x["why"] == "no_autoplay_commercial" for x in r["rejected"]))


class TasteProfileTests(unittest.TestCase):
    def test_mood_and_artist(self):
        b = TasteBuilder()
        b.observe("夜に静かな洋楽が好きで、Norah Jones とか")
        p = b.profile
        self.assertEqual(p.mood, "night")
        self.assertIn("en", p.languages)
        self.assertEqual(p.languages[0], "en")
        self.assertIn("Norah Jones", p.artists)

    def test_forget(self):
        b = TasteBuilder()
        b.observe("YOASOBI が好き")
        b.observe("覚えないで")
        self.assertTrue(b.profile.opted_out)
        self.assertEqual(b.profile.to_music_profile()["likes"], [])

    def test_pii_skipped(self):
        b = TasteBuilder()
        b.observe("連絡は test@example.com で")
        self.assertEqual(b.profile.likes, [])
        self.assertIn("pii_skipped", b.profile.notes)

    def test_music_slot_uses_taste(self):
        b = TasteBuilder()
        b.observe("朝の邦楽が好き、荒井由実")
        s = NarratorSession(load_script(SAMPLE_MUSIC), profile=b.profile.to_music_profile())
        s.taste = b
        # おすすめ曲スロットまで進める
        found = None
        for _ in range(80):
            r = s.step()
            cards = [e for e in r.get("events") or [] if e.get("kind") == "music"]
            if cards:
                found = cards[0]["card"]
                break
            if r.get("done"):
                break
        self.assertIsNotNone(found)
        self.assertFalse(found.get("autoplay"))
        self.assertIn("open.spotify.com/search/", found["link"])


class NoAutoplayTests(unittest.TestCase):
    def test_music_provider_play_is_listener_side(self):
        m = MockMusicProvider()
        tracks = m.recommend({"languages": ["ja"]}, "calm")
        self.assertIn("listener-side only", m.play(tracks[0]))

    def test_spotify_link_provider_no_http(self):
        import narrator.music as music_mod
        src = music_mod.__file__
        text = Path(src).read_text(encoding="utf-8")
        self.assertNotIn("urlopen", text)
        self.assertNotIn("http.client", text)
        p = SpotifyLinkProvider()
        t = p.recommend({"languages": ["ja"]}, "night")[0]
        self.assertTrue(t.link.startswith("https://open.spotify.com/search/"))
        self.assertEqual(p.play(t), "listener-side only")
        self.assertTrue(search_link("Lemon", "米津玄師").endswith("Lemon%20%E7%B1%B3%E6%B4%A5%E7%8E%84%E5%B8%AB") or
                        "Lemon" in search_link("Lemon", "米津玄師"))

    def test_session_opening_declares_no_autoplay(self):
        s = NarratorSession(load_script(SAMPLE))
        r = s.opening()
        self.assertFalse(r["autoplay_music"])


class SpeechStubTests(unittest.TestCase):
    def test_live_stt_refuses_without_flag(self):
        with self.assertRaises(RuntimeError):
            LiveSTTAdapter(enabled=False)
        with mock.patch.dict("os.environ", {"TEATENDER_LIVE_SPEECH": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                LiveSTTAdapter(enabled=True)

    def test_live_tts_refuses_without_env(self):
        with self.assertRaises(RuntimeError):
            LiveTTSAdapter(enabled=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
