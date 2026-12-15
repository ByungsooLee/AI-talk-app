#!/usr/bin/env python3
"""語りモード（台本＋効果音/BGM＋割り込み）をCLIで動かす。モック専用・ネットワーク接続なし。

  python3 run_narrator.py --script scripts/sample_narrator.md
  python3 run_narrator.py --script scripts/sample_narrator.md --interrupt-at 14 "賞味期限って過ぎてもすぐ危なくないの？"
  python3 run_narrator.py --list-lines          # 行番号（--interrupt-at の N）を確認
--interrupt-at N TEXT … N番目の行を話す直前にリスナーが割り込む。反応のあと、その N行目の頭から再開する。何回でも指定できる。
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from narrator import LocalFileBackend, MockBackend, NarratorSession, load_script  # noqa: E402
from narrator.cues import describe  # noqa: E402

DEFAULT_SCRIPT = Path(__file__).resolve().parent / "scripts" / "sample_narrator.md"


def list_lines(script):
    for s in script.segments:
        print(f"■ {s.title}  （話題: {s.topic}）")
        for ln in s.lines:
            tag = "【ピックアップ】" if ln.pickup else ("【上限超過・スキップ】" if ln.skipped else "")
            print(f"  #{ln.idx:02d} {tag}{ln.display[:70]}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="teatender 語りモード（モック専用）")
    ap.add_argument("--script", default=str(DEFAULT_SCRIPT))
    ap.add_argument("--interrupt-at", nargs=2, action="append", metavar=("N", "TEXT"), default=[],
                    help="N番目の行の直前にリスナーが割り込む（繰り返し可）")
    ap.add_argument("--backend", choices=["mock", "local"], default="mock", help="local: assets/ のプレースホルダー音に対応づける（鳴らしはしない）")
    ap.add_argument("--cpm", type=int, default=325, help="1分あたりの文字数（300〜350）")
    ap.add_argument("--list-lines", action="store_true")
    ap.add_argument("--no-control", action="store_true", help="judge却下デモ用の悪い例の候補を混ぜない")
    ap.add_argument("--export", choices=["shortform"], help="shortform: ショート動画用のカットシートとクリップ候補（曲の区間は削除）")
    ap.add_argument("--max-seconds", type=int, default=60, help="クリップの最大秒数（例: 60 / 90）")
    ap.add_argument("--session-log", help="割り込みのログ（JSON: [{at, text}] か {interrupts: [...]}）")
    ap.add_argument("--out", help="書き出し先（拡張子なし）。既定 exports/<台本名>_shortform")
    ap.add_argument("--no-marker", action="store_true", help="「ここでアプリ内の曲を追加」の目印を置かない")
    args = ap.parse_args(argv)
    script = load_script(args.script)
    if args.list_lines:
        return list_lines(script)
    if args.export == "shortform":
        return export_cmd(args)
    plan = {}
    for n, text in args.interrupt_at:
        plan.setdefault(int(n), []).append(text)
    backend = LocalFileBackend() if args.backend == "local" else MockBackend()
    s = NarratorSession(script, backend=backend, cpm=args.cpm, include_control=not args.no_control)
    print(f"# 語りモード（モック・APIなし）: {script.title}")
    print(f"# 見積り: {args.cpm}字/分 ／ バックエンド={backend.name} ／ 行数={len(script.lines)} ／ セグメント={len(script.segments)}")
    shown = 0
    cur_seg = None
    while True:
        for text in plan.pop(s.pos, []):
            print(f"\n── 割り込み @行#{s.pos}（{s.pointer()['segment']}）「{text}」 ──")
            r = s.interrupt(text)
            show_new(s, backend, shown)
            shown = len(backend.log)
            i = r["interrupt"]
            print(f"   ・判定: {i['class']}（{i['reason']}）／ 預かり: {'あり → ' + i['word'] if i['parked'] else 'なし'}"
                  + (f" ／ judge却下: {', '.join(x['plan'] + '[' + '・'.join(x['why']) + ']' for x in i['rejected'])}" if i["rejected"] else ""))
            print(f"   ・ホストの言葉（全文）: {i['reaction']}（間）{i['bridge']}")
            print(f"   ・戻り: 行#{i['resume_pos']} 「{i['resume_line']}」から再開\n")
        before = s.pos
        r = s.step()
        if r["kind"] == "done":
            break
        ln = script.lines[before] if before < len(script.lines) else None
        if ln is not None and ln.seg != cur_seg:
            cur_seg = ln.seg
            print(f"\n■ {script.segments[cur_seg].title}")
        if r["kind"] in ("line", "callback"):
            print(f"  #{before:02d}" + ("  ← ピックアップ（リスナーの一言を待つ。無言なら次へ）" if r.get("pickup") else
                                      ("  ← 預かった脱線の回収（closer）" if r["kind"] == "callback" else "")))
        show_new(s, backend, shown)
        shown = len(backend.log)
    show_new(s, backend, shown)
    for n, texts in plan.items():
        print(f"(注) 行#{n} は台本の範囲外のため、割り込み {texts} は実行しませんでした")
    print(f"\n# 終了。推定の長さ {s.engine.total_seconds:.0f}秒 ／ 割り込み {len(s.interrupts)}回 ／ 預かり残り {[p['word'] for p in s.parked]}"
          f" ／ ピックアップ使用 {dict(s.pickups_used)} ／ 実APIコール 0 ／ 推定費用 {s.totals['tin']}in/{s.totals['tout']}out tok（モックの見積り）")


def export_cmd(args):
    from narrator import export
    inter = [{"at": int(n), "text": t} for n, t in args.interrupt_at]
    if args.session_log:
        inter += export.load_session_log(args.session_log)
    data = export.export_shortform(args.script, inter, args.max_seconds, marker=not args.no_marker)
    out = args.out or str(Path(__file__).resolve().parent / "exports" / (Path(args.script).stem + "_shortform"))
    md, js = export.write(data, out)
    print(f"# ショート動画用に書き出しました（モック・APIなし）: {md} / {js}")
    print(f"# クリップ候補 {len(data['clips'])}本（最大{args.max_seconds}秒）／ 削除した曲の区間 {len(data['removed_music_spans'])} ／ "
          f"曲を除いた全体 {data['total_seconds']:.0f}秒")
    for c in data["clips"]:
        print(f"  {c['id']} {c['caption']} {c['seconds']:.0f}秒{'（カットあり）' if c['trimmed'] else ''} フック「{c['hook'][:30]}」")


def show_new(s, backend, shown):
    for l in backend.log[shown:]:
        print("   " + l)


if __name__ == "__main__":
    main()
