"""ヘッドレスの通し確認（手動実行。unittest の対象外）：
python3 tests/e2e_play.py [mock|gemini] [出力フォルダ]
語り → 台本キューの効果音 → 割り込み（物音検知＋発言）→ 返事 → 黙る → 戻りの一言 → 言いかけの行から台本の続き、を確かめる。
"""
import os
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
llm = sys.argv[1] if len(sys.argv) > 1 else "mock"
out = Path(sys.argv[2] if len(sys.argv) > 2 else ROOT / "e2e_out")
out.mkdir(parents=True, exist_ok=True)
_pf = ROOT / "run" / "passcode"
pw = os.environ.get("TEATENDER_PASSCODE") or (_pf.read_text().strip() if _pf.is_file() else "")
BASE = "http://127.0.0.1:8768"


def events(page):
    return page.evaluate("window.__tt.events()")


def wait_event(page, pred, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        for e in events(page):
            if pred(e):
                return e
        time.sleep(0.25)
    raise AssertionError("timeout waiting for event")


with sync_playwright() as p:
    b = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    ctx = b.new_context(viewport={"width": 1100, "height": 900}, record_video_dir=str(out / "video"), record_video_size={"width": 1100, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: print("PAGEERROR", e))
    page.goto(BASE + "/play?pass=" + pw)
    page.evaluate("""() => { localStorage.setItem('ttp_automic','0'); localStorage.setItem('ttp_llm','%s');
                     localStorage.setItem('ttp_voice','aida'); localStorage.setItem('ttp_replymode','prepared');
                     localStorage.setItem('ttp_script','future-song-now-01.json');
                     localStorage.setItem('ttp_window','4'); }""" % llm)
    page.reload()
    page.wait_for_selector("#script option", state="attached")
    page.click("#gear")
    page.screenshot(path=str(out / "01_setup_with_settings.png"))
    page.click("#gear")
    page.click("#startBtn")
    wait_event(page, lambda e: e["type"] == "speak")
    page.screenshot(path=str(out / "02_narrating.png"))
    # 台本キューの効果音（自動の番組開始ジングル以外）
    cue = wait_event(page, lambda e: e["type"] == "sfx" and e.get("source") not in ("auto",), timeout=120)
    print("script cue sfx:", cue)
    # 1回目：オープニングの問いかけ待ち（talking）で割り込む → return_line
    page.wait_for_function("() => window.__tt.state() === 'talking'", timeout=120000)
    st = page.evaluate("window.__tt.state()")
    print("state before barge:", st, "line", page.evaluate("window.__tt.S.curLine"))
    page.evaluate("window.__tt.onSpeechStart('button')")
    time.sleep(0.6)
    page.screenshot(path=str(out / "03_barge_in_listening.png"))
    page.evaluate("window.__tt.onUserText('その歌、学生のころ毎朝聞いてました', 'voice')")
    rep = wait_event(page, lambda e: e["type"] == "reply", timeout=60)
    print("reply:", rep)
    time.sleep(1.5)
    page.screenshot(path=str(out / "04_reply.png"))
    res = wait_event(page, lambda e: e["type"] == "resume", timeout=60)
    print("resume:", res)
    k = len(events(page))
    nxt = wait_event(page, lambda e: e["type"] == "line" and e["t"] > res["t"], timeout=60)
    print("next line after resume:", nxt)
    time.sleep(4)
    page.screenshot(path=str(out / "05_back_to_script.png"))
    ev = events(page)
    (out / "events.json").write_text(json.dumps(ev, ensure_ascii=False, indent=1))
    seq = [e["type"] for e in ev if e["type"] in ("line", "sfx", "bgm", "barge_in", "user_text", "reply", "resume", "speak")]
    print("sequence:", " > ".join(seq[:80]))
    barge = next(e for e in ev if e["type"] == "barge_in")
    print("barge_in at line", barge.get("line"), "| resumed line", nxt.get("line"))
    # 1回目は問いかけ（ask）の行での割り込み → return_line で次の区切りへ
    assert res.get("source") == "return_line" and nxt.get("line") == barge.get("line") + 1, "問いかけへの返事のあと return_line で次へ進んでいない"
    # 2回目：区切りの途中の行で割り込む → mid_return_line → 言いかけの行から言い直す
    page.wait_for_function(
        "() => window.__tt.state() === 'speaking' && window.__tt.S.speakingKind === 'line' && window.__tt.S.curLine === 7",
        timeout=90000,
    )
    page.evaluate("window.__tt.onSpeechStart('button')")
    time.sleep(0.4)
    page.evaluate("window.__tt.onUserText('いまは仕事で頑張ってます', 'voice')")
    rep2 = wait_event(page, lambda e: e["type"] == "reply" and e["t"] > nxt["t"], timeout=60)
    print("reply2:", rep2)
    # 会話を続ける（2往復目）
    time.sleep(0.3)
    while page.evaluate("window.__tt.state()") != "talking":
        time.sleep(0.2)
    page.evaluate("window.__tt.onUserText('でも褒められることは減りました', 'text')")
    rep3 = wait_event(page, lambda e: e["type"] == "reply" and e["t"] > rep2["t"], timeout=60)
    print("reply3 (2往復目):", rep3)
    res2 = wait_event(page, lambda e: e["type"] == "resume" and e["t"] > rep3["t"], timeout=60)
    print("resume2:", res2)
    nxt2 = wait_event(page, lambda e: e["type"] == "line" and e["t"] > res2["t"], timeout=60)
    print("next line after resume2:", nxt2)
    time.sleep(3)
    page.screenshot(path=str(out / "06_mid_segment_resume.png"))
    ev = events(page)
    (out / "events.json").write_text(json.dumps(ev, ensure_ascii=False, indent=1))
    assert res2.get("source") == "mid_return_line", res2
    assert nxt2.get("line") == 7, "言いかけの行（#7）から言い直していない"
    assert rep3.get("held") and rep2.get("held")
    print("E2E OK")
    ctx.close()
    b.close()
