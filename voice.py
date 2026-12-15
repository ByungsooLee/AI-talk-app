"""読み上げの声（サーバー側）。すべて無料。有料APIは呼ばない。

- browser        : ブラウザの speechSynthesis（サーバーは何もしない。画面側だけ）
- aivis_fumifumi : 箱の中のローカル AivisSpeech Engine（127.0.0.1:10101）で合成。落ち着いた青年の声。ACML 1.0（商用可・クレジット任意）
- aivis_lux      : 同上。Lux（若い男性・話し言葉が自然）。ACML 1.0
- algieba        : 事前に作った Gemini TTS Algieba のクリップ（voice_cache/algieba/<sha1>.wav）だけを返す。
                   ここから Gemini は絶対に呼ばない（無料枠は1日約10回のため）。無い行は 404 → 画面側が予備の声に切り替える。

合成した音は voice_cache/<voice>/<sha1(text)>.wav に保存して使い回す（同じ文は2回合成しない）。
"""
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE_DIR = Path(os.environ.get("TEATENDER_VOICE_CACHE", str(ROOT / "voice_cache")))
AIVIS_URL = os.environ.get("TEATENDER_AIVIS_URL", "http://127.0.0.1:10101")
MAX_TEXT = 200
# AivisSpeech のモデル（どちらも ACML 1.0：商用可・クレジット任意。まお等の非営利モデルは使わない）
AIVIS_VOICES = {
    "aivis_fumifumi": {"speaker": 606865152, "label": "AivisSpeech fumifumi（ローカル・無料・落ち着いた声）",
                       "params": {"speedScale": 1.0, "intonationScale": 1.15, "tempoDynamicsScale": 1.1, "pitchScale": 0.0}},
    "aivis_lux": {"speaker": 2031733024, "label": "AivisSpeech Lux（ローカル・無料・若い男性）",
                  "params": {"speedScale": 1.05, "intonationScale": 1.25, "tempoDynamicsScale": 1.15, "pitchScale": 0.0}},
}
VOICES = ("browser", "aivis_fumifumi", "aivis_lux", "algieba")
_lock = threading.Lock()
_probe = {"t": 0.0, "ok": False}


class VoiceUnavailable(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def key(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def clean(text):
    t = " ".join(str(text or "").split()).strip()
    if not t:
        raise ValueError("text が空です")
    if len(t) > MAX_TEXT:
        raise ValueError("text が長すぎます")
    return t


def aivis_ok(timeout=0.6):
    """ローカルエンジンが動いているか（30秒キャッシュ）。"""
    now = time.monotonic()
    if now - _probe["t"] < 30:
        return _probe["ok"]
    try:
        with urllib.request.urlopen(AIVIS_URL + "/version", timeout=timeout) as r:
            ok = r.status == 200
    except (urllib.error.URLError, OSError):
        ok = False
    _probe.update(t=now, ok=ok)
    return ok


def algieba_clips():
    d = CACHE_DIR / "algieba"
    return len(list(d.glob("*.wav"))) if d.is_dir() else 0


def _post(url, data=None, ctype=None, timeout=30):
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": ctype} if ctype else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def synth(voice, text):
    """(bytes, content-type)。キャッシュがあればそれを返す。"""
    if voice not in VOICES or voice == "browser":
        raise ValueError("voice が不正です")
    text = clean(text)
    f = CACHE_DIR / voice / (key(text) + ".wav")
    if f.is_file():
        return f.read_bytes(), "audio/wav"
    if voice == "algieba":
        raise VoiceUnavailable("not_cached")      # Gemini はここから呼ばない
    v = AIVIS_VOICES[voice]
    with _lock:
        if f.is_file():
            return f.read_bytes(), "audio/wav"
        try:
            q = json.loads(_post(f"{AIVIS_URL}/audio_query?speaker={v['speaker']}&text=" + urllib.parse.quote(text)))
            q.update(v["params"])
            wav = _post(f"{AIVIS_URL}/synthesis?speaker={v['speaker']}", json.dumps(q).encode("utf-8"), "application/json", 60)
        except (urllib.error.URLError, OSError, ValueError):
            _probe.update(t=time.monotonic(), ok=False)
            raise VoiceUnavailable("engine_down")
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(f)
        return wav, "audio/wav"


def status():
    ok = aivis_ok()
    n = algieba_clips()
    try:
        from narrator.aida_voice import get_bank
        aida = get_bank()
        aida_ok = aida.available
        aida_credit = aida.credit if aida_ok else ""
    except Exception:
        aida_ok, aida_credit = False, ""
    opts = []
    if aida_ok:
        opts.append({"value": "aida", "label": "阿井田 茂（事前読み上げ・無料）", "available": True,
                     "hint": "AivisSpeech 阿井田 茂。台本の文にクリップが無いときは端末の声"})
    opts.append({"value": "browser", "label": "端末の声（ブラウザ読み上げ・無料）", "available": True,
                 "hint": "Web Speech API。機種の日本語ボイスを使います"})
    opts.append({"value": "aivis_fumifumi", "label": AIVIS_VOICES["aivis_fumifumi"]["label"], "available": ok})
    opts.append({"value": "aivis_lux", "label": AIVIS_VOICES["aivis_lux"]["label"], "available": ok})
    opts.append({"value": "algieba", "label": f"Algieba（作り置き {n} 本だけ・無い行は予備の声）", "available": True})
    default = "aida" if aida_ok else ("aivis_fumifumi" if ok else "browser")
    credit = aida_credit or ("音声: AivisSpeech（fumifumi / Lux, ACML 1.0）" if ok else "")
    return {"options": opts, "default": default, "aivis": ok, "algieba_clips": n, "aida": aida_ok, "credit": credit}
