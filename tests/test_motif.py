"""ソニックロゴ案 M1/M2/M3（1つの決めのモチーフからテーマ・ジングル・場面転換3種・しゃべり用の下敷きを作る）のテスト。
音は聴けないので、測れるもの（モチーフの形・コードとの整合・ファイルの整合・帯域のエネルギー・選曲プロファイルの検証と動作・声とのマスキング指標）を確かめる。"""
import copy
import importlib.util
import json
import os
import sys
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from narrator import SfxCatalog  # noqa: E402
from narrator.json_script import load_json_script, parse_json_script  # noqa: E402
from narrator.sfx_catalog import validate_catalog  # noqa: E402
from tests.test_sfx import SCRIPT  # noqa: E402
from tests.test_scenes import REAL_SCRIPTS, music_events, run  # noqa: E402

SFX = ROOT / "static" / "sfx"
SELF = SFX / "self"
RAW = json.loads((SFX / "catalog.json").read_text(encoding="utf-8"))
KEYS = ("m1", "m2", "m3")
STINGS = ("bright", "funny", "shimi")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(path).parent))
    try:
        spec.loader.exec_module(m)
    finally:
        sys.path.pop(0)
    return m


def read(p):
    with wave.open(str(p)) as w:
        sr, n = w.getframerate(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2") / 32768.0
    return x, sr


def band_db(x, sr, lo, hi):
    f = np.fft.rfftfreq(len(x), 1 / sr)
    y = np.fft.irfft(np.fft.rfft(x) * ((f >= lo) & (f < hi)), len(x))
    return 20 * np.log10(np.sqrt(np.mean(y ** 2)) + 1e-12)


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12)


GEN = load_module("gen_theme_motif_t", SELF / "gen_theme_motif.py")
DANDY = load_module("gen_theme_dandy_t2", SELF / "gen_theme_dandy.py")


class Motif(unittest.TestCase):
    """モチーフの形：短い・せまい・声より十分上・跳躍は少なく・繰り返す・和音に合う・案どうしで違う。"""

    def test_the_call_is_short_narrow_and_sits_well_above_the_voice(self):
        for k, sp in GEN.VARIANTS.items():
            call = GEN.call_notes(sp)
            pitches = [n[3] for n in call]
            self.assertTrue(4 <= len(call) <= 5, k)                                    # 3〜5音のモチーフ（ロゴは3〜6音が目安）
            self.assertLessEqual(max(pitches) - min(pitches), 14, k)                    # 1オクターブ＋2度まで（歌える）
            self.assertTrue(all(abs(i) <= 9 for i in GEN.call_intervals(sp)), k)        # 跳躍は6度まで
            self.assertLessEqual(max(n[1] + n[2] for n in call), 6.0, k)                # コールは1〜1.5小節におさまる
            allp = [n[3] for n in sp["lead"]]
            self.assertGreaterEqual(min(allp), 72, k)                                   # C5(523Hz)以上＝声の基音 約100Hz の2オクターブ以上上
            self.assertLessEqual(max(allp), 91, k)                                      # G6 まで

    def test_the_call_comes_back_many_times_and_lands_on_a_stable_note(self):
        for k, sp in GEN.VARIANTS.items():
            ivs = {}
            for bar in range(8):
                ns = [n for n in sp["lead"] if n[0] == bar]
                ivs[bar] = [b[3] - a[3] for a, b in zip(ns, ns[1:])][:len(GEN.call_intervals(sp))]
            same = [b for b in range(8) if ivs[b] == GEN.call_intervals(sp)]
            self.assertGreaterEqual(len(same), 2, (k, same))                           # 同じ形が2回以上（M2は4回）
            if k == "m2":
                self.assertEqual(same, [0, 2, 4, 6])
            # 8小節の最後は主和音の構成音に着地
            last = sp["lead"][-1]
            self.assertIn(last[3] % 12, GEN.LIB[sp["chords"][-1][3]][2], k)

    def test_strong_beats_are_chord_tones(self):
        for k, sp in GEN.VARIANTS.items():
            self.assertEqual(GEN.check_melody(sp), [], k)
        lv = json.loads((SELF / "levels.json").read_text(encoding="utf-8"))
        for k in KEYS:
            self.assertEqual(lv[f"motif_{k}"]["melody_non_chord_tones_on_strong_beats"], [])

    def test_candidates_are_different_from_each_other_and_from_d1_d2(self):
        pats = {k: tuple(GEN.call_intervals(sp)) for k, sp in GEN.VARIANTS.items()}
        for k, sp in DANDY.VARIANTS.items():
            first = [n for n in sp["lead"] if n[0] == 0][:4]
            pats["d" + k] = tuple(b[3] - a[3] for a, b in zip(first, first[1:]))
        self.assertEqual(len(set(pats.values())), len(pats), pats)
        self.assertEqual(len({sp["key"] for sp in GEN.VARIANTS.values()}), 3)
        self.assertEqual(len({sp["inst"] for sp in GEN.VARIANTS.values()}), 3)         # リードの楽器もちがう（カズー風／口笛風／エレピ）

    def test_the_bed_stabs_echo_the_motif_rhythm_without_any_melody_pitch(self):
        for k, sp in GEN.VARIANTS.items():
            onsets = {n[1] for n in GEN.call_notes(sp)}
            comp = {c[0] for c in sp["comp"]}
            self.assertGreaterEqual(len(onsets & comp), 3, (k, onsets, comp))          # コールの4音のうち3つ以上のリズムを、下敷きのスタブが写す

    def test_chord_library_is_consistent(self):
        for name, (root, uke, pcs) in GEN.LIB.items():
            self.assertTrue(all(n % 12 in pcs for n in uke), name)                     # ボイシングの音は宣言した構成音の中
            self.assertLessEqual(max(uke) + 12, 80, name); self.assertGreaterEqual(min(uke) + 12, 62, name)   # 下敷きでは +12：D4(294Hz)以上＝280Hzハイパスの上
        for sp in GEN.VARIANTS.values():
            for c in sp["chords"] + [(0, 0, 0, sp["stab"]), (0, 0, 0, sp["iv"])]:
                self.assertIn(c[3], GEN.LIB)


class Files(unittest.TestCase):
    def test_bed_stem_theme_are_in_sync_and_loop_cleanly(self):
        for k in KEYS:
            bed, sr = read(SELF / f"motif_{k}_bed.wav"); stem, _ = read(SELF / f"motif_{k}_melody.wav"); th, _ = read(SELF / f"motif_{k}_theme.wav")
            self.assertEqual((len(bed), len(stem)), (len(th), len(th)))
            self.assertTrue(16 <= len(bed) / sr <= 24, k)
            for x in (bed, stem, th):
                self.assertLess(abs(x[0] - x[-1]), 0.02, k)
                self.assertLess(np.abs(x).max(), 0.7, k)
            peak = np.abs(bed + stem).max()
            self.assertTrue(np.allclose(th, (bed + stem) * min(1.0, GEN.g.PEAK_MAX / peak), atol=1e-3), k)   # テーマ＝下敷き＋ステム

    def test_jingle_and_stings_are_short_clean_and_at_a_steady_level(self):
        for k in KEYS:
            for name in [f"jingle_motif_{k}"] + [f"sting_motif_{k}_{s}" for s in STINGS]:
                x, sr = read(SELF / f"{name}.wav")
                self.assertTrue(2.0 <= len(x) / sr < 5.0, name)
                self.assertLess(np.abs(x).max(), 0.7, name)
                self.assertLess(abs(x[0]), 0.002); self.assertLess(abs(x[-1]), 0.002)
                self.assertTrue(-22.5 < rms_db(x) < -17.5, (name, rms_db(x)))
            j, _ = read(SELF / f"jingle_motif_{k}.wav")
            self.assertGreater(len(j) / sr, 3.5, k)                                     # ロゴ（コール＋着地＋決め）

    def test_stings_are_three_versions_of_the_same_motif_but_not_copies(self):
        for k in KEYS:
            xs = [read(SELF / f"sting_motif_{k}_{s}.wav")[0] for s in STINGS]
            for i in range(3):
                for j in range(i + 1, 3):
                    n = min(len(xs[i]), len(xs[j]))
                    self.assertLess(abs(float(np.corrcoef(xs[i][:n], xs[j][:n])[0, 1])), 0.5)
            self.assertEqual(len({len(x) for x in xs}), 3 if k != "x" else 3)

    def test_bed_has_no_low_end_and_the_voice_band_is_not_louder_than_v6(self):
        v6, sr = read(SELF / "bgm_lazy_theme.wav")
        ref = {"low": band_db(v6, sr, 80, 300), "mid": band_db(v6, sr, 300, 1000), "hi": band_db(v6, sr, 1000, 4000)}
        for k in KEYS:
            x, sr = read(SELF / f"motif_{k}_bed.wav")
            self.assertLess(band_db(x, sr, 80, 300), ref["low"] - 30, k)
            self.assertLess(band_db(x, sr, 20, 150), -70, k)
            self.assertLessEqual(band_db(x, sr, 300, 1000), ref["mid"] + 0.5, k)
            self.assertLessEqual(band_db(x, sr, 1000, 4000), ref["hi"] - 0.5, k)
            self.assertLess(abs(float(x.mean())), 0.001)

    def test_stem_keeps_the_bass_and_the_melody_register(self):
        for k in KEYS:
            stem, sr = read(SELF / f"motif_{k}_melody.wav"); bed, _ = read(SELF / f"motif_{k}_bed.wav")
            self.assertGreater(band_db(stem, sr, 60, 250), band_db(bed, sr, 60, 250) + 25, k)     # 低音はステム側（しゃべり中は消える）
            self.assertGreater(band_db(stem, sr, 500, 1500), band_db(stem, sr, 60, 250) - 12, k)  # メロディの帯域がちゃんとある

    def test_generator_is_deterministic(self):
        for k in KEYS:
            sp = GEN.VARIANTS[k]
            a, b = GEN.build_bed(sp), GEN.build_bed(sp)
            self.assertTrue(np.array_equal(a, b), k)
            self.assertEqual(len(a), len(read(SELF / f"motif_{k}_bed.wav")[0]))
        a, b = GEN.build_sting(GEN.VARIANTS["m1"], "funny"), GEN.build_sting(GEN.VARIANTS["m1"], "funny")
        self.assertTrue(np.array_equal(a, b))

    def test_levels_json_and_safety_file_record_the_new_themes(self):
        lv = json.loads((SELF / "levels.json").read_text(encoding="utf-8"))
        ss = json.loads((SELF / "speech_safety.json").read_text(encoding="utf-8"))["beds"]
        for k, bpm in zip(KEYS, (100, 112, 84)):
            self.assertEqual(lv[f"motif_{k}"]["bpm"], bpm)
            self.assertEqual(lv[f"motif_{k}"]["bed_highpass_hz"], 280.0)
            self.assertIn("algieba", ss[f"motif_{k}_bed"])


class Profiles(unittest.TestCase):
    def test_default_stays_dandy_and_each_motif_profile_is_valid(self):
        self.assertEqual(validate_catalog(RAW, SFX), [])
        self.assertEqual(RAW["active_scene_profile"], "dandy")                          # D1 と M1〜M3 は聞き比べてから決める
        for k in KEYS:
            c = SfxCatalog.load(scene_profile=f"motif_{k}")
            self.assertEqual((c.scene_profile, c.scene_mode, c.scene_profile_error), (f"motif_{k}", True, ""))

    def test_beds_under_speech_are_only_the_motif_bed_and_music_in_gaps_is_gap_only(self):
        for k in KEYS:
            cat = SfxCatalog.load(scene_profile=f"motif_{k}"); sc = cat.scenes
            beds = {sc["open"]["bed"]} | {b for m in sc["moods"] + [sc["default"]] for b in m["bed"]}
            self.assertEqual(beds, {f"motif_{k}_bed"})
            e = cat.by_id[f"motif_{k}_bed"]
            self.assertEqual((e.speech, e.stem, e.reserved), ("safe", f"motif_{k}_melody", True))
            th = cat.by_id[f"motif_{k}_theme"]
            self.assertEqual((th.speech, th.lead, th.reserved, th.stem), ("gap_only", True, True, ""))
            gaps = {m["gap"] for m in sc["moods"] if m.get("gap")} | {sc["closing"]["gap"]}
            self.assertEqual(gaps, {f"motif_{k}_theme"})

    def test_all_stings_are_used_by_some_mood(self):
        for k in KEYS:
            sc = SfxCatalog.load(scene_profile=f"motif_{k}").scenes
            used = {j for m in sc["moods"] + [sc["default"]] for j in m["jingles"]} | {sc["open"]["jingle"], sc["closing"]["jingle"]}
            self.assertEqual(used, {f"jingle_motif_{k}"} | {f"sting_motif_{k}_{s}" for s in STINGS})
            moods = {m["mood"]: m["jingles"] for m in sc["moods"]}
            self.assertEqual(moods["funny"], [f"sting_motif_{k}_funny"])               # 笑い → funny
            self.assertEqual(moods["nostalgic"], [f"sting_motif_{k}_shimi"])           # しみじみ → shimi
            self.assertIn(f"sting_motif_{k}_bright", moods["upbeat"])                   # 明るい → bright

    def test_show_open_and_closing_follow_the_architecture(self):
        for k in KEYS:
            cat = SfxCatalog.load(scene_profile=f"motif_{k}")
            for sc in [parse_json_script(SCRIPT)] + [load_json_script(p) for p in REAL_SCRIPTS[:2]]:
                s, steps = run(sc, cat)
                evs = music_events(steps)
                seq = [(e["kind"], e.get("action"), e["sfx_id"], e.get("role")) for e in evs]
                self.assertEqual(seq[0], ("sfx", None, f"jingle_motif_{k}", "show_start"))
                self.assertEqual(seq[1], ("bgm", "start", f"motif_{k}_bed", "scene_bed"))
                self.assertTrue(evs[1]["stem_url"].endswith(f"motif_{k}_melody.wav"))
                self.assertEqual(seq[-1], ("sfx", None, f"jingle_motif_{k}", "closing"))
                self.assertEqual([x for x in seq if x[3] == "pre_closing"], [("bgm", "gap", f"motif_{k}_theme", "pre_closing")])
                for e in evs:
                    if e["kind"] == "bgm" and e.get("action") == "start":
                        self.assertEqual(e["sfx_id"], f"motif_{k}_bed")                # しゃべりの下は safe の下敷きだけ
                    if e["kind"] == "bgm" and e.get("speech") == "gap_only":
                        self.assertEqual(e.get("action"), "gap")                        # リード入りは声のないすき間だけ

    def test_validator_rejects_a_gap_only_theme_as_a_bed(self):
        d = copy.deepcopy(RAW)
        d["scene_profiles"]["motif_m1"]["moods"][0]["bed"].append("motif_m1_theme")
        self.assertTrue(any("gap_only" in x for x in validate_catalog(d, SFX)))

    def test_single_theme_env_still_works_for_each_candidate(self):
        old = os.environ.get("TEATENDER_THEME")
        try:
            for k in KEYS:
                os.environ["TEATENDER_THEME"] = f"motif_{k}"
                c = SfxCatalog.load()
                self.assertFalse(c.scene_mode)
                self.assertEqual((c.themes[f"motif_{k}"]["bed"], c.themes[f"motif_{k}"]["jingle"]), (f"motif_{k}_bed", f"jingle_motif_{k}"))
        finally:
            if old is None:
                os.environ.pop("TEATENDER_THEME", None)
            else:
                os.environ["TEATENDER_THEME"] = old


@unittest.skipUnless((ROOT / "demo").is_dir(), "demo/ は試す版（teatender-play）に持ち込まない")
class Masking(unittest.TestCase):
    """Algieba のサンプルと重ねたときの 声÷音楽 (dB)。D1 と同じ測り方で、D1 より悪くならないことを確かめる。"""
    @classmethod
    def setUpClass(cls):
        cls.dm = load_module("dandy_metrics_t2", ROOT / "demo" / "dandy_metrics.py")

    def test_bed_only_matches_or_beats_d1_in_both_bands(self):
        d1 = self.dm.measure(SELF / "dandy_a_bed.wav", "ja")
        for k in KEYS:
            m = self.dm.measure(SELF / f"motif_{k}_bed.wav", "ja")
            self.assertGreater(m["ダッキングなし"]["80-300Hz"], 40.0, k)
            self.assertGreater(m["ダッキングなし"]["1-4kHz"], d1["ダッキングなし"]["1-4kHz"] - 1.5, k)
            self.assertGreater(m["ダッキング新(+HP240)"]["1-4kHz"], 30.0, k)

    def test_with_the_stem_leak_included_the_speech_band_is_not_worse_than_d1(self):
        d1 = self.dm.measure_with_stem(SELF / "dandy_a_bed.wav", SELF / "dandy_a_melody.wav", "ja", "new", n_offsets=6)
        for k in KEYS:
            m = self.dm.measure_with_stem(SELF / f"motif_{k}_bed.wav", SELF / f"motif_{k}_melody.wav", "ja", "new", n_offsets=6)
            self.assertGreaterEqual(m["1-4kHz"]["平均"], d1["1-4kHz"]["平均"] - 0.5, (k, m, d1))
            self.assertGreaterEqual(m["1-4kHz"]["最悪"], d1["1-4kHz"]["最悪"] - 1.0, (k, m, d1))
            self.assertGreater(m["80-300Hz"]["平均"], 33.0, k)
            self.assertGreater(m["80-300Hz"]["最悪"], 28.0, k)


class Deliverables(unittest.TestCase):
    @unittest.skipUnless((ROOT / "demo").is_dir(), "demo/ は試す版（teatender-play）に持ち込まない")
    def test_demo_files_and_doc_exist(self):
        for n in ("motif_compare.m4a", "motif_stings.m4a", "motif_with_voice_ja.m4a", "motif_with_voice_en.m4a", "motif_masking_metrics.json"):
            self.assertGreater((ROOT / "demo" / n).stat().st_size, 3000, n)
        doc = (ROOT / "docs" / "motif_design.md").read_text(encoding="utf-8")
        for w in ("M1", "M2", "M3", "2026-12-14", "https://soundout.com/learn/what-is-a-sonic-logo", "https://www.insideradio.com/"):
            self.assertIn(w, doc)

    def test_app_js_is_unchanged_by_this_work(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for w in ("DUCK_HP_HZ = 240", "DUCK_LP_HZ = 900"):
            self.assertIn(w, js)


if __name__ == "__main__":
    unittest.main()
