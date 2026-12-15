#!/usr/bin/env python3
"""teatender「ソニックロゴ」案 M1 / M2 / M3（1つの決めのモチーフから、テーマ・ジングル・場面転換・しゃべり用の下敷きまでを作る）。完全オリジナル（既存曲の引用・模倣・分析なし）。numpy + wave のみ、乱数の種は固定。
過去版（v1〜v6・A/B/C・D1/D2）は変えず、新しいファイルを足すだけ。

考え方（調べもの：docs/motif_design.md）
  * 決めのモチーフ（コール）は 4〜5 音・1小節（約2秒）。音域はせまく（1オクターブ＋α）、跳躍は「ここぞ」の1回。必ず安定した音に着地する（返事＝アンサー）。
  * モチーフのリズムを下敷きのコードのスタブ（ウクレレ）にも写す＝メロディが鳴っていなくても「あのリズム」が下で息をしている。しゃべり中に鳴る下敷きにメロディの音そのものは入れない。
  * 同じモチーフを、テーマ（8小節・コールを3〜4回）／ジングル（コール＋着地）／場面転換 bright・funny・shimi の3種／締め、に使い回す。
  * 声（基音100Hz前後・低い男性）より十分上（D5〜、587Hz〜）に置く。下敷きは低音なし＋280Hzハイパス（D1/D2 と同じ作り）。メロディ・ベース・キックはステム側（しゃべり中は消える）。
M1「ティー・テン・ダー」  Gメジャー・100BPM・軽いシャッフル・カズー風リード＋アコギ。4度の跳ね上がり D-G-B-E（2連続の4度＋最後に6度）、アンサーは階段で降りてGに着地
M2「ポ・ポ・ポーン」      Fメジャー・112BPM・軽いボサ風・口笛風リード。同じ音 C-C-C を3回ノックして、1拍前のり（アンティシペーション）で高いラ（6度上）へ跳ぶ。コードが変わってもコールの音は変えない
M3「しみじみ・ひとやすみ」 Dメジャー・84BPM・ゆったりしたシャッフル・エレピ＋ナイロン弦風。A-D-C♯-A（4度上がって、すとんと降りる）、7小節目で借用和音 Gm6 の♭6→5 のため息
実行: python3 gen_theme_motif.py"""
import json
import numpy as np

import gen_lazy_theme as g
import gen_theme_variants as gv
import gen_theme_dandy as d

SR, OUT = g.SR, g.OUT
SEED0 = 20261217
STEM_RMS_DB = -24.0
JINGLE_RMS_DB = -20.0
NAMES = {0: "C", 1: "C♯", 2: "D", 3: "E♭", 4: "E", 5: "F", 6: "F♯", 7: "G", 8: "A♭", 9: "A", 10: "B♭", 11: "B"}


def nn(m):
    return f"{NAMES[m % 12]}{m // 12 - 1}"


# コードの辞書：名前 -> (ベースの根音MIDI, ウクレレのボイシング, 構成音のピッチクラス（宣言したテンションを含む）)
LIB = {
    "G6": (43, [55, 59, 62, 64], {7, 11, 2, 4}), "Em7": (40, [52, 55, 59, 62], {4, 7, 11, 2}), "Am6": (45, [57, 60, 64, 66], {9, 0, 4, 6}),
    "D7": (38, [50, 54, 57, 60], {2, 6, 9, 0}), "Cmaj7": (36, [52, 55, 59, 60], {0, 4, 7, 11}), "Am7": (45, [52, 55, 57, 60], {9, 0, 4, 7}),
    "Cm6": (36, [51, 55, 57, 60], {0, 3, 7, 9}),
    "A7": (45, [52, 55, 57, 61], {9, 1, 4, 7}), "Dm7": (38, [50, 53, 57, 60], {2, 5, 9, 0, 4}), "G7": (43, [53, 55, 59, 62], {7, 11, 2, 5, 4}),
    "Fmaj7": (41, [53, 57, 60, 64], {5, 9, 0, 4}), "Gm7": (43, [55, 58, 62, 65], {7, 10, 2, 5, 9}), "C7": (36, [52, 55, 58, 60], {0, 4, 7, 10, 9}),
    "F6": (41, [53, 57, 60, 62], {5, 9, 0, 2}), "Bbm6": (46, [53, 55, 58, 61], {10, 1, 5, 7}),
    "Dmaj7": (38, [54, 57, 61, 62], {2, 6, 9, 1}), "Bm7": (47, [54, 57, 59, 62], {11, 2, 6, 9}), "F#m7": (42, [54, 57, 61, 64], {6, 9, 1, 4}),
    "Gmaj7": (43, [55, 59, 62, 66], {7, 11, 2, 6}), "Gm6": (43, [55, 58, 62, 64], {7, 10, 2, 4}), "D6": (38, [54, 57, 59, 62], {2, 6, 9, 11, 4}),
}
for _n, (_r, _v, _p) in LIB.items():
    gv.V["m:" + _n] = _v; gv.ROOT["m:" + _n] = _r


def cn(name):
    return "m:" + name


# lead: (小節, 拍, 長さ拍, MIDI, しゃくり元, ずり下げ先, 強さ)
M1_LEAD = [
    (0, 0.0, 1.0, 74, None, None, 1.0), (0, 1.0, .5, 79, None, None, 1.0), (0, 1.5, .5, 83, None, None, 1.0), (0, 2.5, 1.5, 88, 85, None, 1.15),
    (1, .5, .5, 86, None, None, .95), (1, 1.0, .5, 83, None, None, .95), (1, 1.5, .5, 81, None, None, .95), (1, 2.0, 1.5, 79, None, None, .95),
    (2, 0.0, 1.0, 76, None, None, 1.0), (2, 1.0, .5, 81, None, None, 1.0), (2, 1.5, .5, 84, None, None, 1.0), (2, 2.5, 1.5, 90, 87, None, 1.2),
    (3, .5, .5, 88, None, None, .95), (3, 1.0, .5, 84, None, None, .95), (3, 1.5, .5, 83, None, None, .95), (3, 2.0, 1.5, 81, None, None, .95),
    (4, 0.0, 1.0, 74, None, None, 1.0), (4, 1.0, .5, 79, None, None, 1.0), (4, 1.5, .5, 83, None, None, 1.0), (4, 2.5, 1.5, 88, 85, None, 1.15),
    (5, .5, .5, 83, None, None, 1.0), (5, 1.0, .5, 86, None, None, 1.0), (5, 1.5, .5, 88, None, None, 1.05), (5, 2.0, 1.5, 91, 88, None, 1.2),
    (6, .5, .5, 84, None, None, .95), (6, 1.0, .5, 81, None, None, .95), (6, 1.5, .5, 76, None, None, .95), (6, 2.5, .5, 78, None, None, .95), (6, 3.0, .5, 81, None, None, .95), (6, 3.5, .5, 84, None, None, .95),
    (7, .5, .5, 83, None, None, .95), (7, 1.0, .5, 81, None, None, .95), (7, 1.5, 2.0, 79, None, None, .95),
]
M2_LEAD = [
    (0, .5, .5, 72, None, None, 1.0), (0, 1.0, .5, 72, None, None, 1.0), (0, 1.5, .5, 72, None, None, 1.0), (0, 3.5, 2.0, 81, 78, None, 1.2),
    (1, 2.0, .5, 81, None, None, .95), (1, 2.5, .5, 78, None, None, .95), (1, 3.0, .5, 74, None, None, .95),
    (2, .5, .5, 72, None, None, 1.0), (2, 1.0, .5, 72, None, None, 1.0), (2, 1.5, .5, 72, None, None, 1.0), (2, 3.5, 2.0, 81, 78, None, 1.2),
    (3, 2.0, .5, 76, None, None, .95), (3, 2.5, .5, 79, None, None, .95), (3, 3.0, .5, 77, None, None, .95),
    (4, .5, .5, 72, None, None, 1.0), (4, 1.0, .5, 72, None, None, 1.0), (4, 1.5, .5, 72, None, None, 1.0), (4, 3.5, 2.0, 81, 78, None, 1.2),
    (5, 2.0, .5, 84, None, None, 1.0), (5, 2.5, .5, 81, None, None, 1.0), (5, 3.0, .5, 79, None, None, 1.0),
    (6, .5, .5, 72, None, None, 1.0), (6, 1.0, .5, 72, None, None, 1.0), (6, 1.5, .5, 72, None, None, 1.0), (6, 3.5, 2.0, 81, 78, None, 1.2),
    (7, 2.0, .5, 81, None, None, .95), (7, 2.5, .5, 79, None, None, .95), (7, 3.0, 1.0, 77, None, None, 1.0),
]
M3_LEAD = [
    (0, .5, .5, 81, None, None, 1.0), (0, 1.0, 1.5, 86, None, None, 1.1), (0, 2.5, .5, 85, None, None, 1.0), (0, 3.0, 1.0, 81, None, None, 1.0),
    (1, .5, .5, 83, None, None, .95), (1, 1.0, .5, 81, None, None, .95), (1, 1.5, 1.5, 78, None, None, .95),
    (2, .5, .5, 83, None, None, 1.0), (2, 1.0, 1.5, 88, None, None, 1.15), (2, 2.5, .5, 86, None, None, 1.0), (2, 3.0, 1.0, 83, None, None, 1.0),
    (3, .5, .5, 85, None, None, .95), (3, 1.0, .5, 81, None, None, .95), (3, 1.5, 1.5, 76, None, None, .95),
    (4, .5, .5, 81, None, None, 1.0), (4, 1.0, 1.5, 86, None, None, 1.1), (4, 2.5, .5, 85, None, None, 1.0), (4, 3.0, 1.0, 81, None, None, 1.0),
    (5, .5, .5, 81, None, None, 1.0), (5, 1.0, .5, 85, None, None, 1.0), (5, 1.5, 1.5, 88, 85, None, 1.15),
    (6, .5, .5, 83, None, None, .95), (6, 1.0, .5, 86, None, None, .95), (6, 2.0, 1.5, 82, None, None, 1.0), (6, 3.5, .5, 81, None, None, .9),
    (7, .5, .5, 86, None, None, .95), (7, 1.0, 2.5, 81, 83, None, .95),
]

# コンピングのパターン（下敷きのウクレレ。モチーフのリズムを写す）：(拍オフセット, 強さ, アップ?, ミュート?, 長さ拍)
VARIANTS = {
    "m1": dict(title="ティー・テン・ダー", key="Gメジャー", bpm=100, swing=.60, inst="horn", seed=SEED0 + 1, stem_dip=-6.0, stem_rms=-26.0, lead=M1_LEAD,
               chords=[(0, 0, 4, "G6"), (1, 0, 4, "Em7"), (2, 0, 4, "Am6"), (3, 0, 4, "D7"), (4, 0, 4, "G6"), (5, 0, 4, "Cmaj7"), (6, 0, 2, "Am7"), (6, 2, 2, "D7"), (7, 0, 4, "G6")],
               comp=[(0, .9, False, False, .6), (1.0, .45, True, True, .2), (1.5, .4, False, True, .25), (2.5, .65, False, False, .5)],
               pad=[(0, .8, 2.2), (2.5, .5, 1.2)],
               bass4=[(0, 1.5, 0, .95), (2, 1.0, 7, .75), (3.5, .4, "app", .6)], bass2=[(0, 1.6, 0, .9), (1.5, .4, 7, .6)],
               kicks=[0, 2], snaps=[1, 3], rims=[],
               tag=[(4.0, 1.5, 79)], stab="G6", resolve=79, iv="Cm6", b6=87, five=86,
               why="ティー・テン・ダー＝「短い・短い・ターン」の言葉のリズム。4度ずつ跳ね上がる（D→G→B→E）ので口ずさみやすく、アンサーは階段で降りてくる"),
    "m2": dict(title="ポ・ポ・ポーン", key="Fメジャー", bpm=112, swing=.55, inst="whistle", seed=SEED0 + 2, stem_dip=-2.0, stem_rms=-25.0, lead=M2_LEAD,
               chords=[(0, 0, 4, "Fmaj7"), (1, 0, 4, "D7"), (2, 0, 4, "Gm7"), (3, 0, 4, "C7"), (4, 0, 4, "Fmaj7"), (5, 0, 2, "Am7"), (5, 2, 2, "D7"), (6, 0, 2, "Gm7"), (6, 2, 2, "C7"), (7, 0, 4, "F6")],
               comp=[(0.5, .55, False, True, .2), (1.0, .45, True, True, .2), (1.5, .5, False, True, .25), (3.5, .7, False, False, .5)],
               pad=[(0, .6, 1.6), (3.5, .5, 1.2)],
               bass4=[(0, 1.2, 0, .9), (1.5, .5, 7, .65), (2.5, 1.0, 0, .8)], bass2=[(0, 1.0, 0, .85), (1.5, .4, 7, .55)],
               kicks=[0, 2.5], snaps=[], rims=[1.5, 3.0],
               tag=[(5.5, .5, 79), (6.0, 2.0, 77)], stab="F6", resolve=77, iv="Bbm6", b6=73, five=72,
               why="同じ高さの音を3回ノックしてから、1拍前のりで6度ぽーんと跳ぶ。コードが変わってもコールの音は変えない（下のコードだけ動く）ので、繰り返しが耳に残る"),
    "m3": dict(title="しみじみ・ひとやすみ", key="Dメジャー", bpm=84, swing=.60, inst="ep", seed=SEED0 + 3, stem_dip=-8.0, stem_rms=-27.0, lead=M3_LEAD,
               chords=[(0, 0, 4, "Dmaj7"), (1, 0, 4, "Bm7"), (2, 0, 4, "Em7"), (3, 0, 4, "A7"), (4, 0, 4, "Dmaj7"), (5, 0, 4, "F#m7"), (6, 0, 2, "Gmaj7"), (6, 2, 2, "Gm6"), (7, 0, 4, "D6")],
               comp=[(0, .8, False, False, .8), (1.0, .5, False, True, .3), (2.5, .45, True, True, .2), (3.0, .55, False, False, .5)],
               pad=[(0, .8, 3.0), (2.5, .5, 1.2)],
               bass4=[(0, 2.0, 0, .9), (2.5, 1.0, 7, .7), (3.5, .4, "app", .55)], bass2=[(0, 1.8, 0, .85)],
               kicks=[0, 2.5], snaps=[3], rims=[],
               tag=[(4.0, 2.0, 86)], stab="D6", resolve=86, iv="Gm6", b6=82, five=81,
               why="4度上がってから、すとんと降りる（A→D→C♯→A）ため息のような形。7小節目で借りてきた和音 Gm6 の♭6→5（B♭→A）が「しみじみ」の味つけ"),
}


def check_melody(sp):
    """強拍・長い音がコードの構成音（宣言したテンション込み）か。外れた音は表にして返す（耳の代わりの機械チェック）。"""
    out = []; ch = {}
    for bar, beat, L, name in sp["chords"]:
        for b in range(int(beat), int(beat + L)):
            ch[(bar, b)] = name
    for bar, beat, dd, m, sc, fa, v in sp["lead"]:
        name = ch[(bar, int(beat))]
        strong = dd >= 1.0 or beat in (0, 2.0)
        if strong and (m % 12) not in LIB[name][2]:
            out.append((bar, beat, m, name))
    return out


def call_notes(sp):
    return [n for n in sp["lead"] if n[0] == 0]


def call_intervals(sp):
    c = call_notes(sp)
    return [b[3] - a[3] for a, b in zip(c, c[1:])]


# ---------------------------------------------------------------- 楽器
def whistle(dur, m, scoop, fall, vel=1.0):
    """口笛風：2本のほんの少しずれた正弦波＋かすかな倍音、遅れて入るビブラート。ノイズなし。"""
    n = int((dur + 0.15) * SR); t = np.arange(n) / SR
    f = np.full(n, g.midi(m) * g.cents(4, 8))
    f = f * ((g.midi(scoop) / g.midi(m)) ** (1 - np.clip(t / 0.08, 0, 1)) if scoop is not None else (1 - 0.02 * np.exp(-t / 0.04)))
    if fall is not None:
        f = f * (g.midi(fall) / g.midi(m)) ** (np.clip((t - dur * 0.4) / (dur * 0.6), 0, 1) ** 1.5)
    f = f * (1 + 0.006 * np.clip((t - 0.2) / 0.25, 0, 1) * np.sin(2 * np.pi * 5.8 * t))
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = 0.55 * np.sin(ph) + 0.55 * np.sin(ph * 1.0017 + 0.4) + 0.07 * np.sin(2 * ph) + 0.02 * np.sin(3 * ph)
    return vel * g.lowpass(y, 3600, 2) * g.adsr(n, 0.03, 0.15, 0.85, 0.09, dur)


_CAL = {}


def _cal(kind):
    """楽器ごとの音量をカズー風リードにそろえる（RMS）。"""
    if kind not in _CAL:
        ref = g.rms_db(gv.horn(.6, 79, None, None, 1.0)[: int(.6 * SR)])
        sig = (whistle(.6, 79, None, None, 1.0) if kind == "whistle" else d.ep(g.midi(79), .6, 1.0))[: int(.6 * SR)]
        _CAL[kind] = 10 ** ((ref - g.rms_db(sig)) / 20)
    return _CAL[kind]


def lead_sig(inst, dur, m, scoop=None, fall=None, vel=1.0):
    if inst == "horn":
        return gv.horn(dur, m, scoop, fall, vel)
    if inst == "whistle":
        return _cal("whistle") * whistle(dur, m, scoop, fall, vel)
    if inst == "ep":                                         # エレピ＋ごく軽いカズー風（アタックにだけ声っぽさ）
        e = _cal("ep") * d.ep(g.midi(m) * g.cents(3, 6), dur, vel); h = 0.35 * gv.horn(dur, m, scoop, fall, vel)
        out = np.zeros(max(len(e), len(h))); out[:len(e)] += e; out[:len(h)] += h
        return out
    raise ValueError(inst)


def lead_layer(sp):
    ld = np.zeros(g.N)
    for bar, beat, dd, m, sc, fa, vel in sp["lead"]:
        gv.add(ld, lead_sig(sp["inst"], dd * g.BEAT, m, sc, fa, vel), gv.T(bar, beat) + g.LAZY * 1.6 + g.jit(0.01, 0.02))
    return ld


# ---------------------------------------------------------------- しゃべりの下敷き（低音なし・280Hzハイパス・モチーフのリズムをコードのスタブに写す）
def build_bed(sp):
    gv.set_tempo(sp["bpm"], sp["swing"], sp["seed"])
    uk, pad = np.zeros(g.N), np.zeros(g.N)
    for bar, beat, length, name in sp["chords"]:
        V = [n + 12 for n in LIB[name][1]]
        for off, v, up, mu, dd in sp["comp"]:
            if off < length:
                gv.add(uk, g.strum(V, dd * g.BEAT, g.vjit(v, .1), up, mu, attack=0.012), gv.T(bar, beat + off) + g.LAZY + g.jit(.005, .012))
        for off, v, dd in sp["pad"]:
            if off < length:
                for k, m in enumerate(V[1:]):
                    gv.add(pad, d.ep(g.midi(m) * g.cents(3, 6), min(dd, length - off + .5) * g.BEAT, g.vjit(v * (1 - .08 * k), .08)), gv.T(bar, beat + off) + g.LAZY + .004 * k)
    x = 3.3 * g.lowpass(uk, 3600, 3) + 1.5 * g.lowpass(pad, 2400, 2)
    x = g.room(x, 0.45, 0.16)
    x = x * 10 ** ((-16 - g.rms_db(x)) / 20)
    x = np.tanh(1.1 * x) / 1.1
    x = g.lowpass(x, 4500, 2); x = g.leveler(x); x = g.tape(x)
    x = g.speech_dip(x, -6.5)
    x = g.highpass(x, d.HP_HZ, 2)
    return d.normalize_mid(x)


# ---------------------------------------------------------------- ステム（メロディ・低音・パンチ。しゃべっている間は鳴らない）
def build_stem(sp):
    gv.set_tempo(sp["bpm"], sp["swing"], sp["seed"] + 100)
    ld = lead_layer(sp)
    gd = gv.gtr_double(sp, .85)
    bs, dr, uk = np.zeros(g.N), np.zeros(g.N), np.zeros(g.N)
    ch = sp["chords"]
    for i, (bar, beat, length, name) in enumerate(ch):
        nxt = LIB[ch[(i + 1) % len(ch)][3]][0] + 12
        r = LIB[name][0] + 12
        for off, dd, which, v in (sp["bass4"] if length == 4 else sp["bass2"]):
            m = nxt - 1 if which == "app" else r + which
            gv.add(bs, g.bass(g.midi(m) * g.cents(4, 8), dd * g.BEAT, g.vjit(v, .1)), gv.T(bar, beat + off) + .008)
        for off, v, up, mu, dd in sp["comp"]:
            if off < length:
                gv.uke(uk, cn(name), bar, beat + off, g.vjit(v * .9, .1), up, mu, dd)
    for bar in range(8):
        for b in sp["kicks"]:
            gv.add(dr, g.kick(g.vjit(.7, .08)), gv.T(bar, b) + g.jit(.004, .01) + (bar * 4) * 0)
        for b in sp["snaps"]:
            gv.add(dr, g.snap(g.vjit(.7, .08)), gv.T(bar, b) + g.LAZY + g.jit(.004, .01))
        for b in sp["rims"]:
            gv.add(dr, g.rim(g.vjit(.45, .1)), gv.T(bar, b) + g.LAZY + g.jit(.004, .01))
    x = 1.0 * ld + gv.W["gd"] * g.lowpass(gd, 4500) + 2.6 * g.lowpass(uk, 6000) + 0.55 * g.lowpass(bs, 2500) + 0.5 * dr
    x = g.room(x, 0.35, 0.12); x = g.tape(x); x = g.lowpass(x, 6000, 2); x = g.highpass(x, 60)
    return gv.normalize(g.speech_dip(x, sp.get("stem_dip", 0.0)), sp.get("stem_rms", STEM_RMS_DB), active=True)


def build_theme(bed, stem):
    """フルのテーマ（gap_only）＝下敷き＋ステムを1本にしたもの。しゃべりの下には流さない。"""
    x = bed + stem
    if np.abs(x).max() > g.PEAK_MAX:
        x = x * (g.PEAK_MAX / np.abs(x).max())
    return x


# ---------------------------------------------------------------- ジングル／場面転換（1つのモチーフの使い回し）
def _canvas(sec):
    return np.zeros(int(sec * SR))


def _put(buf, sig, at):
    i = int(round(at * SR)); k = min(len(sig), len(buf) - i)
    if i >= 0 and k > 0:
        buf[i:i + k] += sig[:k]


def _finish(buf, end, rms_db=JINGLE_RMS_DB, fade=0.3):
    x = g.room(buf, 0.3, 0.10); x = g.lowpass(x, 6000, 2); x = g.highpass(x, 60)
    x = x[: int(end * SR)].copy()
    f = int(fade * SR); x[-f:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, f)))
    x[: int(.005 * SR)] *= np.linspace(0, 1, int(.005 * SR))
    x *= 10 ** ((rms_db - g.rms_db(x)) / 20)
    if np.abs(x).max() > g.PEAK_MAX:
        x *= g.PEAK_MAX / np.abs(x).max()
    return x


def _melody(buf, sp, notes, inst, gtr_w=3.2, at0=0.0):
    for beat, dd, m, sc, fa, v in notes:
        at = gv.T(0, beat) + g.LAZY * 1.6 + at0
        _put(buf, lead_sig(inst, dd * g.BEAT, m, sc, fa, v), at)
        _put(buf, gtr_w * gv.gtr(m - 12, min(dd * g.BEAT, 1.3), .85 * min(v, 1.2)), at)


def _comp(buf, sp, name, upto, w=3.0, scale=1.0):
    V = [n + 12 for n in LIB[name][1]]
    for off, v, up, mu, dd in sp["comp"]:
        if off < upto:
            _put(buf, w * g.strum(V, dd * g.BEAT, v * scale, up, mu, attack=0.004), gv.T(0, off) + g.LAZY)


def _stab(buf, sp, name, beat, vel=1.0, bass_v=1.0, kick=True):
    V = LIB[name][1]; at = gv.T(0, beat)
    _put(buf, g.strum(V, .8 * g.BEAT, vel * .65, False, False, attack=0.004), at)
    _put(buf, 2.0 * gv.body(g.strum([V[0] - 12] + V, .8 * g.BEAT, vel * 1.1, False, False, attack=0.004)), at + g.LAZY)
    _put(buf, 0.55 * g.lowpass(g.bass(g.midi(LIB[name][0] + 12), 1.2 * g.BEAT, bass_v), 2500), at + .008)
    if kick:
        _put(buf, g.kick(1.0), at)


def _call(sp, clip=None):
    out = []
    for bar, beat, dd, m, sc, fa, v in call_notes(sp):
        out.append((beat, min(dd, clip) if clip and beat >= 2 else dd, m, sc, fa, v))
    return out


def build_jingle(sp):
    """ソニックロゴ：コール（モチーフ）＋着地（アンサーの最後の音）＋決めの和音。"""
    gv.set_tempo(sp["bpm"], sp["swing"], sp["seed"] + 200)
    buf = _canvas(6.5)
    tag = [(b, dd, m, None, None, 1.1) for b, dd, m in sp["tag"]]
    _melody(buf, sp, _call(sp) + tag, sp["inst"])
    first = sp["chords"][0][3]; stab_at = sp["tag"][-1][0]
    _comp(buf, sp, first, stab_at)
    _put(buf, 0.55 * g.lowpass(g.bass(g.midi(LIB[first][0] + 12), 1.4 * g.BEAT, .9), 2500), gv.T(0, 0) + .008)
    _stab(buf, sp, sp["stab"], stab_at, 1.3)
    last = max(b + dd for b, dd, *_ in tag)
    return _finish(buf, min(4.9, gv.T(0, last) + 1.0))


def build_sting(sp, kind):
    """場面転換：同じモチーフの3種。bright＝速く・明るく／funny＝スタッカート＋ずっこけ／shimi＝ゆっくり・借用和音のため息。"""
    bpm, sw, seed = sp["bpm"], sp["swing"], sp["seed"] + {"bright": 300, "funny": 400, "shimi": 500}[kind]
    buf = _canvas(7.0)
    if kind == "bright":
        gv.set_tempo(bpm * 1.18, sw, seed)
        call = _call(sp, clip=.75); end = max(b + dd for b, dd, *_ in call)
        _melody(buf, sp, call + [(end, 1.5, sp["resolve"], None, None, 1.15)], sp["inst"], 3.4)
        _comp(buf, sp, sp["chords"][0][3], end, 3.2, 1.15)
        _stab(buf, sp, sp["stab"], end, 1.35)
        V = [n + 24 for n in LIB[sp["stab"]][1]]
        _put(buf, 1.6 * g.strum(V, .5 * g.BEAT, .6, True, False, attack=0.003), gv.T(0, end) + .06)
        return _finish(buf, min(3.4, gv.T(0, end + 1.5) + .7), fade=.35)
    if kind == "funny":
        gv.set_tempo(bpm, .72, seed)
        notes = []
        call = _call(sp); last = call[-1]
        for b, dd, m, sc, fa, v in call[:-1]:
            notes.append((b, min(dd, .28), m, None, None, v))
        b, dd, m, sc, fa, v = last
        notes.append((b, .9, m, None, m - 12, 1.2))                           # ずっこけ：最後の音がびよーんと下がる
        end = b + 1.2
        _melody(buf, sp, notes, "horn", 3.0)
        _comp(buf, sp, sp["chords"][0][3], 4.0, 2.4, .9)
        root = LIB[sp["stab"]][0] + 12
        for k, off in enumerate((0.0, .5, 1.1)):                              # ぽん・ぽん・ぼよん（低いプルッ）
            _put(buf, 3.0 * gv.gtr(root + (0 if k < 2 else -5), .35 * g.BEAT, 1.0), gv.T(0, end + off) + g.LAZY)
        _put(buf, g.kick(.8), gv.T(0, end + 1.1))
        _put(buf, 2.4 * g.strum([n + 12 for n in LIB[sp["stab"]][1]], .2 * g.BEAT, .8, False, True, attack=0.003), gv.T(0, end + 1.6))
        return _finish(buf, min(3.6, gv.T(0, end + 2.4) + .5), fade=.3)
    if kind == "shimi":
        gv.set_tempo(bpm * .9, .55, seed)
        call = _call(sp, clip=1.0); end = max(b + dd for b, dd, *_ in call)
        _melody(buf, sp, [(b, dd, m, sc, fa, v * .9) for b, dd, m, sc, fa, v in call], "ep", 2.2)
        V0 = [n + 12 for n in LIB[sp["chords"][0][3]][1]]
        _put(buf, 3.0 * g.strum(V0, 1.4 * g.BEAT, .6, False, False, attack=0.015), gv.T(0, 0) + g.LAZY)
        for k, m in enumerate(V0[1:]):
            _put(buf, 1.2 * d.ep(g.midi(m), 3.0 * g.BEAT, .55), gv.T(0, 0) + .004 * k)
        iv = [n + 12 for n in LIB[sp["iv"]][1]]; fin = [n + 12 for n in LIB[sp["stab"]][1]]
        _melody(buf, sp, [(end, .8, sp["b6"], None, None, .9), (end + .8, 2.2, sp["five"], None, None, .85)], "ep", 2.2)
        _put(buf, 3.0 * g.strum(iv, 1.0 * g.BEAT, .55, False, False, attack=0.015), gv.T(0, end))
        for k, m in enumerate(iv[1:]):
            _put(buf, 1.2 * d.ep(g.midi(m), .9 * g.BEAT, .5), gv.T(0, end) + .004 * k)
        _put(buf, 3.0 * g.strum(fin, 2.0 * g.BEAT, .6, False, False, attack=0.015), gv.T(0, end + .8))
        for k, m in enumerate(fin[1:]):
            _put(buf, 1.2 * d.ep(g.midi(m), 2.0 * g.BEAT, .55), gv.T(0, end + .8) + .004 * k)
        return _finish(buf, min(4.9, gv.T(0, end + 3.0) + .6), fade=.9)
    raise ValueError(kind)


def main():
    lv = OUT / "levels.json"
    data = json.loads(lv.read_text(encoding="utf-8")) if lv.exists() else {}
    for key, sp in VARIANTS.items():
        bad = check_melody(sp)
        bed, stem = build_bed(sp), build_stem(sp)
        theme = build_theme(bed, stem)
        gv.write(f"motif_{key}_bed.wav", bed); gv.write(f"motif_{key}_melody.wav", stem); gv.write(f"motif_{key}_theme.wav", theme)
        jin = build_jingle(sp); gv.write(f"jingle_motif_{key}.wav", jin)
        st = {k: build_sting(sp, k) for k in ("bright", "funny", "shimi")}
        for k, x in st.items():
            gv.write(f"sting_motif_{key}_{k}.wav", x)
        act = np.abs(stem) > 0.02 * np.abs(stem).max()
        data[f"motif_{key}"] = {"title": sp["title"], "bpm": sp["bpm"], "bars": 8, "sec": round(len(bed) / SR, 3), "bed_highpass_hz": d.HP_HZ,
                                "bed_rms_db": round(float(g.rms_db(bed)), 1), "stem_rms_db_when_playing": round(float(g.rms_db(stem[act])), 1),
                                "jingle_sec": round(len(jin) / SR, 2), "sting_sec": {k: round(len(x) / SR, 2) for k, x in st.items()},
                                "loop_seam_jump": [float(round(abs(bed[0] - bed[-1]), 5)), float(round(abs(stem[0] - stem[-1]), 5))],
                                "call": [nn(n[3]) for n in call_notes(sp)], "call_intervals": call_intervals(sp),
                                "melody_non_chord_tones_on_strong_beats": [list(b) for b in bad]}
        print(key, json.dumps(data[f"motif_{key}"], ensure_ascii=False))
    lv.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
