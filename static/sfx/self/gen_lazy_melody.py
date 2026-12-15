#!/usr/bin/env python3
"""bgm_lazy_theme_melody.wav と jingle_theme.wav を作る（完全オリジナルの口ずさめるテーマ旋律。既存曲の引用・模倣・分析なし）。

 * bgm_lazy_theme_melody.wav … 下敷き bgm_lazy_theme.wav（v6）と同じ長さ・同じテンポ（90BPM・8小節≒21.33秒）の「メロディだけ」のステム。
   メロディは声の帯域とぶつかるので、アプリは AI がしゃべっていない間だけ、下敷きと同期して重ねる（static/app.js の Mixer）。
 * jingle_theme.wav … 番組の頭・締め用の短いジングル（約4.8秒）。メロディの最初の1小節＋終止（主音で終わる）。

旋律を作るときに使った決めごと（docs/theme_melody.md に小節ごとの対応を書いた）：
  1. 2小節の短いモチーフを繰り返す（「短・短・長」のリズムのフック）  2. 音域はソ(G4)〜ファ(F5)、1オクターブ未満
  3. ほとんど順次進行、跳躍は1回だけ（4小節ごとの山で C5→F5）  4. 山なりの輪郭（上がって、下りて、また上がって、下りて落ち着く）
  5. 呼びかけと応え（1–2小節目の問い→3–4小節目の応え、5–6→7–8）  6. 1小節に3音ほどの少ない音数＋休符（口ずさみやすく、しゃべりの合間にも収まる）
  7. 終わりは安定音（ジングルは主音ファ、ループの継ぎ目は A4 でつなぐ）  8. 曲の頭の3音（ラ・ラ・ド）を、1小節目と5小節目でそのまま再登場させる
実行: python3 gen_lazy_melody.py  （gen_lazy_theme.py の楽器と同じ乱数・同じテープのゆらぎを使う）
"""
import json
import wave
from pathlib import Path

import numpy as np

import gen_lazy_theme as g

SR, N, BEAT, OUT = g.SR, g.N, g.BEAT, g.OUT
A4, G4, F4, Bb4, C5, D5, E5, F5 = 69, 67, 65, 70, 72, 74, 76, 77

# (小節, 拍(0始まり), 裏拍?, 長さ拍, MIDI, しゃくり元 or None)  ※コードは Fmaj7 | Dm7 | B♭maj7 | Csus4→C | Fmaj7 | Am7 | B♭add9 | C6
MELODY = [
    # 1–2小節：問い。ラ・ラ・ド（上がる）→ ラ・ラ・ソ（下りる）。「短・短・長」
    (0, 0, 0, 0.5, A4, None), (0, 0, 1, 0.5, A4, None), (0, 1, 0, 1.5, C5, None),
    (1, 0, 0, 0.5, A4, None), (1, 0, 1, 0.5, A4, None), (1, 1, 0, 1.5, G4, None),
    # 3–4小節：応え。同じリズムで一段上（シ♭・シ♭・レ）、そのあと順次に下りて、ソで止める（半終止）
    (2, 0, 0, 0.5, Bb4, None), (2, 0, 1, 0.5, Bb4, None), (2, 1, 0, 1.5, D5, None),
    (3, 0, 0, 0.5, C5, None), (3, 0, 1, 0.5, A4, None), (3, 1, 0, 2.0, G4, None),
    # 5–6小節：冒頭の3音を再登場、そのあとだけ1回の跳躍（C5→F5）で山。次の小節は順次進行で下りる
    (4, 0, 0, 0.5, A4, None), (4, 0, 1, 0.5, A4, None), (4, 1, 0, 1.0, C5, None), (4, 2, 0, 1.5, F5, D5),
    (5, 0, 0, 0.5, E5, None), (5, 0, 1, 0.5, D5, None), (5, 1, 0, 1.5, C5, None),
    # 7–8小節：下りて落ち着く。最後の A4 は、1小節目の A4 にそのままつながる
    (6, 0, 0, 0.5, D5, None), (6, 0, 1, 0.5, C5, None), (6, 1, 0, 1.5, Bb4, None),
    (7, 0, 0, 0.5, A4, None), (7, 0, 1, 0.5, G4, None), (7, 1, 0, 1.6, A4, None),
]


def horn(dur, m, scoop):
    """カズー／ミュートしたホーン風の、あたたかいリード（gen_lazy_theme.lead_note）。高域は丸める。"""
    return g.lowpass(g.lead_note(dur, m, scoop, None), 3800, 2)


def render_stem():
    ld = np.zeros(N)
    for bar, beat, sub, d, m, sc in MELODY:
        g.wrap_add(ld, horn(d * BEAT, m, sc), g.pos(bar, beat, sub) + g.LAZY * 1.6 + g.jit(0.012, 0.022))
    return ld


def finish_stem(x):
    x = g.room(x, 0.45, 0.15)
    x = g.tape(x)                    # 下敷きと同じテープのゆらぎ（同じ周期なのでズレない）
    x = g.lowpass(x, 5500, 2)
    x = g.highpass(x, 120)
    x = x - x.mean()
    act = np.abs(x) > 0.02 * np.abs(x).max()
    x *= 10 ** ((-24.0 - g.rms_db(x[act])) / 20)           # 鳴っている間の実効値が約 -24 dBFS（下敷き -27 より少し上）
    if np.abs(x).max() > g.PEAK_MAX:
        x *= g.PEAK_MAX / np.abs(x).max()
    return x


JINGLE = [  # 1小節目：モチーフ、そのあと ラ→ソ と下りて、2小節目の頭でファ（主音）に着地
    (0, 0, 0.5, A4, None), (0, 0.667, 0.5, A4, None), (1.0, 0, 1.0, C5, None),
    (2.0, 0, 0.5, A4, None), (2.0, 0.667, 0.5, G4, None), (4.0, 0, 2.2, F4, None),
]


def render_jingle():
    L = int(6.5 * SR)
    buf = np.zeros(L)

    def add(sig, at):
        i = int(round(at * SR)); k = min(len(sig), L - i); buf[i:i + k] += sig[:k]
    for beat, sub, d, m, sc in JINGLE:
        add(horn(d * BEAT, m, sc), (beat + sub) * BEAT + g.LAZY * 1.6 + g.jit(0.01, 0.02))
    for beat, name in ((0, "Fmaj7"), (2, "C"), (4, "Fmaj7")):          # コード：F → C → F（終止）
        add(g.strum(g.V5[name], (1.8 if beat != 2 else 1.6) * BEAT, 0.45 * (1.15 if beat == 4 else 1.0), False, False, attack=0.02),
            beat * BEAT + g.LAZY + g.jit(0.004, 0.008))
    for beat, root, d in ((0, 41, 1.9), (2, 36, 1.9), (4, 41, 3.2)):
        add(g.soft_bass(g.midi(root), d * BEAT, 0.9), beat * BEAT + 0.01)
    for beat in (0, 4):
        add(g.kick(0.5), beat * BEAT)
    buf = g.room(buf, 0.45, 0.15)
    x = g.lowpass(buf, 5500, 2)
    x = g.highpass(x, 60)
    n = int(4.8 * SR)
    x = x[:n]
    k = int(0.9 * SR)
    x[-k:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, k)))           # 終わりをなめらかに消す
    x[:int(0.01 * SR)] *= np.linspace(0, 1, int(0.01 * SR))           # 頭のプチッを防ぐ
    x *= 10 ** ((-21.0 - g.rms_db(x)) / 20)                          # 他の効果音と同じ約 -21 dBFS
    if np.abs(x).max() > g.PEAK_MAX:
        x *= g.PEAK_MAX / np.abs(x).max()
    return x


def write(name, x):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(OUT / name), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())


def main():
    stem = finish_stem(render_stem())
    jin = render_jingle()
    write("bgm_lazy_theme_melody.wav", stem)
    write("jingle_theme.wav", jin)
    lv = OUT / "levels.json"
    data = json.loads(lv.read_text(encoding="utf-8")) if lv.exists() else {}
    act = np.abs(stem) > 0.02 * np.abs(stem).max()
    data["bgm_lazy_theme_melody"] = {"sec": round(N / SR, 3), "samples": N, "peak_db": float(round(20 * np.log10(np.abs(stem).max()), 1)),
                                      "rms_db_when_playing": float(round(g.rms_db(stem[act]), 1)), "notes": len(MELODY),
                                      "range_midi": [min(m for *_, m, _ in MELODY), max(m for *_, m, _ in MELODY)],
                                      "loop_seam_jump": float(round(abs(stem[0] - stem[-1]), 5))}
    data["jingle_theme"] = {"sec": round(len(jin) / SR, 2), "peak_db": float(round(20 * np.log10(np.abs(jin).max()), 1)), "rms_db": float(round(g.rms_db(jin), 1))}
    lv.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: data[k] for k in ("bgm_lazy_theme_melody", "jingle_theme")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
