"""キューエンジン：台本の項目を時間軸に並べ、バックエンドに渡す。

  MockBackend      … 何も鳴らさず、推定時刻つきのタイムラインを文字で残す（既定）
  LocalFileBackend … キューのラベルを assets/ 内のファイルに対応づける（mapping.json）。鳴らす先はブラウザ。
                     著作物の音は同梱しない。プレースホルダーは narrator/make_placeholders.py が標準ライブラリで生成する
どちらもネットワークには一切触れない。
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
CPM = 325            # 1分あたりの文字数（300〜350の中間）
PAUSE_SEC = 0.8
SFX_SEC = 1.2
KIND_JA = {"speech": "話", "pause": "間", "sfx": "効果音", "bgm": "BGM", "music": "曲", "listener": "リスナー",
           "park": "預かり", "return": "戻り", "note": "注"}


def mmss(t):
    return f"{int(t // 60):02d}:{t - 60 * int(t // 60):04.1f}"


def speech_seconds(text, cpm=CPM):
    n = len(re.sub(r"\s", "", text))
    return round(n / cpm * 60, 2)


class MockBackend:
    name = "mock"

    def __init__(self):
        self.log = []

    def handle(self, ev):
        self.log.append(describe(ev))
        return ev


class LocalFileBackend:
    """ラベル → ファイルの対応表（assets/mapping.json）で、鳴らす候補を決める。ここでは再生しない（ブラウザが再生）。"""
    name = "local"

    def __init__(self, assets_dir=None, mapping_path=None):
        self.assets = Path(assets_dir) if assets_dir else ASSETS
        mp = Path(mapping_path) if mapping_path else self.assets / "mapping.json"
        self.mapping = {"sfx": {}, "bgm": {}, "defaults": {}}
        if mp.exists():
            self.mapping.update(json.loads(mp.read_text(encoding="utf-8")))
        self.log = []

    def resolve(self, kind, label):
        table = self.mapping.get(kind, {})
        name = next((f for key, f in table.items() if key and key in label), None)
        name = name or self.mapping.get("defaults", {}).get(kind)
        if name and (self.assets / kind / name).is_file():
            return f"{kind}/{name}"
        return None

    def handle(self, ev):
        if ev["kind"] in ("sfx", "bgm") and ev.get("action", "start") in ("start", ""):
            f = self.resolve(ev["kind"], ev["label"])
            ev["file"] = f
            ev["url"] = f"/assets/{f}" if f else None
        self.log.append(describe(ev))
        return ev


def describe(ev):
    k = ev["kind"]
    head = f"[{mmss(ev['t'])}] {KIND_JA.get(k, k):<4}"
    if k in ("speech", "listener"):
        t = ev["text"]
        return f"{head} {t[:46]}{'…' if len(t) > 46 else ''}  ({ev['dur']:.1f}s)"
    if k == "pause":
        return f"{head} {ev['dur']:.1f}s"
    if k == "bgm":
        extra = f" → {ev['file']}" if ev.get("file") else ""
        return f"{head} {ev.get('action', 'start')}: {ev['label']}{extra}"
    if k == "sfx":
        extra = f" → {ev['file']}" if ev.get("file") else ""
        return f"{head} {ev['label']}{extra}"
    if k == "music":
        c = ev.get("card") or {}
        return f"{head} リンクカード表示（リスナーが自分で開く・自動再生なし）: {c.get('title')} / {c.get('artist')}"
    return f"{head} {ev.get('text') or ev.get('label', '')}"


class CueEngine:
    def __init__(self, backend=None, cpm=CPM, aida=None):
        self.backend = backend or MockBackend()
        self.cpm = cpm
        self.t = 0.0
        self.events = []
        self.aida = aida  # narrator.aida_voice.AidaBank | None

    def emit(self, kind, dur=0.0, **kw):
        ev = {"t": round(self.t, 2), "kind": kind, "dur": round(dur, 2), "label": "", "text": "", **kw}
        self.t += dur
        self.backend.handle(ev)
        self.events.append(ev)
        return ev

    def speak(self, text, **kw):
        ev = self.emit("speech", speech_seconds(text, self.cpm), text=text, **kw)
        if self.aida:
            self.aida.attach(ev)
        return ev

    def deliver(self, items, **where):
        """Item のリストを時間軸に流して、イベント（dict）のリストを返す。"""
        out = []
        for it in items:
            if it.type == "speech":
                out.append(self.speak(it.text, **where))
            elif it.type == "pause":
                out.append(self.emit("pause", it.sec or PAUSE_SEC, **where))
            elif it.type == "sfx":
                out.append(self.emit("sfx", SFX_SEC, label=it.label, **where))
            elif it.type == "bgm":
                out.append(self.emit("bgm", 0.0, label=it.label, action=it.action, volume=it.volume, **where))
            elif it.type == "music_card":
                out.append(self.emit("music", 0.0, card=it.card, label=it.label, **where))
            if it.tag and out:
                out[-1]["tag"] = it.tag
        return out

    def timeline(self):
        return list(self.backend.log)

    @property
    def total_seconds(self):
        return round(self.t, 1)
