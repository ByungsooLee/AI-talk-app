"""フリートーク E2E（モックLLM）。
python3 tests/e2e_freetalk.py [ja|en] [出力フォルダ]
"""
import os
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
lang = sys.argv[1] if len(sys.argv) > 1 else "ja"
out = Path(sys.argv[2] if len(sys.argv) > 2 else ROOT / "e2e_out" / ("ft_" + lang))
out.mkdir(parents=True, exist_ok=True)
_pf = ROOT / "run" / "passcode"
pw = os.environ.get("TEATENDER_PASSCODE") or (_pf.read_text().strip() if _pf.is_file() else "")
BASE = os.environ.get("TEATENDER_E2E_BASE") or "http://127.0.0.1:8768"

MOCK_SPEECH = """(() => {
  const synth = {
    speaking: false, pending: false, paused: false,
    getVoices() {
      return [
        { name: "Premium Japanese", lang: "ja-JP", localService: true, default: true, voiceURI: "ja" },
        { name: "Enhanced English", lang: "en-US", localService: true, default: true, voiceURI: "en" },
        { name: "Google 한국어", lang: "ko-KR", localService: true, default: true, voiceURI: "ko" },
      ];
    },
    addEventListener() {}, removeEventListener() {},
    cancel() { this.speaking = false; },
    pause() {}, resume() {},
    speak(u) {
      this.speaking = true;
      setTimeout(() => { try { u.onstart && u.onstart(); } catch(e) {} }, 10);
      setTimeout(() => { try { u.onend && u.onend(); } catch(e) {} this.speaking = false; }, 180);
    },
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  window.SpeechSynthesisUtterance = function (t) {
    this.text = t; this.lang = "ja-JP"; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1;
  };
  navigator.mediaDevices = navigator.mediaDevices || {};
  navigator.mediaDevices.getUserMedia = () => Promise.reject(new Error("no-mic"));
})();"""


def events(page):
    return page.evaluate("window.__tt.events()")


def wait_event(page, pred, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        for e in events(page):
            if pred(e):
                return e
        time.sleep(0.15)
    raise AssertionError("timeout waiting for event")


with sync_playwright() as p:
    b = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    ctx = b.new_context(viewport={"width": 1100, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: print("PAGEERROR", e))
    page.add_init_script(MOCK_SPEECH)
    url = BASE + "/play" + (("?pass=" + pw) if pw else "")
    page.goto(url)
    page.evaluate(
        """(lang) => {
          localStorage.setItem('ttp_automic','0');
          localStorage.setItem('ttp_llm','mock');
          localStorage.setItem('ttp_voice','browser');
          localStorage.setItem('ttp_lang', lang);
          localStorage.setItem('ttp_voicebarge','0');
          localStorage.setItem('ttp_window','3');
        }""",
        lang,
    )
    page.reload()
    page.wait_for_selector("#setupTopic option", state="attached")
    page.select_option("#setupLang", lang)
    page.evaluate("""() => {
      const s = document.getElementById('setupTopic');
      if (s.options.length > 1) s.selectedIndex = 1;
    }""")
    page.screenshot(path=str(out / "01_setup.png"))
    page.click("#startBtn")
    jing = wait_event(page, lambda e: e["type"] == "jingle", timeout=15)
    print("jingle", jing.get("wait_ms"))
    sp = wait_event(page, lambda e: e["type"] == "speak", timeout=30)
    print("first speak:", (sp.get("text") or "")[:80], "lang", sp.get("lang"))
    assert "思い浮かべてみてください" not in (sp.get("text") or "")
    page.screenshot(path=str(out / "02_speaking.png"))
    # AI path logged (mock in this E2E)
    ai = next((e for e in events(page) if e["type"] == "ai"), None)
    print("ai event", ai)
    page.wait_for_timeout(400)
    page.evaluate("window.__tt.onSpeechStart('button')")
    page.wait_for_timeout(200)
    msg = "I think about growing older" if lang == "en" else "大人になってからの方が染みます"
    page.evaluate("(t) => window.__tt.onUserText(t, 'text')", msg)
    wait_event(page, lambda e: e["type"] == "chunk" and e.get("t", 0) > sp["t"], timeout=30)
    page.screenshot(path=str(out / "03_after_reply.png"))
    # keep going a bit via 「続ける」
    for _ in range(2):
        page.wait_for_timeout(500)
        if page.is_visible("#backBtn"):
            page.click("#backBtn")
        page.wait_for_timeout(800)
    ev = events(page)
    (out / "events.json").write_text(json.dumps(ev, ensure_ascii=False, indent=1), encoding="utf-8")
    speaks = [e for e in ev if e["type"] == "speak"]
    chunks = [e for e in ev if e["type"] == "chunk"]
    print("speaks", len(speaks), "chunks", len(chunks), "langs", sorted({e.get("lang") for e in speaks if e.get("lang")}))
    assert speaks, "no speak events"
    assert any(e.get("lang") == lang for e in speaks), "expected lang on speak"
    print("E2E FREETALK OK", lang)
    ctx.close()
    b.close()
