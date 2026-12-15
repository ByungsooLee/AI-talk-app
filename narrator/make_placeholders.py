"""プレースホルダー音を標準ライブラリ（wave）だけで作る。既存の曲や効果音は一切使わない自作の単純な音。

python3 -m narrator.make_placeholders [出力先 assets]
"""
import math
import struct
import sys
import wave
from pathlib import Path

RATE = 8000
NOTE = {"C4": 261.6, "D4": 293.7, "E4": 329.6, "F4": 349.2, "G4": 392.0, "A4": 440.0, "B4": 493.9, "C5": 523.3,
        "G3": 196.0, "A3": 220.0, "E3": 164.8, "D3": 146.8, "C3": 130.8}


def tone(freq, sec, vol=0.3, decay=3.0, shape="sine"):
    n = int(RATE * sec)
    out = []
    for i in range(n):
        t = i / RATE
        ph = 2 * math.pi * freq * t
        v = math.sin(ph) if shape == "sine" else (1.0 if math.sin(ph) >= 0 else -1.0)
        env = math.exp(-decay * t / sec) * min(1.0, i / 80)
        out.append(vol * v * env)
    return out


def silence(sec):
    return [0.0] * int(RATE * sec)


def write(path, samples):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, s)) * 32000)) for s in samples))


def seq(notes, sec, **kw):
    out = []
    for n in notes:
        out += tone(NOTE[n], sec, **kw)
    return out


def build(assets):
    a = Path(assets)
    sfx, bgm = a / "sfx", a / "bgm"
    write(sfx / "blip.wav", tone(660, 0.25, decay=5))
    write(sfx / "thud.wav", tone(70, 0.45, vol=0.6, decay=6))
    write(sfx / "beep3.wav", (tone(880, 0.12, shape="square", vol=0.15, decay=1) + silence(0.08)) * 3)
    write(sfx / "click.wav", tone(1800, 0.05, vol=0.5, decay=8) + tone(900, 0.08, vol=0.3, decay=8))
    write(sfx / "hum.wav", tone(110, 0.9, vol=0.25, decay=0.5))
    write(sfx / "ding.wav", tone(1320, 0.7, vol=0.35, decay=4))
    write(bgm / "piano.wav", seq(["C4", "E4", "G4", "C5", "G4", "E4"], 0.5, decay=2.5))
    write(bgm / "ukulele.wav", seq(["G4", "C4", "E4", "A4", "G4", "E4"], 0.45, vol=0.25, decay=4))
    write(bgm / "bass.wav", seq(["C3", "E3", "G3", "A3", "G3", "E3"], 0.5, vol=0.35, decay=3))
    write(bgm / "gameover.wav", seq(["G4", "F4", "E4", "D4"], 0.3, vol=0.25, decay=2, shape="square") + tone(110, 0.9, vol=0.3, decay=3))
    write(bgm / "jingle.wav", seq(["C4", "G4", "C5"], 0.2, vol=0.3, decay=2))
    return sorted(p.name for p in list(sfx.glob("*.wav")) + list(bgm.glob("*.wav")))


if __name__ == "__main__":
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "assets"
    print("生成:", ", ".join(build(dest)))
