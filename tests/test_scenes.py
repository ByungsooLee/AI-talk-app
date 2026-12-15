"""シーン選曲（場面に合わせて A/B/C と過去版を使い分ける）のテスト：選曲の決まり方・gap_only が声の下に流れないこと・設定の検証。"""
import copy
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from narrator import CatalogBackend, NarratorSession, SfxCatalog  # noqa: E402
from narrator.json_script import load_json_script, parse_json_script  # noqa: E402
from narrator.sfx_catalog import validate_catalog  # noqa: E402
from tests.test_sfx import SCRIPT  # noqa: E402

SFX = ROOT / "static" / "sfx"
RAW = json.loads((SFX / "catalog.json").read_text(encoding="utf-8"))
REAL_SCRIPTS = sorted((ROOT / "scripts_json").glob("*-01.json")) or sorted(Path(os.environ.get("TEATENDER_SCRIPTS_DIR", str(ROOT / "scripts_json"))).glob("*-01.json"))  # scripts_json/ は試す版に持ち込まない


def run(script, catalog=None):
    cat = catalog or SfxCatalog.load()
    s = NarratorSession(script, backend=CatalogBackend(cat), sfx_catalog=cat, theme_jingle=bool(cat.theme_jingle))   # app.py と同じ渡し方
    s.session_id = "b" * 32
    s.opening()
    steps = s.play_all()
    return s, steps


def music_events(steps):
    out = []
    for r in steps:
        for e in r["events"]:
            if e["kind"] in ("sfx", "bgm") and e.get("sfx_id"):
                out.append(e)
    return out


class Config(unittest.TestCase):
    def test_real_catalog_is_valid_and_scene_mode_is_the_default(self):
        self.assertEqual(validate_catalog(RAW, SFX), [])
        cat = SfxCatalog.load()
        self.assertTrue(cat.scene_mode)
        self.assertFalse(SfxCatalog.load(theme="a").scene_mode)
        d = copy.deepcopy(RAW); d["scenes"]["mode"] = "single"
        self.assertFalse(SfxCatalog(d, SFX, scene_profile="classic").scene_mode)      # classic（従来の scenes）の mode=single
        d = copy.deepcopy(RAW); d["scene_profiles"]["dandy"]["mode"] = "single"
        self.assertFalse(SfxCatalog(d, SFX).scene_mode)                              # 標準の選曲プロファイル（dandy）の mode=single

    def test_theme_env_var_overrides_scenes_with_a_single_theme(self):
        old = os.environ.get("TEATENDER_THEME")
        os.environ["TEATENDER_THEME"] = "c"
        try:
            cat = SfxCatalog.load()
            self.assertFalse(cat.scene_mode)
            self.assertEqual(cat.active_theme, "c")
            s, steps = run(parse_json_script(SCRIPT), cat)
            self.assertTrue(all(not e.get("scene") for e in music_events(steps)))
            auto = [e["sfx_id"] for e in music_events(steps) if e.get("source") == "auto" and e["kind"] == "sfx"]
            self.assertEqual((auto[0], auto[-1]), ("jingle_c", "jingle_c"))
        finally:
            if old is None:
                os.environ.pop("TEATENDER_THEME", None)
            else:
                os.environ["TEATENDER_THEME"] = old

    def test_validator_rejects_bad_scenes(self):
        def bad(fn, word):
            d = copy.deepcopy(RAW); fn(d)
            errs = validate_catalog(d, SFX)
            self.assertTrue(any(word in x for x in errs), (word, errs))
        bad(lambda d: d["scenes"]["moods"][0]["bed"].append("bgm_lazy_theme_v1"), "gap_only")          # しゃべりの下に gap_only は置けない
        bad(lambda d: d["scenes"]["open"].__setitem__("bed", "theme_c_bed"), "gap_only")
        bad(lambda d: d["scenes"]["moods"][0]["jingles"].append("nope"), "nope")
        bad(lambda d: d["scenes"]["moods"][0]["jingles"].append("bgm_calm"), "sfx")
        bad(lambda d: d["scenes"]["moods"][0].__setitem__("gap_hold_sec", 30), "0〜8")
        bad(lambda d: d["scenes"]["moods"][1].__setitem__("mood", "funny"), "重複")
        bad(lambda d: d["scenes"]["moods"][0].__setitem__("keywords", []), "keywords")
        bad(lambda d: d["scenes"]["moods"][1].__setitem__("gap", None) or d["scenes"]["moods"][1].__setitem__("gap_hold_sec", 2), "gap がない")
        bad(lambda d: d["scenes"].__setitem__("mode", "x"), "scenes.mode")
        bad(lambda d: d["scenes"]["closing"].__setitem__("gap", "ping_soft"), "bgm")
        bad(lambda d: next(e for e in d["entries"] if e["id"] == "bgm_lazy_theme_v3").pop("speech"), "speech")
        bad(lambda d: next(e for e in d["entries"] if e["id"] == "bgm_lazy_theme_v3").__setitem__("speech", "safe"), "lead")

    def test_classification_matches_the_measurement(self):
        m = json.loads((SFX / "self" / "speech_safety.json").read_text(encoding="utf-8"))
        th = m["threshold_db"]
        by = {e["id"]: e for e in RAW["entries"]}
        for sid, v in m["beds"].items():
            e = by[sid]
            want = "gap_only" if (e.get("lead") or v["speech_snr_db"] < th) else "safe"
            self.assertEqual((e["speech"], e["speech_snr_db"]), (want, v["speech_snr_db"]), sid)
        for sid in ("bgm_lazy_theme_v1", "bgm_lazy_theme_v2", "bgm_lazy_theme_v3"):             # リード入りは必ず gap_only
            self.assertEqual(by[sid]["speech"], "gap_only")
        for sid in ("bgm_lazy_theme", "bgm_lazy_theme_v4", "theme_a_bed", "theme_b_bed", "bgm_calm", "bgm_nostalgic", "bgm_bright"):
            self.assertEqual(by[sid]["speech"], "safe", sid)
        # 過去版は自作・checked_date 付きで、ファイルがある
        for v in range(1, 6):
            e = by[f"bgm_lazy_theme_v{v}"]
            self.assertEqual((e["source"], e["checked_date"], e["reserved"]), ("self", "2026-12-14", True))
            self.assertTrue((SFX / e["file"]).is_file())

    def test_cues_never_pick_gap_only_music(self):
        cat = SfxCatalog.load()
        for mood in ("ゆるい", "脱力", "ジングル", "締め", "明るい", "懐かしい", "落ち着き", "", "テーマ"):
            for k in "abcde":
                e = cat.pick_cue("bgm", mood, k)
                self.assertNotEqual(e.speech, "gap_only")
                self.assertFalse(e.reserved)

    def test_backend_refuses_to_start_gap_only_as_a_bed(self):
        be = CatalogBackend(SfxCatalog.load())
        with self.assertRaises(ValueError):
            be.handle({"t": 0.0, "kind": "bgm", "action": "start", "label": "x", "sfx_id": "bgm_lazy_theme_v1", "dur": 0, "text": ""})
        be.handle({"t": 0.0, "kind": "bgm", "action": "gap", "label": "x", "sfx_id": "bgm_lazy_theme_v1", "dur": 0, "text": ""})   # すき間BGMとしては OK


class Mapping(unittest.TestCase):
    """従来（classic）の選曲。標準は声に合わせた dandy プロファイルなので、classic に戻せること（フォールバック）も兼ねて確認する。"""
    def setUp(self):
        self.cat = SfxCatalog.load(scene_profile="classic")
        self.assertEqual(self.cat.scene_profile, "classic")

    def seq(self, script):
        s, steps = run(script, self.cat)
        return s, steps, [(e["kind"], e.get("action"), e["sfx_id"], e.get("role")) for e in music_events(steps)]

    def test_selection_is_deterministic(self):
        for path in REAL_SCRIPTS + [None]:
            sc = (lambda: load_json_script(path)) if path else (lambda: parse_json_script(SCRIPT))
            a = self.seq(sc())[2]
            b = self.seq(sc())[2]
            self.assertEqual(a, b, path)
            self.assertTrue(a)

    def test_show_open_and_closing(self):
        for sc in [parse_json_script(SCRIPT)] + [load_json_script(p) for p in REAL_SCRIPTS]:
            s, steps, seq = self.seq(sc)
            self.assertEqual(seq[0], ("sfx", None, "jingle_b", "show_start"))                  # 番組の頭：ジングルB → テーマのメロディ
            self.assertEqual(seq[1], ("bgm", "start", "bgm_lazy_theme", "scene_bed"))
            e1 = music_events(steps)[1]
            self.assertTrue(e1["stem_url"].endswith("bgm_lazy_theme_melody.wav"))
            self.assertGreater(e1["hold_sec"], 0)
            self.assertEqual(seq[-1], ("sfx", None, "jingle_theme", "closing"))                # 最後のひと言のあと
            gaps = [x for x in seq if x[1] == "gap" and x[3] == "pre_closing"]
            self.assertEqual(gaps, [("bgm", "gap", "bgm_lazy_theme_v1", "pre_closing")])      # 締めの前だけ v1（gap_only）
            self.assertLess(seq.index(gaps[0]), len(seq) - 1)
            done = steps[-1]
            self.assertTrue(done["done"])
            self.assertEqual([e["sfx_id"] for e in done["events"] if e["kind"] == "sfx"], ["jingle_theme"])

    def test_mood_decides_jingle_gap_and_bed_and_no_back_to_back_repeat(self):
        cat = self.cat
        def mk(labels):
            segs = [{"seg_id": "o", "label": "オープニング", "lines": ["どうも。", "始めます。"], "ask": None, "return_line": "戻ります。", "cues": [], "humor_basis": []}]
            for i, (lab, cue) in enumerate(labels):
                segs.append({"seg_id": f"n{i}", "label": lab, "lines": ["ひとつ目です。", "ふたつ目です。"], "ask": None, "return_line": "戻ります。",
                             "cues": [{"at": 1, "type": "bgm", "mood": cue}] if cue else [], "humor_basis": []})
            d = dict(SCRIPT, segments=segs, closing={"callback_seg": "o", "lines": ["おしまい。"]})
            return parse_json_script(d)
        sc = mk([("ネタ1：あるある", None), ("ネタ2：気づきの話", None), ("ネタ3：前向きな話", None), ("ネタ4：昔のしみじみ", None), ("ネタ5：夜の静かな話", None),
                 ("ネタ6：ゆるい話", None), ("ネタ7：普通の話", None), ("ネタ8：普通の話2", None)])
        s, steps = run(sc, cat)
        by = {}
        for e in music_events(steps):
            if e.get("scene") == "transition":
                by.setdefault(e["seg"], []).append(e)
        moods = [s.scenes.plan(i)["mood"] for i in range(1, 9)]
        self.assertEqual(moods, ["funny", "key", "upbeat", "nostalgic", "calm", "lazy", "default", "default"])
        jingles = [next(e["sfx_id"] for e in by[i] if e["kind"] == "sfx") for i in range(1, 9)]
        for a, b in zip(["jingle_b"] + jingles, jingles):
            self.assertNotEqual(a, b)                                               # 直前（番組の頭の jingle_b も含む）と同じジングルを続けない
        for i, mood in zip(range(1, 9), moods):
            ok = {m["mood"]: m for m in cat.scenes["moods"]}.get(mood, cat.scenes["default"])
            self.assertIn(jingles[i - 1], ok["jingles"])
            bed = next(e for e in by[i] if e["kind"] == "bgm" and e["action"] == "start")
            self.assertIn(bed["sfx_id"], ok["bed"])
            gap = [e["sfx_id"] for e in by[i] if e.get("action") == "gap"]
            self.assertEqual(gap, [ok["gap"]] if ok.get("gap") else [])
        self.assertEqual(s.scenes.plan(1)["gap"].id, "theme_c_bed")                 # 笑い → ジングルC＋Cのすき間BGM
        self.assertEqual(jingles[0], "jingle_c")

    def test_bgm_cues_in_the_script_follow_the_scene_bed(self):
        s, steps = run(parse_json_script(SCRIPT))
        for r in steps:
            for e in r["events"]:
                if e["kind"] == "bgm" and e.get("action") == "start":
                    self.assertEqual(self.cat.by_id[e["sfx_id"]].speech, "safe")


class GapOnlyNeverUnderSpeech(unittest.TestCase):
    def test_gap_only_music_only_plays_before_the_next_line_and_is_never_a_bed(self):
        cat = SfxCatalog.load()
        scripts = [parse_json_script(SCRIPT)] + [load_json_script(p) for p in REAL_SCRIPTS]
        gaps_seen = 0
        for sc in scripts:
            s, steps = run(sc, cat)
            for r in steps:
                evs = r["events"]
                for i, e in enumerate(evs):
                    if e["kind"] != "bgm" or not e.get("sfx_id"):
                        continue
                    ent = cat.by_id[e["sfx_id"]]
                    if e.get("action") == "gap":
                        gaps_seen += 1
                        self.assertTrue(e["gap_only"])
                        self.assertGreater(e["hold_sec"], 0)                                   # 黙って聞かせる時間がある
                        self.assertLessEqual(e["hold_sec"], 8)
                        self.assertFalse(any(x["kind"] == "speech" for x in evs[:i]), "声の後ろにすき間BGMがある")   # 同じ回の声より前に出る
                    else:
                        self.assertEqual(e.get("action"), "start")
                        self.assertEqual(ent.speech, "safe", e["sfx_id"])                      # しゃべりの下の BGM は safe だけ
                self.assertTrue(r["kind"] != "interrupt" or not any(x.get("action") == "gap" for x in evs))
            self.assertTrue(any(e.get("action") == "gap" for e in music_events(steps)))
        self.assertGreaterEqual(gaps_seen, 5)

    def test_interrupts_never_start_gap_music(self):
        cat = SfxCatalog.load()
        s = NarratorSession(parse_json_script(SCRIPT), backend=CatalogBackend(cat), sfx_catalog=cat)
        s.session_id = "c" * 32; s.opening()
        s.step(); s.step()
        r = s.interrupt("それってどういうこと？")
        self.assertFalse(any(e.get("action") == "gap" for e in r["events"]))

    def test_app_js_kills_the_gap_music_when_speech_starts(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("GAP_OUT = 0.3", js)
        body = js[js.index("function narration(key, on)"):]
        body = body[:body.index("async function load(url)")]
        self.assertIn("if (on) killGap();", body)                                              # 声（読み上げ・文字送り・バージイン）が始まったら消す
        start = js[js.index("async function startGap"):]
        start = start[:start.index("function narration(key, on)")]
        self.assertIn("if (narrating.size > 0)", start)                                         # しゃべっている間は鳴らさない（読み込み前と後の2回）
        self.assertGreaterEqual(start.count("narrating.size > 0"), 2)
        self.assertIn("ev.action === \"gap\"", js)
        self.assertIn("ev.hold_sec", js)                                                        # 黙ったままの待ち時間


class Logging(unittest.TestCase):
    def test_timing_log_records_the_chosen_music_and_why(self):
        s, steps = run(load_json_script(REAL_SCRIPTS[0]))
        log = s.timing_log()
        for seg in log["segments"]:
            sc = seg["scene"]
            self.assertTrue(sc and sc["why"] and sc["scene"] in ("show_open", "transition", "closing"), seg["seg_id"])
        self.assertEqual(log["segments"][0]["scene"]["scene"], "show_open")
        self.assertEqual(log["segments"][-1]["scene"]["gap"], "bgm_lazy_theme_v1")
        sounds = [x for x in log["sound_events"] if x.get("scene")]
        self.assertTrue(sounds)
        for x in sounds:
            self.assertTrue(x["why"] and x["scene"] and x["seg_id"] and x["sfx_id"] and "at_sec" in x)
        gaps = [x for x in sounds if x.get("action") == "gap"]
        self.assertTrue(gaps and all(x["speech"] == "gap_only" for x in gaps))
        import csv, io
        rows = list(csv.DictReader(io.StringIO(s.timing_csv())))
        self.assertIn("music_scene", rows[0])
        self.assertTrue(all(r["music_scene"] for r in rows))


if __name__ == "__main__":
    unittest.main()
