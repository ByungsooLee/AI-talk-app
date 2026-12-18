"""ホスト鼻歌（シグネチャーハミング）。"""
from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freetalk import FreeTalkSession  # noqa: E402
from freetalk import hum as hum_mod  # noqa: E402

EXPECTED_SHA = {
    "hum1.mp3": "9c704fa5a1e013a3a4c20d1cf21d2f9c2c7e138002ed86b5683a93b3264b526d",
    "hum2.mp3": "e5dd07a324d9d320e88944d709b261b6e56443e6e245ae135786f8ef251e311e",
    "hum3.mp3": "909f2594559dd8e7ae886b4319acd7db5cbf88165fd4bf2ef6208ced3c498a0b",
    "hum4.mp3": "2db4484f79ec2b181742ef257ddf06937a6dfc487082c034bdefc49520c9b86f",
    "hum5.mp3": "a29d44a6120183b0f4e90d29dcf1812063403e0f2590cb94f37585b0be7103e6",
    "hum6.mp3": "7e149e3970bb876537ef59352b923be4b2d3c7226518d7db1a4f330f01d98ed9",
}


class HumFilesTests(unittest.TestCase):
    def test_sha256_and_present(self):
        d = ROOT / "static" / "hum"
        self.assertTrue(d.is_dir())
        for name, digest in EXPECTED_SHA.items():
            path = d / name
            self.assertTrue(path.is_file(), name)
            got = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(got, digest, name)


class HumGateTests(unittest.TestCase):
    def test_fixed_clip_and_limits(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]

        g = hum_mod.HumGate(enabled=True, pick="3", clock=now, rng=__import__("random").Random(0))
        self.assertEqual(g.clip_id, 3)
        # too early
        d0 = g.decide(show_elapsed_sec=10, opening_stage="done", phase="invite")
        self.assertFalse(d0["played"])
        self.assertEqual(d0["skip_cause"], "too_early")
        # ok
        d1 = g.decide(show_elapsed_sec=40, opening_stage="done", phase="invite")
        self.assertTrue(d1["played"])
        self.assertEqual(d1["clip_id"], 3)
        self.assertEqual(d1["url"], "/static/hum/hum3.mp3")
        # cooldown
        clock["t"] = 30.0
        d2 = g.decide(show_elapsed_sec=70, opening_stage="done", phase="invite")
        self.assertFalse(d2["played"])
        self.assertEqual(d2["skip_cause"], "cooldown")
        # second after cooldown
        clock["t"] = 100.0
        d3 = g.decide(show_elapsed_sec=140, opening_stage="done", phase="invite")
        self.assertTrue(d3["played"])
        # cap
        clock["t"] = 200.0
        d4 = g.decide(show_elapsed_sec=240, opening_stage="done", phase="invite")
        self.assertFalse(d4["played"])
        self.assertEqual(d4["skip_cause"], "show_cap")

    def test_sensitive_blocks(self):
        g = hum_mod.HumGate(enabled=True, pick="1", clock=lambda: 100.0)
        d = g.decide(
            show_elapsed_sec=60, opening_stage="done", phase="invite",
            guest_text="病気の話",
        )
        self.assertFalse(d["played"])
        self.assertEqual(d["skip_cause"], "sensitive_topic")

    def test_opening_blocks(self):
        g = hum_mod.HumGate(enabled=True, pick="2", clock=lambda: 100.0)
        d = g.decide(show_elapsed_sec=60, opening_stage="await_name", phase="opening")
        self.assertFalse(d["played"])
        self.assertEqual(d["skip_cause"], "opening")


class HumSessionTests(unittest.TestCase):
    def setUp(self):
        self.topic = {
            "id": "warmup", "title": "雑談", "summary": "",
            "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
            "source": "warmup",
        }

    def test_start_picks_fixed_clip(self):
        sess = FreeTalkSession(
            self.topic, lang="ja", llm="mock", lottery=True,
            hum=True, hum_pick="5", hum_rng=__import__("random").Random(1),
        )
        pack = sess.start()
        self.assertEqual(sess.hum.clip_id, 5)
        self.assertEqual(pack["hum"]["clip_id"], 5)
        self.assertIn("/static/hum/hum5.mp3", pack["hum"]["url"])

    def test_hum_after_nudge_keeps_waiting(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]

        sess = FreeTalkSession(
            self.topic, lang="ja", llm="mock", lottery=False, target_min=10,
            hum=True, hum_pick="2", clock=now,
        )
        sess.start()
        from tests.freetalk_helpers import give_name
        give_name(sess, "みどり")
        # 第一質問待ち → 促し
        nudge = sess.next_chunk(silence=True)
        self.assertTrue(nudge.get("invite_nudge") or "ゆっくり" in (nudge.get("text") or ""))
        # 30秒経過後の沈黙 → 鼻歌
        clock["t"] = 40.0
        hum = sess.next_chunk(silence=True)
        self.assertTrue(hum.get("hum") and hum["hum"].get("played"))
        self.assertTrue(hum.get("awaiting_listener"))
        self.assertTrue(hum.get("keep_waiting"))
        kinds = [e["kind"] for e in hum["events"]]
        self.assertIn("hum", kinds)
        self.assertEqual(hum["events"][0]["url"], "/static/hum/hum2.mp3")
        self.assertEqual(sess.hum.played_count, 1)
        # 同じ番組では同じ clip
        clock["t"] = 140.0
        hum2 = sess.next_chunk(silence=True)
        if hum2.get("hum") and hum2["hum"].get("played"):
            self.assertEqual(hum2["hum"]["clip_id"], 2)
            self.assertEqual(sess.hum.played_count, 2)

    def test_hum_off(self):
        clock = {"t": 0.0}

        def now():
            return clock["t"]

        sess = FreeTalkSession(
            self.topic, lang="ja", llm="mock", lottery=False, target_min=10,
            hum=False, hum_pick="1", clock=now,
        )
        sess.start()
        from tests.freetalk_helpers import give_name
        give_name(sess, "みどり")
        sess.next_chunk(silence=True)  # nudge
        clock["t"] = 50.0
        pack = sess.next_chunk(silence=True)
        self.assertFalse((pack.get("hum") or {}).get("played"))
        self.assertTrue(pack.get("keep_waiting") or pack.get("awaiting_listener"))


class HumUiTests(unittest.TestCase):
    def test_html_controls(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn('id="setHum"', html)
        self.assertIn('id="setHumPick"', html)
        self.assertIn('id="humPreviewRow"', html)
        self.assertIn('id="humPlayAllBtn"', html)
        self.assertIn("全部続けて聞く", html)
        self.assertIn('id="humBtn"', html)
        self.assertIn("♪ 鼻歌", html)

    def test_js_manual_and_playlist(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("playManualHum", js)
        self.assertIn("playAllHums", js)
        self.assertIn("counts_toward_limit: false", js)
        self.assertIn("hum_queued", js)
        self.assertIn("stopHum", js)
        self.assertIn("Mixer.stopSfx", js)
        mixer = (ROOT / "static" / "mixer.js").read_text(encoding="utf-8")
        self.assertIn("stopSfx", mixer)
        self.assertIn("sfxBusy", mixer)


if __name__ == "__main__":
    unittest.main()
