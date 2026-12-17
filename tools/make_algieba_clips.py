"""Algieba（Gemini TTS 無料枠）の作り置きクリップを、指定した文だけ作る。手動で1回ずつ実行する（ループで回さない）。

使い方（GEMINI_API_KEY を設定した Python で）:
  python3 tools/make_algieba_clips.py "文1" "文2" ...   （1回に最大3本）
- 無料枠は1日約10回。今日の呼び出し回数を run/algieba_calls.log で数え、8回を超えそうなら作らない。
- 失敗（429 など）したら、その場でやめる（再試行しない）。
- 保存先: voice_cache/algieba/<sha1(読み上げる文)>.wav。アプリの「声: Algieba」は、ここにある文だけ Algieba で読み、無い文は予備の声で読む。
- 読み上げる文は、画面側と同じ変換（teatender→ティーテンダー、（間）→、）をしてから鍵にする。
"""
import base64
import datetime
import hashlib
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "voice_cache" / "algieba"
LOG = ROOT / "run" / "algieba_calls.log"
MAX_PER_RUN = 3
DAILY_SOFT_CAP = 8
# voice.STYLE_DANDY_JA と同期（話速: brisk radio tempo / 2026-12-17）
STYLE = (
    "A dandy, suave gentleman radio host in his late 40s to 50s on a bright, friendly late-night radio show. "
    "Deep, low, warm voice with a slightly husky, smoky texture; brisk, lively radio tempo — confident and warm, with a smile you can hear. "
    "Keep pauses short; never drag or linger. Bright and inviting, never gloomy, menacing or overly dramatic. "
    "He is not a native Japanese speaker: he speaks fluent, natural Japanese "
    "with a light, friendly non-native accent (slightly English-influenced vowels and intonation). "
    "Keep the accent respectful and natural, never exaggerated or comedic. "
    "Speak at a lively, slightly brisk pace suitable for talk radio. "
    "Read the Japanese text exactly as written."
)


def say_text(t):
    t = re.sub(r"teatender", "ティーテンダー", t, flags=re.I).replace("（間）", "、")
    t = re.sub(r"\[[^\]]*\]", "", t).strip()
    return " ".join(t.split())


def calls_today():
    if not LOG.exists():
        return 0
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-8))).date().isoformat()   # 無料枠は太平洋時間で日替わり
    return sum(1 for ln in LOG.read_text().splitlines() if ln.startswith(today))


def main(texts):
    from google import genai
    texts = [say_text(t) for t in texts if t.strip()][:MAX_PER_RUN]
    OUT.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    c = genai.Client(http_options={"api_version": "v1beta", "timeout": 60000, "retry_options": {"attempts": 1}})
    for t in texts:
        f = OUT / (hashlib.sha1(t.encode("utf-8")).hexdigest() + ".wav")
        if f.exists():
            print("あり", t)
            continue
        if calls_today() >= DAILY_SOFT_CAP:
            print("今日の上限の目安に達したので作りません")
            return
        t0 = time.time()
        try:
            it = c.interactions.create(model="gemini-3.8-flash-tts",
                                       input=[{"type": "user_input", "content": [{"type": "text", "text": t, "annotations": [{"type": "speech_metadata", "style": STYLE}]}]}],
                                       response_format={"type": "audio"}, generation_config={"speech_config": [{"voice": "Algieba"}]})
            f.write_bytes(base64.b64decode(it.output_audio.data))
            ok = "ok"
        except Exception as e:      # noqa: BLE001
            ok = "ERR " + type(e).__name__ + " " + str(e)[:200].replace(os.environ.get("GEMINI_API_KEY", "@@@"), "***")
        day = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-8))).date().isoformat()
        with LOG.open("a") as fh:
            fh.write(f"{day} {ok} {time.time() - t0:.1f}s {t[:30]}\n")
        print(ok, t)
        if ok != "ok":
            return


if __name__ == "__main__":
    main(sys.argv[1:])
