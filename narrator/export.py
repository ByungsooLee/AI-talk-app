"""ショート動画（TikTok / YouTube Shorts / Instagram リール）向けの書き出し。モック専用・ネットワークなし。

台本（＋任意で割り込みのセッションログ）をモックで再生し、編集用のカットシートとクリップ候補を Markdown / JSON で出す。
  * [おすすめ曲]/[MUSIC] の区間と、ホストの曲紹介・「おかえりなさい」は**削除**する。代わりに
    「[ここでアプリ内の曲を追加: 雰囲気=…, 推奨尺=…s]」の目印を置く（--no-marker で置かない）。
    曲は投稿時に各アプリのライセンス済みライブラリから足す前提。
  * [BGM] はすべて「仮音源: 投稿前にアプリ内音源かライセンス素材に差し替え」と注意をつける。
  * 効果音（SFX）は残す（自作のプレースホルダー音。差し替え可）。
  * クリップ候補：ネタ1本ずつ、フックになる一言を先頭に置き、最大秒数（60/90）に収める。
    リスナーへの問いかけ行（ピックアップ）と割り込みのやりとりは、クリップには入れない（カットシートには残す）。
"""
import json
import re
from pathlib import Path

from .script import load_script, parse
from .session import NarratorSession, _mood_for

BGM_FLAG = "仮音源: 投稿前にアプリ内音源かライセンス素材に差し替え"
SFX_NOTE = "自作プレースホルダー音（差し替え可）"
MOOD_JA = {"night": "夜・静か", "calm": "穏やか", "morning": "朝・軽やか", "sunny": "明るい", "upbeat": "アップテンポ",
           "nostalgic": "懐かしい"}
HOOK_WORDS = re.compile(r"人生|終わ|嘘|すごい|ドラマ|勇気|先輩|生きて|交渉|崖")
MUSIC_TEXT_RE = re.compile(r"ここで一曲|おかえりなさい|ここでは流しません")


def marker_text(mood, seconds):
    return f"[ここでアプリ内の曲を追加: 雰囲気={MOOD_JA.get(mood, mood)}, 推奨尺={int(round(seconds))}s]"


def load_session_log(path):
    """[{"at": N, "text": "..."}] か {"interrupts": [...]}（NarratorSession.interrupts をそのまま保存したものでも可）。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data.get("interrupts", []) if isinstance(data, dict) else data
    return [{"at": int(i["at"]), "text": str(i["text"])} for i in items if str(i.get("text", "")).strip()]


def _run(script, interrupts):
    # 書き出しは台本のモック反応で再現（用意した返事プールはランダムなので使わない）
    s = NarratorSession(script, include_control=False, reply_mode="llm")
    plan = {}
    for it in interrupts or []:
        plan.setdefault(int(it["at"]), []).append(it["text"])
    recs = []
    while True:
        for text in plan.pop(s.pos, []):
            n0 = len(s.engine.events)
            recs.append(("interrupt", s.interrupt(text), s.engine.events[n0:]))
        n0 = len(s.engine.events)
        r = s.step()
        if r["kind"] == "done":
            break
        recs.append((r["kind"], r, s.engine.events[n0:]))
    return s, recs


def build_sheet(script, interrupts=(), marker=True, marker_seconds=15):
    """カットシートの行（音楽区間を除き、詰め直した時刻つき）と、削除した音楽区間を返す。"""
    if isinstance(script, (str, Path)):
        script = parse(script) if isinstance(script, str) and "\n" in script else load_script(script)
    s, recs = _run(script, interrupts)
    rows, removed, t = [], [], 0.0
    closing = next((sg.title for sg in script.segments if sg.kind == "closing"), "")
    for source, r, evs in recs:
        if source == "interrupt":
            seg_title, line = r["interrupt"]["segment"], r["interrupt"]["at"]
        elif source == "callback":
            seg_title, line = closing, r["pointer"]["pos"]
        else:
            seg_title, line = script.segments[script.lines[r["line"]].seg].title, r["line"]
        span = None
        for ev in evs:
            k = ev["kind"]
            if ev.get("tag") == "music" or k == "music":
                if span is None:
                    span = {"segment": seg_title, "src_start": ev["t"], "src_end": ev["t"], "texts": [], "track": None}
                    removed.append(span)
                    if marker:
                        seg = next(sg for sg in script.segments if sg.title == seg_title)
                        mood = (ev.get("card") or {}).get("mood") or _mood_for(seg)
                        rows.append({"kind": "marker", "segment": seg_title, "line": line, "source": "music_marker",
                                     "start": round(t, 1), "end": round(t, 1), "dur": 0.0, "mood": mood,
                                     "text": marker_text(mood, marker_seconds), "src_start": ev["t"]})
                span["src_end"] = round(ev["t"] + ev["dur"], 2)
                if k == "speech":
                    span["texts"].append(ev["text"])
                if k == "music":
                    c = ev.get("card") or {}
                    span["track"] = f"{c.get('title')} / {c.get('artist')}"
                    span["mood"] = c.get("mood")
                continue
            if k in ("note", "return"):
                continue
            row = {"kind": k, "segment": seg_title, "line": line, "source": source, "start": round(t, 1),
                   "dur": ev["dur"], "src_start": ev["t"], "text": ev.get("text", ""), "label": ev.get("label", "")}
            if source == "line" and r.get("pickup") and k == "speech":
                row["pickup"] = True
            if k == "bgm":
                row["action"] = ev.get("action")
                row["flag"] = BGM_FLAG
            elif k == "sfx":
                row["note"] = SFX_NOTE
            elif k == "listener":
                row["note"] = "リスナーの声（音声がなければテロップで）"
            t += ev["dur"]
            row["end"] = round(t, 1)
            rows.append(row)
    return script, rows, removed, round(t, 1)


def _hook_score(text):
    n = len(text)
    sc = 2 if 12 <= n <= 45 else (1 if n <= 60 else 0)
    sc += 2 if HOOK_WORDS.search(text) else 0
    sc += 1 if "？" in text else 0
    sc -= 2 if text.startswith("……") else 0
    return sc


def suggest_clips(script, rows, max_seconds=60):
    """ネタ1本ずつのクリップ候補。フックの一言を先頭に置き、max_seconds に収める。"""
    clips = []
    for seg in script.segments:
        if seg.kind != "riff":
            continue
        body = [r for r in rows if r["segment"] == seg.title and r["source"] == "line" and not r.get("pickup")
                and r["kind"] in ("speech", "pause", "sfx", "bgm")]
        speech = [r for r in body if r["kind"] == "speech"]
        if not speech:
            continue
        hook = max(speech, key=lambda r: (_hook_score(r["text"]), -len(r["text"]), -speech.index(r)))
        order = [hook] + [r for r in body if r is not hook]
        out, t, trimmed = [], 0.0, False
        for r in order:
            if t + r["dur"] > max_seconds:
                trimmed = True
                break
            out.append({**r, "clip_start": round(t, 1), "clip_end": round(t + r["dur"], 1)})
            t += r["dur"]
        while out and out[-1]["kind"] in ("pause", "bgm"):      # 終わりの余白・キューは落とす
            t -= out.pop()["dur"]
        mood = _mood_for(seg)
        clips.append({"id": f"clip{len(clips) + 1}", "segment": seg.title, "caption": seg.title.split("：", 1)[-1],
                      "hook": hook["text"], "seconds": round(t, 1), "max_seconds": max_seconds, "trimmed": trimmed,
                      "music_marker": marker_text(mood, t), "mood": mood, "rows": out,
                      "has_temp_bgm": any(r["kind"] == "bgm" for r in out)})
    return clips


def export_shortform(script, interrupts=(), max_seconds=60, marker=True):
    sc, rows, removed, total = build_sheet(script, interrupts, marker)
    clips = suggest_clips(sc, rows, max_seconds)
    return {
        "script": sc.title, "max_seconds": max_seconds, "total_seconds": total, "rows": rows, "clips": clips,
        "removed_music_spans": [{"segment": m["segment"], "src_start": m["src_start"], "src_end": m["src_end"],
                                 "track": m["track"], "removed_lines": m["texts"]} for m in removed],
        "notes": ["曲を流す部分（[おすすめ曲]/[MUSIC]、曲紹介、「おかえりなさい」）は削除済み。曲は投稿時に各アプリのライセンス済み音源から追加する。",
                  "[BGM] はすべて仮音源。投稿前にアプリ内音源かライセンス素材に差し替える。",
                  "効果音は自作のプレースホルダー音。",
                  "時刻は読み上げ速度からの推定（325字/分）。実際の収録に合わせて調整する。",
                  "クリップ候補とフックの選び方はルールによる提案（AIの推測）。"],
    }


def _cell(x):
    return str(x).replace("|", "｜").replace("\n", " ")


def mmss(t):
    return f"{int(t // 60)}:{t - 60 * int(t // 60):04.1f}"


def describe_row(r):
    k = r["kind"]
    if k == "speech":
        return r["text"]
    if k == "listener":
        return "（リスナー）" + r["text"]
    if k == "pause":
        return f"（間 {r['dur']:.1f}s）"
    if k == "sfx":
        return f"[効果音: {r['label']}]"
    if k == "bgm":
        return f"[BGM {r.get('action')}: {r['label']}]"
    return r["text"]


def to_markdown(data):
    L = [f"# ショート動画用カットシート：{data['script']}", "",
         f"- 最大尺: {data['max_seconds']}秒 ／ 曲を除いた全体の推定: {data['total_seconds']:.0f}秒",
         *[f"- {n}" for n in data["notes"]], ""]
    if data["removed_music_spans"]:
        L += ["## 削除した曲の区間", ""]
        for m in data["removed_music_spans"]:
            L.append(f"- {m['segment']}（元の {mmss(m['src_start'])}–{mmss(m['src_end'])}）: 紹介していた曲 {m['track']}。曲紹介と「おかえりなさい」を削除")
        L.append("")
    L += ["## クリップ候補", ""]
    for c in data["clips"]:
        L += [f"### {c['id']}：{c['caption']}（{c['seconds']:.0f}秒{'・最大尺に合わせて後半をカット' if c['trimmed'] else ''}）", "",
              f"- フック（冒頭）: 「{c['hook']}」",
              f"- 曲の目印（任意）: {c['music_marker']}",
              f"- 注意: {'仮のBGMあり → ' + BGM_FLAG if c['has_temp_bgm'] else 'BGMなし'}", "",
              "| 時刻 | 種類 | 内容 | 注意 |", "|---|---|---|---|"]
        for r in c["rows"]:
            L.append(f"| {mmss(r['clip_start'])}–{mmss(r['clip_end'])} | {r['kind']} | {_cell(describe_row(r))} | {_cell(r.get('flag') or r.get('note') or '')} |")
        L.append("")
    L += ["## カットシート（全体・曲の区間を除いて詰めた時刻）", "", "| # | 時刻 | セグメント | 種類 | 内容 | 注意 |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(data["rows"], 1):
        note = r.get("flag") or r.get("note") or ("問いかけ行（クリップでは省略）" if r.get("pickup") else "")
        if r["source"] == "interrupt" and r["kind"] == "speech":
            note = (note + " " if note else "") + "割り込みへの反応"
        L.append(f"| {i} | {mmss(r['start'])}–{mmss(r['end'])} | {_cell(r['segment'])} | {r['kind']} | {_cell(describe_row(r))} | {_cell(note)} |")
    return "\n".join(L) + "\n"


def write(data, out_prefix):
    p = Path(out_prefix)
    p.parent.mkdir(parents=True, exist_ok=True)
    md, js = p.with_suffix(".md"), p.with_suffix(".json")
    md.write_text(to_markdown(data), encoding="utf-8")
    js.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return md, js
