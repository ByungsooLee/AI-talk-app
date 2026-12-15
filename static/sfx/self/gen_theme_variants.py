#!/usr/bin/env python3
"""テーマのバリエーション A / B / C（比べて選ぶ用）。完全オリジナル（既存曲の引用・模倣・分析なし）。numpy + wave のみ、乱数の種は固定。

それぞれ ベッド（下敷き）＋メロディのステム＋ジングル の3ファイル：
  theme_X_bed.wav / theme_X_melody.wav（同じ長さ・同期）/ jingle_X.wav
  * ベッドは v6 と同じ「しゃべりの邪魔をしない」作り（メロディなし・やさしい撥弦と丸いベース・1〜4kHz を -5dB）。テンポだけ各案に合わせる。
  * インパクトの要素（パンチのあるベース、キック、指パッチン、ストップタイム、ブラス）はすべてステム側に置く
    ＝ AI がしゃべっている間は鳴らず、しゃべっていない間だけ重なる（アプリのゲート。static/app.js）。
  A「テンポ＋シンコペ」 112BPM・Gメジャー：食って入るシンコペのフック、はずむベース、キック＋指パッチンのバックビート
  B「決めフレーズ＋ブレイク」 104BPM・Dメジャー：頭の4音の決めフレーズ、全員が止まるストップタイム（4・8小節目）、6度の跳躍で山、強弱の差を大きく
  C「ボケとツッコミ」 92BPM・Cメジャー：カズーのボケ（上がって、ずり下がる）→ ブラスの「ブッ・ブッ」とスライドのツッコミ、間（ま）、最後にオチの一発
実行: python3 gen_theme_variants.py  （gen_lazy_theme.py の楽器・テープ・部屋鳴きを使う）
"""
import json
import wave
from pathlib import Path

import numpy as np

import gen_lazy_theme as g

SR, OUT, PEAK_MAX = g.SR, g.OUT, g.PEAK_MAX
SEED0 = 20261215


def set_tempo(bpm, swing, seed, bars=8):
    g.BPM, g.BEAT, g.BARS = bpm, 60.0 / bpm, bars
    g.LOOP = bars * 4 * g.BEAT
    g.N = int(round(g.LOOP * SR))
    g.SWING, g.LAZY = swing, 0.012
    g.RNG = np.random.default_rng(seed)


def T(bar, beat):
    """小節・拍（小数）→ 秒。x.5 の裏拍はスウィングの位置に置く。"""
    fl = int(np.floor(beat + 1e-9)); fr = beat - fl
    if abs(fr - 0.5) < 1e-6:
        fr = g.SWING
    return (bar * 4 + fl + fr) * g.BEAT


V = {  # ウクレレ風のボイシング
    "G": [55, 59, 62, 67], "Em7": [52, 55, 59, 62], "C": [52, 55, 60, 64], "D": [50, 54, 57, 62], "Bm": [54, 59, 62, 66],
    "A": [52, 57, 61, 64], "F": [53, 57, 60, 65], "G7": [53, 55, 59, 62], "Dm7": [50, 53, 57, 60], "Am7": [52, 55, 57, 60],
}
ROOT = {"G": 43, "Em7": 40, "C": 36, "D": 38, "Bm": 47, "A": 45, "F": 41, "G7": 43, "Dm7": 38, "Am7": 45}
NN = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"]


def nname(m):
    return f"{NN[m % 12]}{m // 12 - 1}"


# ---------------------------------------------------------------- 各案のデータ
# lead: (小節, 拍, 長さ拍, MIDI, しゃくり元, ずり下げ先, 強さ)  ※小節は0始まり、拍は0始まり（x.5 は裏拍）
A_LEAD = [
    (0, 0.5, .5, 74, None, None, 1), (0, 1.5, .5, 74, None, None, 1), (0, 2.5, .5, 71, None, None, 1), (0, 3.5, 1.5, 74, None, None, 1),
    (1, 1.5, .5, 71, None, None, 1), (1, 2.5, 1.0, 67, None, None, 1),
    (2, 0.5, .5, 69, None, None, 1), (2, 1.5, .5, 69, None, None, 1), (2, 2.5, .5, 72, None, None, 1), (2, 3.5, 1.5, 76, None, None, 1),
    (3, 1.5, .5, 74, None, None, 1), (3, 2.5, 1.0, 71, None, None, 1),
    (4, 0.5, .5, 74, None, None, 1), (4, 1.5, .5, 74, None, None, 1), (4, 2.5, .5, 71, None, None, 1), (4, 3.5, 1.5, 74, None, None, 1),
    (5, 1.5, .5, 71, None, None, 1), (5, 2.5, 1.0, 79, 74, None, 1.2),
    (6, 0.5, .5, 76, None, None, 1), (6, 1.5, .5, 74, None, None, 1), (6, 2.5, .5, 72, None, None, 1), (6, 3.5, .5, 71, None, None, 1),
    (7, 0.5, .5, 69, None, None, 1), (7, 1.5, .5, 69, None, None, 1), (7, 3.0, 1.0, 67, None, None, 1),
]
B_LEAD = [
    (0, 0, .5, 74, None, None, .75), (0, 0.5, .5, 74, None, None, .75), (0, 1.0, .5, 69, None, None, .75), (0, 2.0, 1.5, 71, None, None, .75),
    (1, 0, .5, 74, None, None, .75), (1, 0.5, .5, 74, None, None, .75), (1, 1.0, .5, 69, None, None, .75), (1, 2.0, 1.5, 69, None, None, .75),
    (2, 0, .5, 71, None, None, .85), (2, 0.5, .5, 71, None, None, .85), (2, 1.0, .5, 74, None, None, .85), (2, 2.0, 1.5, 76, None, None, .85),
    (3, 0, .5, 73, None, None, .9), (3, 0.5, .5, 73, None, None, .9), (3, 1.0, .5, 71, None, None, .9), (3, 2.0, .75, 69, None, None, 1.4),
    (4, 0, .5, 74, None, None, 1.0), (4, 0.5, .5, 74, None, None, 1.0), (4, 1.0, .5, 69, None, None, 1.0), (4, 2.0, 1.5, 71, None, None, 1.0),
    (5, 0, .5, 74, None, None, 1.1), (5, 0.5, .5, 74, None, None, 1.1), (5, 1.0, .5, 69, None, None, 1.1), (5, 2.0, 1.5, 78, 74, None, 1.3),
    (6, 0, .5, 76, None, None, .9), (6, 0.5, .5, 74, None, None, .9), (6, 1.0, .5, 71, None, None, .9), (6, 2.0, 1.5, 69, None, None, .9),
    (7, 0, .5, 73, None, None, .9), (7, 0.5, .5, 71, None, None, .9), (7, 1.0, .5, 69, None, None, .9), (7, 2.0, .75, 69, None, None, 1.4),
]
C_LEAD = [   # ボケ（カズー）
    (0, 0, .5, 72, None, None, 1), (0, 0.5, .5, 74, None, None, 1), (0, 1.0, .5, 76, None, None, 1), (0, 2.0, 1.5, 76, None, 71, 1),
    (2, 0, .5, 69, None, None, 1), (2, 0.5, .5, 72, None, None, 1), (2, 1.0, .5, 74, None, None, 1), (2, 2.0, 1.5, 77, None, 72, 1),
    (4, 0, .5, 72, None, None, 1), (4, 0.5, .5, 74, None, None, 1), (4, 1.0, .5, 76, None, None, 1), (4, 2.0, 1.5, 76, None, 71, 1),
    (6, 0, .5, 67, None, None, 1), (6, 0.5, .5, 67, None, None, 1), (6, 1.0, 2.0, 76, None, 70, 1.1),
]
C_BRASS = [  # ツッコミ（ミュートしたブラス）：(小節, 拍, 長さ, MIDI, スライド先, 強さ)
    (1, 1.0, .3, 57, None, .9), (1, 1.5, .3, 57, None, .9), (1, 2.5, 1.2, 64, 57, 1.0),
    (3, 1.0, .3, 55, None, .9), (3, 1.5, .3, 55, None, .9), (3, 2.0, .3, 59, None, .9), (3, 3.0, .9, 62, 55, 1.0),
    (5, 1.0, .3, 57, None, 1.0), (5, 1.5, .3, 57, None, 1.0), (5, 2.5, 1.2, 64, 57, 1.1),
    (7, 1.0, .3, 55, None, .9), (7, 1.5, .3, 55, None, .9), (7, 2.0, .3, 55, None, .9), (7, 3.0, .6, 59, None, 1.5),
]
VARIANTS = {
    "a": dict(title="テンポ＋シンコペ", bpm=112, swing=.58, key="Gメジャー", lead=A_LEAD, seed=SEED0 + 1,
              chords=[(0, 0, 4, "G"), (1, 0, 4, "Em7"), (2, 0, 4, "C"), (3, 0, 4, "D"), (4, 0, 4, "G"), (5, 0, 4, "Em7"), (6, 0, 4, "C"), (7, 0, 4, "D")],
              strum=[(0, 1.8, 1.0), (2.5, 1.2, .7)], bass=[(0, 2.4, "r", 1.0), (2.5, 1.4, "5", .8)]),
    "b": dict(title="決めフレーズ＋ブレイク", bpm=104, swing=.62, key="Dメジャー", lead=B_LEAD, seed=SEED0 + 2,
              chords=[(0, 0, 4, "D"), (1, 0, 4, "D"), (2, 0, 4, "G"), (3, 0, 4, "A"), (4, 0, 4, "D"), (5, 0, 4, "Bm"), (6, 0, 4, "G"), (7, 0, 4, "A")],
              strum=[(0, 1.9, 1.0), (2, 1.7, .75)], bass=[(0, 1.9, "r", 1.0), (2, 1.8, "5", .85)], gaps=[(3, 2.75, 4.0), (7, 2.75, 4.0)]),
    "c": dict(title="ボケとツッコミ", bpm=92, swing=.64, key="Cメジャー", lead=C_LEAD, brass=C_BRASS, seed=SEED0 + 3,
              chords=[(0, 0, 4, "C"), (1, 0, 4, "Am7"), (2, 0, 4, "F"), (3, 0, 4, "G7"), (4, 0, 4, "C"), (5, 0, 4, "Am7"), (6, 0, 4, "Dm7"), (7, 0, 4, "G")],
              strum=[(0, 1.9, 1.0), (2, 1.7, .75)], bass=[(0, 1.9, "r", 1.0), (2, 1.8, "5", .85)]),
}


# ---------------------------------------------------------------- 楽器
def horn(dur, m, scoop, fall, vel=1.0):
    return vel * g.lowpass(g.lead_note(dur, m, scoop, fall), 3800, 2)


def brass(dur, m, slide_to=None, vel=1.0):
    """ミュートしたブラス風：ノコギリ波の倍音を 950Hz あたりで強めに残す（「ブッ」）。slide_to があればスライド・トロンボーン風に滑る。"""
    n = int((dur + 0.15) * SR)
    t = np.arange(n) / SR
    f = np.full(n, g.midi(m) * g.cents(5, 10))
    f = f * (1 - 0.045 * np.exp(-t / 0.03))                  # 下からぶっと入る
    if slide_to is not None:
        k = np.clip((t - 0.05) / (dur * 0.85), 0, 1) ** 1.3
        f = f * (g.midi(slide_to) / g.midi(m)) ** k
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = np.zeros(n)
    for h in range(1, 13):
        hf = h * f
        y += np.sin(h * ph) / h ** 0.9 * (0.35 + 1.3 * np.exp(-0.5 * ((hf - 950) / 330) ** 2)) * (hf < 5000)
    return vel * y * g.adsr(n, 0.012, 0.15, 0.55, 0.07, dur)


def body(x):
    """アコギの胴鳴り：100〜260Hz をほんのり持ち上げる。"""
    return x + 0.35 * g.lowpass(g.highpass(x, 100, 2), 260, 2)


def gtr(m, dur, vel=1.0, hammer=None, slide_from=None):
    """アコギ風の単音（Karplus-Strong＋胴鳴り）。hammer=半音数：下の音を弱く先に鳴らす（ハンマリングオン風）。
    slide_from=下の音のMIDI：そこから半音ずつ、35ms刻みで弾き上げて着地する（スライド風）。"""
    out = np.zeros(int((dur + 0.6) * SR))

    def one(mm, d, v, at):
        sg = g.ks_pluck(g.midi(mm) * g.cents(5, 10), d, v, bright=0.4, damp=0.9965)
        i = int(at * SR); k = min(len(sg), len(out) - i)
        out[i:i + k] += sg[:k]
    if slide_from is not None and slide_from < m:
        steps = list(range(max(slide_from, m - 3), m))
        for j, mm in enumerate(steps):
            one(mm, .05, .35 * vel, j * 0.035)
        one(m, dur, vel, len(steps) * 0.035)
    elif hammer:
        one(m - hammer, .08, .45 * vel, 0.0); one(m, dur, vel, 0.07)
    else:
        one(m, dur, vel, 0.0)
    return body(out)


def uke(buf, name, bar, beat, vel, up=False, muted=False, d=.3):
    """ウクレレ風の明るいストローク（アコギより1オクターブ上のボイシング。腕のブレ程度のタイミングのずれ付き）。"""
    add(buf, g.strum([n + 12 for n in V[name]], d * g.BEAT, vel, up, muted, attack=0.003), T(bar, beat) + g.LAZY + g.jit(.005, .012))


def gchord(buf, name, bar, beat, vel, d=.6):
    """アコギのコード（低い弦を足して太く、胴鳴り付き）。"""
    notes = [V[name][0] - 12] + V[name]
    sig = body(g.strum(notes, d * g.BEAT, vel, False, False, attack=0.004))
    add(buf, sig, T(bar, beat) + g.LAZY + g.jit(.004, .01))


def gtr_double(sp, vel=0.9, octave=-12):
    """リードを、アコギが1オクターブ下でなぞる（長い音の頭はハンマリングオン、しゃくり上げの音はスライド）。"""
    out = np.zeros(g.N)
    for bar, beat, d, m, sc, fa, v in sp["lead"]:
        slide = (sc + octave) if sc is not None and sc < m else None
        hammer = 2 if (d >= 1.5 and sc is None and fa is None and v >= 0.75) else None
        add(out, gtr(m + octave, min(d * g.BEAT, 1.3), vel * min(v, 1.2), hammer, slide), T(bar, beat) + g.LAZY * 1.6 + g.jit(.008, .016))
    return out


def add(buf, sig, at):
    g.wrap_add(buf, sig, at)


# ---------------------------------------------------------------- ベッド（しゃべりの邪魔をしない）
def finish_bed(x):
    x = g.room(x, 0.45, 0.15)
    gain = 10 ** ((-16 - g.rms_db(x)) / 20)
    x = np.tanh(1.2 * x * gain) / 1.2
    x = g.lowpass(x, 5500, 2)
    x = g.leveler(x)
    x = g.tape(x)
    x = g.speech_dip(x)
    return g.highpass(x, 35)


def gap_env(spans, ramp_dn=0.012, ramp_up=0.03):
    env = np.ones(g.N)
    for bar, b0, b1 in spans:
        i0, i1 = int(T(bar, b0) * SR), int(T(bar, b1) * SR)
        env[i0:i1] = 0
        d = int(ramp_dn * SR); env[i0 - d:i0] = np.linspace(1, 0, d)
        i1 = min(i1, g.N)
        u = int(ramp_up * SR)
        if i1 + u <= g.N:
            env[i1:i1 + u] = np.linspace(0, 1, u)
    return env


def normalize(x, rms_db, active=False):
    x = x - x.mean()
    ref = x[np.abs(x) > 0.02 * np.abs(x).max()] if active else x
    x = x * 10 ** ((rms_db - g.rms_db(ref)) / 20)
    if np.abs(x).max() > PEAK_MAX:
        x = x * (PEAK_MAX / np.abs(x).max())
    return x


def build_bed(sp):
    set_tempo(sp["bpm"], sp["swing"], sp["seed"])
    gt, bs, dr = np.zeros(g.N), np.zeros(g.N), np.zeros(g.N)
    for bar, beat, length, name in sp["chords"]:
        for off, d, v in sp["strum"]:
            add(gt, g.strum(V[name], d * g.BEAT, v * 0.5, False, False, attack=0.025), T(bar, beat + off) + g.LAZY + g.jit())
        for off, d, which, v in sp["bass"]:
            m = ROOT[name] + (7 if which == "5" else 0)
            add(bs, g.soft_bass(g.midi(m) * g.cents(3, 6), d * g.BEAT, g.vjit(0.95 * v, 0.06)), T(bar, beat + off) + 0.01)
        add(dr, g.kick(g.vjit(0.5, 0.08)), T(bar, beat) + g.jit(0.005, 0.012))
    music = 3.6 * g.lowpass(gt, 1000, 4) + 0.4 * g.lowpass(bs, 260, 2) + 0.6 * g.lowpass(dr, 400, 2)
    x = finish_bed(music)
    if sp.get("gaps"):
        x = x * gap_env(sp["gaps"])                        # B：全員が止まる1拍（ベッドも一緒に止まる）
    return normalize(x, -27.0)


# ---------------------------------------------------------------- ステム（メロディ＋パンチ）
def lead_layer(sp):
    ld = np.zeros(g.N)
    for bar, beat, d, m, sc, fa, vel in sp["lead"]:
        add(ld, horn(d * g.BEAT, m, sc, fa, vel), T(bar, beat) + g.LAZY * 1.6 + g.jit(0.01, 0.02))
    return ld


# 層のバランス（リードを基準に、アコギ・ウクレレが「はっきり聞こえる」けどリードを隠さない量）
W = dict(gd=3.2, uk=3.5)


def stem_a(sp):
    ld = lead_layer(sp)
    gd = gtr_double(sp)                                     # アコギがフックをなぞる
    bs, dr, uk = np.zeros(g.N), np.zeros(g.N), np.zeros(g.N)
    for bar, beat, length, name in sp["chords"]:
        r = ROOT[name] + 12
        for b, d, m, vv in ((0, .9, r, 1.0), (1.5, .4, r + 12, .75), (2.5, .45, r, .9), (3.5, .4, r + 7, .7)):    # はずむシンコペのベース
            add(bs, g.bass(g.midi(m) * g.cents(4, 8), d * g.BEAT, g.vjit(vv, .1)), T(bar, b) + .006 + g.jit(.005, .012))
        add(dr, g.kick(g.vjit(.85, .08)), T(bar, 0) + g.jit(.004, .01))
        add(dr, g.kick(g.vjit(.65, .08)), T(bar, 2.5) + g.jit(.004, .01))
        for b in (1, 3):                                    # バックビート（指パッチン）
            add(dr, g.snap(g.vjit(.9, .08)), T(bar, b) + g.LAZY + g.jit(.004, .01))
        # ウクレレがリズムを引っぱる：ダウン・チャッ・アップ・ダウン・チャッ・アップ（シンコペ）
        for b, v, up, mu, d in ((0, .75, False, False, .6), (1, .5, False, True, .2), (1.5, .6, True, False, .25),
                                (2.5, .7, False, False, .4), (3, .5, False, True, .2), (3.5, .6, True, False, .25)):
            uke(uk, name, bar, b, g.vjit(v, .1), up, mu, d)
    return 1.0 * ld + W['gd'] * g.lowpass(gd, 4500) + W['uk'] * g.lowpass(uk, 6000) + 0.5 * g.lowpass(bs, 2500) + 0.6 * dr


def stem_b(sp):
    ld = lead_layer(sp)
    gd = gtr_double(sp)
    bs, dr, uk, sb = np.zeros(g.N), np.zeros(g.N), np.zeros(g.N), np.zeros(g.N)
    vel = {0: .7, 1: .7, 2: .8, 3: .9, 4: 1.0, 5: 1.15, 6: .9, 7: .9}
    stab = {3: "A", 7: "A"}
    for bar, beat, length, name in sp["chords"]:
        r, vb = ROOT[name] + 12, vel[bar]
        add(bs, g.bass(g.midi(r) * g.cents(4, 8), 1.6 * g.BEAT, g.vjit(vb, .1)), T(bar, 0) + .006)
        add(bs, g.bass(g.midi(r + (7 if bar % 2 else 0)) * g.cents(4, 8), (1.2 if bar in stab else 1.6) * g.BEAT, g.vjit(.8 * vb, .1)), T(bar, 2) + .006)
        add(dr, g.kick(g.vjit(.8 * vb, .08)), T(bar, 0) + g.jit(.004, .01))
        add(dr, g.kick(g.vjit(.6 * vb, .08)), T(bar, 2) + g.jit(.004, .01))
        pat = [(0, .7, False, False, .6), (1, .5, False, True, .2), (1.5, .55, True, False, .25), (2, .65, False, False, .5)]
        if bar not in stab:
            pat += [(3, .5, False, True, .2), (3.5, .55, True, False, .25)]
        for b, v, up, mu, d in pat:                         # ウクレレの8分のストローク（強弱は小節ごとの盛り上がりに合わせる）
            uke(uk, name, bar, b, g.vjit(v * vb, .1), up, mu, d)
        if bar in stab:                                     # 全員で「ジャン！」→ 1拍止まる（アコギとウクレレも一緒に）
            gchord(sb, stab[bar], bar, 2, 1.0, .6)
            uke(sb, stab[bar], bar, 2, 1.0, False, False, .6)
            add(sb, 0.6 * g.kick(1.0), T(bar, 2))
    return 1.0 * ld + W['gd'] * g.lowpass(gd, 4500) + W['uk'] * g.lowpass(uk, 6000) + 0.6 * g.lowpass(bs, 2500) + 0.6 * dr + 2.2 * g.lowpass(sb, 5500)


def stem_c(sp):
    ld = lead_layer(sp)
    gd = gtr_double(sp, .9)                                 # アコギもボケのフレーズをなぞる（ブラスのところは鳴らさない）
    br, dr, bs, uk, gl = (np.zeros(g.N) for _ in range(5))
    for bar, beat, d, m, sl, vel in sp["brass"]:
        add(br, brass(d * g.BEAT, m, sl, vel), T(bar, beat) + g.LAZY + g.jit(.006, .012))
    for bar, beat, length, name in sp["chords"]:
        add(bs, g.bass(g.midi(ROOT[name] + 12) * g.cents(4, 8), 1.2 * g.BEAT, .6), T(bar, 0) + .006)
        add(dr, g.block(700, .22), T(bar, 0) + g.LAZY)
        if bar % 2 == 0:                                    # ボケのあいだ：ウクレレがのんびり4つ打ち
            for b, v, mu in ((0, .65, False), (1, .45, True), (2, .55, False), (3, .45, True)):
                uke(uk, name, bar, b, g.vjit(v, .1), False, mu, .35 if not mu else .2)
        else:                                               # ツッコミ：ウクレレのチョップがブラスの「ブッ・ブッ」に合いの手
            for b in (1.0, 1.5) + ((2.0,) if bar in (3, 7) else ()):
                uke(uk, name, bar, b, g.vjit(.7, .1), False, True, .2)
    # アコギのツッコミ：下りていくフレーズ（ずり下げ風）
    for bar, start, notes in ((1, 3.0, (64, 62, 60, 57)), (3, 3.5, (62, 59, 57, 55)), (5, 3.0, (64, 62, 60, 57))):
        for k, m in enumerate(notes):
            add(gl, gtr(m, .4, g.vjit(.85 - .12 * k, .08)), T(bar, start + k * .25) + g.LAZY + g.jit(.005, .01))
    gchord(gl, "G", 7, 3.0, 1.1, .6)                        # オチの一発はアコギのコードも
    uke(gl, "G", 7, 3.0, 1.0, False, False, .6)
    add(dr, g.kick(.9), T(7, 3.0))                          # オチの「ドン・パン」（音程のあるキックとリム。ノイズなし）
    add(dr, g.rim(.8), T(7, 3.5))
    return (1.0 * ld + W['gd'] * g.lowpass(gd, 4500) + 0.8 * g.lowpass(br, 4500) + W['uk'] * g.lowpass(uk, 6000)
            + 3.0 * g.lowpass(gl, 5500) + 0.4 * g.lowpass(bs, 2500) + 0.6 * dr)


def build_stem(key, sp):
    set_tempo(sp["bpm"], sp["swing"], sp["seed"] + 100)
    x = {"a": stem_a, "b": stem_b, "c": stem_c}[key](sp)
    x = g.room(x, 0.35, 0.12)
    x = g.tape(x)
    x = g.lowpass(x, 6500, 2)
    x = g.highpass(x, 70)
    if sp.get("gaps"):
        x = x * gap_env(sp["gaps"])
    return normalize(x, -22.0, active=True)


# ---------------------------------------------------------------- ジングル（約4.8秒、強いアタック、はっきりした終わり）
def build_jingle(key, sp):
    set_tempo(sp["bpm"], sp["swing"], sp["seed"] + 200)
    L = int(6.0 * SR)
    buf = np.zeros(L)
    B = g.BEAT

    def put(sig, at):
        i = int(round(at * SR)); k = min(len(sig), L - i)
        if k > 0:
            buf[i:i + k] += sig[:k]

    def ld(beat, d, m, sc=None, fa=None, vel=1.0):
        put(horn(d * B, m, sc, fa, vel), T(0, beat) + g.LAZY + g.jit(.005, .01))

    def bas(beat, d, m, vel=1.0):
        put(0.55 * g.lowpass(g.bass(g.midi(m), d * B, vel), 2500), T(0, beat) + .006)

    def stab(beat, name, d=.6, vel=1.2):
        put(g.strum(V[name], d * B, vel * 0.5, False, False, attack=0.004), T(0, beat))

    def gd(beat, d, m, hammer=None, slide=None, vel=.9):      # アコギが1オクターブ下でなぞる
        put(3.2 * gtr(m - 12, min(d * B, 1.3), vel, hammer, slide), T(0, beat) + g.LAZY * 1.6)

    def uk(beat, name, vel=.7, up=False, muted=False, d=.3):
        put(3.0 * g.strum([n + 12 for n in V[name]], d * B, vel, up, muted, attack=0.003), T(0, beat) + g.LAZY)

    def gc(beat, name, vel=1.0, d=.6):
        put(2.2 * body(g.strum([V[name][0] - 12] + V[name], d * B, vel, False, False, attack=0.004)), T(0, beat) + g.LAZY)

    if key == "a":
        for b0, notes in ((0, (74, 74, 71, 74)), (4, (76, 76, 72, 74))):
            for b, m in zip((.5, 1.5, 2.5, 3.5), notes):
                ld(b0 + b, .5, m); gd(b0 + b, .5, m, 2 if b == 3.5 else None)
            for b, v, up, mu in ((0, .75, False, False), (1, .5, False, True), (1.5, .6, True, False), (2.5, .7, False, False), (3, .5, False, True), (3.5, .6, True, False)):
                uk(b0 + b, "G" if b0 == 0 else "D", v, up, mu, .3)
        for b, r in ((0, 43), (1.5, 55), (2.5, 43), (4, 50), (5.5, 62), (6.5, 50)):
            bas(b, .4, r + (12 if r < 50 else 0))
        for b in (0, 2.5, 4, 6.5):
            put(0.5 * g.kick(.85), T(0, b))
        for b in (1, 3, 5, 7):
            put(0.5 * g.snap(.9), T(0, b) + g.LAZY)
        ld(8.0, .6, 79, None, None, 1.3); stab(8.0, "G", .6, 1.3); gc(8.0, "G", 1.1); uk(8.0, "G", 1.0); gd(8.0, .6, 79); bas(8.0, .6, 55, 1.2); put(g.kick(1.0), T(0, 8.0))   # 決めの一発
        end = 4.8
    elif key == "b":
        for b0, notes, last in ((0, (74, 74, 69), 71), (4, (74, 74, 69), 78)):
            for b, m, d in zip((0, .5, 1.0), notes, (.5, .5, .5)):
                ld(b0 + b, d, m, vel=.9); gd(b0 + b, d, m, vel=.9)
            ld(b0 + 2.0, 1.0, last, 74 if last == 78 else None, None, 1.0 if last == 71 else 1.3)
            gd(b0 + 2.0, 1.0, last, None if last == 78 else 2, 62 if last == 78 else None)
            for b, v, up, mu in ((0, .7, False, False), (1, .5, False, True), (1.5, .55, True, False), (2, .65, False, False), (3, .5, False, True)):
                uk(b0 + b, "D", v, up, mu, .3)
        for b, r in ((0, 50), (2, 57), (4, 50), (6, 57)):
            bas(b, 1.2, r)
        for b in (0, 2, 4, 6):
            put(0.55 * g.kick(.8), T(0, b))
        ld(7.5, .7, 74, None, None, 1.4); stab(7.5, "D", .7, 1.4); gc(7.5, "D", 1.2, .7); uk(7.5, "D", 1.1, False, False, .7); gd(7.5, .7, 74); bas(7.5, .7, 50, 1.2); put(g.kick(1.0), T(0, 7.5))      # ストップのあとの決め
        end = 4.8
    else:
        for b, m, d, fa in ((0, 72, .5, None), (.5, 74, .5, None), (1.0, 76, .5, None), (2.0, 76, 1.0, 71)):
            ld(b, d, m, None, fa)
        for b in (0, 1, 2, 3):                                  # ウクレレがのんびり
            uk(b, "C", .6 if b % 2 == 0 else .4, False, b % 2 == 1, .3)
        for k, m in enumerate((64, 62, 60, 57)):                # アコギのずり下げ風の合いの手（ボケのあと）
            put(3.0 * gtr(m, .4, .85 - .12 * k), T(0, 4.5 + k * .25) + g.LAZY)
        put(0.95 * g.lowpass(brass(.3 * B, 57, None, .9), 4500), T(0, 3.75) + g.LAZY)
        uk(3.75, "Am7", .7, False, True, .2); uk(4.25, "Am7", .7, False, True, .2)
        put(0.95 * g.lowpass(brass(.3 * B, 57, None, .9), 4500), T(0, 4.25) + g.LAZY)
        put(1.0 * g.lowpass(brass(1.0 * B, 60, 52, 1.5), 4500), T(0, 6.0) + g.LAZY)                    # オチの「ブォーッ」
        stab(6.0, "C", .8, 1.2); gc(6.0, "C", 1.1, .8); uk(6.0, "C", 1.0, False, False, .8); bas(6.0, .8, 48, 1.1); put(g.kick(1.0), T(0, 6.0)); put(g.rim(.7), T(0, 6.5))
        put(0.4 * g.block(700, 1), T(0, 0))
        end = 4.8
    x = g.room(buf, 0.3, 0.10)
    x = g.lowpass(x, 6500, 2)
    x = g.highpass(x, 60)
    x = x[: int(end * SR)].copy()
    f = int(0.3 * SR); x[-f:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, f)))
    x[: int(.005 * SR)] *= np.linspace(0, 1, int(.005 * SR))
    x *= 10 ** ((-20.0 - g.rms_db(x)) / 20)
    if np.abs(x).max() > PEAK_MAX:
        x *= PEAK_MAX / np.abs(x).max()
    return x


def write(name, x):
    if np.abs(x).max() > 0.69:
        x = x * (0.69 / np.abs(x).max())          # ピークは -3.2dBFS 以下（量子化の余裕）
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(OUT / name), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())


def main():
    lv = OUT / "levels.json"
    data = json.loads(lv.read_text(encoding="utf-8")) if lv.exists() else {}
    for key, sp in VARIANTS.items():
        bed = build_bed(sp)
        stem = build_stem(key, sp)
        jin = build_jingle(key, sp)
        write(f"theme_{key}_bed.wav", bed); write(f"theme_{key}_melody.wav", stem); write(f"jingle_{key}.wav", jin)
        act = np.abs(stem) > 0.02 * np.abs(stem).max()
        data[f"theme_{key}"] = {"title": sp["title"], "bpm": sp["bpm"], "bars": 8, "sec": round(len(bed) / SR, 3),
                                "bed_peak_db": round(float(20 * np.log10(np.abs(bed).max())), 1), "bed_rms_db": round(float(g.rms_db(bed)), 1),
                                "stem_peak_db": round(float(20 * np.log10(np.abs(stem).max())), 1), "stem_rms_db_when_playing": round(float(g.rms_db(stem[act])), 1),
                                "jingle_sec": round(len(jin) / SR, 2), "jingle_peak_db": round(float(20 * np.log10(np.abs(jin).max())), 1),
                                "jingle_rms_db": round(float(g.rms_db(jin)), 1), "loop_seam_jump": [float(round(abs(bed[0] - bed[-1]), 5)), float(round(abs(stem[0] - stem[-1]), 5))]}
        print(key, json.dumps(data[f"theme_{key}"], ensure_ascii=False))
    lv.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
