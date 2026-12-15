"""ショート動画用の書き出し（narrator/export.py）のテスト。モックのみ・ネットワークなし。"""
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from narrator import export  # noqa: E402
from narrator.script import load_script  # noqa: E402

SAMPLE = ROOT / "scripts" / "sample_narrator.md"
MUSIC = ROOT / "scripts" / "sample_narrator_music.md"
LOG = ROOT / "scripts" / "sample_session_log.json"
MUSIC_LINE_RE = export.MUSIC_TEXT_RE


def boom(*a, **k):
    raise AssertionError("network access attempted")


class ShortformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(socket.socket, "connect", boom):
            cls.data = export.export_shortform(str(MUSIC), export.load_session_log(LOG), 60)
            cls.plain = export.export_shortform(str(SAMPLE), [], 90)

    def all_rows(self, d):
        return d["rows"] + [r for c in d["clips"] for r in c["rows"]]

    def test_no_music_segment_or_song_intro_survives(self):
        for r in self.all_rows(self.data):
            self.assertNotIn(r["kind"], ("music",))
            self.assertNotEqual(r.get("tag"), "music")
            self.assertIsNone(MUSIC_LINE_RE.search(r.get("text", "")), r)
        md = export.to_markdown(self.data)
        for bad in ("ここで一曲", "おかえりなさい。", "ここでは流しません", "[MUSIC", "[おすすめ曲", "open.spotify.com"):
            self.assertNotIn(bad, md.split("## クリップ候補")[1])
        self.assertEqual(len(self.data["removed_music_spans"]), 1)
        self.assertTrue(any("ここで一曲" in t for t in self.data["removed_music_spans"][0]["removed_lines"]))

    def test_marker_replaces_music_with_mood_hint(self):
        markers = [r for r in self.data["rows"] if r["kind"] == "marker"]
        self.assertEqual(len(markers), 1)
        self.assertRegex(markers[0]["text"], r"^\[ここでアプリ内の曲を追加: 雰囲気=.+, 推奨尺=\d+s\]$")
        self.assertEqual(markers[0]["dur"], 0.0)
        for c in self.data["clips"]:
            self.assertTrue(c["music_marker"].startswith("[ここでアプリ内の曲を追加: 雰囲気="))
        none = export.export_shortform(str(MUSIC), [], 60, marker=False)
        self.assertEqual([r for r in none["rows"] if r["kind"] == "marker"], [])

    def test_timestamps_monotonic_and_contiguous(self):
        for d in (self.data, self.plain):
            prev = 0.0
            for r in d["rows"]:
                self.assertAlmostEqual(r["start"], prev, delta=0.11)
                self.assertGreaterEqual(r["end"], r["start"])
                prev = r["end"]
            self.assertAlmostEqual(prev, d["total_seconds"], delta=0.11)
            for c in d["clips"]:
                p = 0.0
                for r in c["rows"]:
                    self.assertAlmostEqual(r["clip_start"], p, delta=0.11)
                    self.assertGreaterEqual(r["clip_end"], r["clip_start"])
                    p = r["clip_end"]

    def test_music_removal_shortens_total(self):
        with_music = export.export_shortform(str(MUSIC), [], 60)
        without = export.export_shortform(str(SAMPLE), [], 60)
        self.assertAlmostEqual(with_music["total_seconds"], without["total_seconds"], delta=0.2)

    def test_bgm_flagged_and_sfx_kept(self):
        bgm = [r for r in self.data["rows"] if r["kind"] == "bgm"]
        self.assertTrue(bgm)
        self.assertTrue(all(r["flag"] == export.BGM_FLAG for r in bgm))
        sc = load_script(MUSIC)
        n_sfx = sum(1 for l in sc.lines for i in l.items if i.type == "sfx")
        self.assertEqual(sum(1 for r in self.plain["rows"] if r["kind"] == "sfx"), n_sfx)
        md = export.to_markdown(self.data)
        self.assertIn(export.BGM_FLAG, md)
        self.assertIn("[効果音: 階段を踏み外す「ドスッ」]", md)

    def test_clips_one_per_riff_hook_first_and_fit(self):
        for d, mx in ((self.data, 60), (self.plain, 90)):
            self.assertEqual([c["segment"].split("：")[0] for c in d["clips"]], ["ネタ1", "ネタ2", "ネタ3"])
            for c in d["clips"]:
                self.assertLessEqual(c["seconds"], mx)
                self.assertEqual(c["rows"][0]["kind"], "speech")
                self.assertEqual(c["rows"][0]["text"], c["hook"])
                self.assertFalse(any(r.get("pickup") for r in c["rows"]))
                self.assertFalse(any(r["source"] == "interrupt" for r in c["rows"]))
                self.assertNotIn(c["rows"][-1]["kind"], ("pause", "bgm"))
                self.assertEqual(sum(1 for r in c["rows"] if r["text"] == c["hook"] and r["kind"] == "speech"), 1)

    def test_tight_limit_trims(self):
        d = export.export_shortform(str(SAMPLE), [], 20)
        for c in d["clips"]:
            self.assertLessEqual(c["seconds"], 20)
            self.assertTrue(c["trimmed"])
            self.assertTrue(c["rows"])

    def test_session_log_interrupts_in_sheet(self):
        inter = [r for r in self.data["rows"] if r["source"] == "interrupt"]
        self.assertTrue(any(r["kind"] == "listener" and "映画" in r["text"] for r in inter))
        self.assertTrue(any(r["kind"] == "speech" and "賞味期限は" in r["text"] for r in inter))
        self.assertTrue(any(r["kind"] == "speech" and "昨日見た映画" in r["text"] and r["source"] == "callback"
                            for r in self.data["rows"]))
        self.assertEqual(export.load_session_log(LOG)[0]["at"], 9)

    def test_write_markdown_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            md, js = export.write(self.data, Path(d) / "x")
            j = json.loads(js.read_text(encoding="utf-8"))
            self.assertEqual(len(j["clips"]), 3)
            text = md.read_text(encoding="utf-8")
            self.assertIn("| 時刻 | 種類 | 内容 | 注意 |", text)
            self.assertIn("## カットシート", text)

    def test_cli(self):
        import run_narrator
        with tempfile.TemporaryDirectory() as d, mock.patch.object(socket.socket, "connect", boom):
            run_narrator.main(["--script", str(MUSIC), "--export", "shortform", "--max-seconds", "90",
                               "--session-log", str(LOG), "--out", str(Path(d) / "o")])
            j = json.loads((Path(d) / "o.json").read_text(encoding="utf-8"))
        self.assertEqual(j["max_seconds"], 90)

    def test_no_http_in_export(self):
        src = (ROOT / "narrator" / "export.py").read_text(encoding="utf-8")
        for bad in ("urllib", "http.client", "import socket", "requests"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
