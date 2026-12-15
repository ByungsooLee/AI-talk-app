"""Notion 台本DB の JSON 台本（teatender 台本DB の本文コードブロック）を、語りモードの Script に変換するアダプター。

JSON の形（Muse向けガイドのテンプレート）:
  id, title, match, narrator, length_sec,
  segments[{seg_id, label, lines[], ask, return_line, mid_return_line(任意), cues[{at, type, mood}], humor_basis[]}],
  closing{callback_seg, lines}, avoid

方針: いったん既存の台本マークダウン（**見出し** / [BGM: …] / [効果音: …]）に書き直して narrator.script.parse に通す。
そのうえで、
  - ピックアップ行（リスナーの一言を待つ行）は JSON の ask の行だけにする（正規表現の推定は使わない）
  - 各セグメントに return_line（問いかけ＝区切りの最後への返事のあと）と mid_return_line（区切りの途中で割り込まれたあと・任意）を持たせる
使えるのは 状態=使用OK の台本だけ。状態は Notion から書き出すときに作る manifest.json（または各JSONの status）で判定する。
cues[].at は、そのセグメントの lines の何行目か（1始まり）。範囲外は最後の行に付ける。
"""
import json
from pathlib import Path

APPROVED = "使用OK"
MANIFEST = "manifest.json"

from .script import derive_topic, parse

CUE_TAG = {"bgm": "BGM", "sfx": "効果音", "se": "効果音"}


def _clean(text):
    # 見出し記法やキュー記法と衝突する文字を外す
    return str(text or "").replace("**", "").replace("[", "［").replace("]", "］").strip()


def validate(data):
    """足りない項目を文字列のリストで返す（空なら OK）。"""
    errs = []
    if not isinstance(data, dict):
        return ["JSONオブジェクトではありません"]
    for k in ("id", "title", "segments"):
        if not data.get(k):
            errs.append(f"{k} がありません")
    for i, s in enumerate(data.get("segments") or []):
        if not s.get("seg_id"):
            errs.append(f"segments[{i}].seg_id がありません")
        if not isinstance(s.get("lines"), list) or not s.get("lines"):
            errs.append(f"segments[{i}].lines が空です")
        for c in s.get("cues") or []:
            if str(c.get("type", "")).lower() not in CUE_TAG:
                errs.append(f"segments[{i}].cues の type が不明: {c.get('type')}")
    return errs


def to_markdown(data):
    out = [f"**{_clean(data['title'])}**", "", "---", ""]
    for seg in data["segments"]:
        lines = [_clean(l) for l in seg.get("lines") or [] if _clean(l)]
        cues_at = {}
        for c in seg.get("cues") or []:
            try:
                at = int(c.get("at") or 1)
            except (TypeError, ValueError):
                at = 1
            at = max(1, min(at, len(lines)))
            tag = CUE_TAG.get(str(c.get("type", "")).lower())
            if tag:
                cues_at.setdefault(at, []).append(f"[{tag}: {_clean(c.get('mood')) or '雰囲気'}]")
        out.append(f"**{_clean(seg.get('label') or seg['seg_id'])}**")
        for n, l in enumerate(lines, 1):
            out.append("".join(cues_at.get(n, [])) + l)
        if seg.get("ask"):
            out.append(_clean(seg["ask"]))
        out.append("")
    closing = data.get("closing") or {}
    if closing.get("lines"):
        out.append("**クロージング**")
        out.extend(_clean(l) for l in closing["lines"] if _clean(l))
    return "\n".join(out) + "\n"


def parse_json_script(data):
    errs = validate(data)
    if errs:
        raise ValueError("台本JSONが不正です: " + " / ".join(errs))
    script = parse(to_markdown(data))
    script.source_id = data["id"]
    body = script.segments[:len(data["segments"])]
    for seg, src in zip(body, data["segments"]):
        seg.seg_id = src["seg_id"]
        # 話題名はセグメント label を優先（語の途中で切らない）
        label = _clean(src.get("label") or src.get("seg_id") or seg.title)
        seg.topic = derive_topic(label, seg.kind)
        seg.return_line = _clean(src.get("return_line"))
        seg.mid_return_line = _clean(src.get("mid_return_line"))
        ask = _clean(src.get("ask"))
        for ln in seg.lines:
            ln.pickup = bool(ask) and ln.raw == ask
            ln.skipped = False
    return script


def load_json_script(path):
    return parse_json_script(json.loads(Path(path).read_text(encoding="utf-8")))


def load_manifest(directory):
    """manifest.json の {ファイル名: エントリ}。無ければ空。"""
    p = Path(directory) / MANIFEST
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(e.get("file")): e for e in data.get("scripts") or [] if e.get("file")}


def script_status(directory, name, data=None):
    """manifest の状態を優先。無ければ JSON の status。どちらも無ければ「不明」。"""
    m = load_manifest(directory).get(name)
    if m and m.get("status"):
        return str(m["status"])
    if isinstance(data, dict) and data.get("status"):
        return str(data["status"])
    return "不明"


def list_json_scripts(directory, include_unapproved=False):
    """(ファイル名, タイトル, 状態) のリスト。既定では 状態=使用OK だけ。読めない・不正なファイルは飛ばす。"""
    out = []
    d = Path(directory)
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.json")):
        if p.name == MANIFEST:
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if validate(data):
            continue
        st = script_status(d, p.name, data)
        if st == APPROVED or include_unapproved:
            out.append((p.name, str(data["title"]), st))
    return out
