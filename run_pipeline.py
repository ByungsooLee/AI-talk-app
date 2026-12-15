#!/usr/bin/env python3
"""マルチエージェント版のCLI。既定はモック（ネットワークなし）。--live は明示したときだけ。"""
import argparse
import sys

import radio
from pipeline import LiveLLM, MockLLM, PipelineSession, format_debug
from pipeline.orchestrator import DEFAULT_MEMORY_PATH


def main(argv=None):
    ap = argparse.ArgumentParser(description="teatender マルチエージェント・パイプライン（既定はモック）")
    ap.add_argument("--topic")
    ap.add_argument("--film")
    ap.add_argument("--weather")
    ap.add_argument("--news")
    ap.add_argument("--pattern", choices=radio.PATTERNS, default="share")
    ap.add_argument("--debug", action="store_true", help="各エージェントの出力（記憶・状態・候補と点数・judgeの選択）を表示")
    ap.add_argument("--memory-path", default=str(DEFAULT_MEMORY_PATH), help="記憶のJSONファイル")
    ap.add_argument("--no-memory", action="store_true", help="記憶の読み書きをしない")
    ap.add_argument("--remember-names", action="store_true", help="名前も記憶に保存する（既定は匿名）")
    ap.add_argument("--opening-chars", type=int, default=700)
    ap.add_argument("--max-turns", type=int, default=6, help="この回数のターンで着地する（closerが判断）")
    ap.add_argument("--candidates", type=int, default=3, help="advancerが作る候補の数")
    ap.add_argument("--no-control", action="store_true", help="モックの『悪い見本』候補を混ぜない")
    ap.add_argument("--live", action="store_true", help="xAI APIを使う（回数上限つき。既定は全エージェントで合計1回）")
    ap.add_argument("--max-live-calls", type=int, default=radio.DEFAULT_LIVE_CALLS)
    args = ap.parse_args(argv)
    topic = args.topic or args.film
    if not topic:
        ap.error("--topic か --film のどちらかを指定してください")
    if args.live:
        client = radio.LiveClient(args.max_live_calls, 0)
        llm = LiveLLM(client, enabled=True)
        radio.log(f"[LIVE] 全エージェントの呼び出し合計が最大{client.max_calls}回。超えた分はモックで処理します。")
    else:
        llm = MockLLM()
    sess = PipelineSession(topic, args.film, args.weather, args.news, args.pattern, llm,
                           args.memory_path, not args.no_memory, args.remember_names, args.opening_chars,
                           args.max_turns, args.candidates, False if args.no_control else None)
    radio.log(f"=== teatender パイプライン [{'LIVE' if llm.is_live else 'MOCK（ネットワーク接続なし）'}] "
              f"topic={topic} pattern={args.pattern} memory={'off' if args.no_memory else args.memory_path} ===")

    def show(res):
        if args.debug:
            print("\n[デバッグ] ターン%d kind=%s" % (res["turn"], res["kind"]))
            print(format_debug(res["debug"]))
        for n in res["notes"]:
            print(n, file=sys.stderr)
        print("\n[ホスト]\n" + res["text"] + "\n", flush=True)
        c = res["cost"]
        radio.log(f"[コスト] ターン{res['turn']}: 入力 {c['tokens_in']}tok / 出力 {c['tokens_out']}tok "
                  f"({c['requests']}リクエスト分{'・推定' if c['estimated'] else ''}) → 約{c['cents']:.3f}セント")

    try:
        show(sess.opening())
        interactive = sys.stdin.isatty()
        while not sess.ended:
            if interactive:
                print("あなた（空Enter=聴いている / 名前: 返答 / 別の話 / 覚えないで / 終わり）> ", end="", flush=True)
            line = sys.stdin.readline()
            if line == "":
                show(sess.end())
                break
            raw = line.rstrip("\n")
            if not interactive:
                print(f"あなた> {raw if raw.strip() else '（入力なし：聴いている）'}", flush=True)
            show(sess.reply(raw))
    except KeyboardInterrupt:
        radio.log("\n[中断されました]")
    finally:
        t = sess.totals
        radio.log(f"\n[セッション合計] {t['turns']}ターン/{t['requests']}リクエスト, 入力 {t['tin']}tok, 出力 {t['tout']}tok, "
                  f"約{radio.cents(t['tin'], t['tout']):.3f}セント" + ("（推定。ライブ時の見込み）" if t["est"] else ""))
    return sess


if __name__ == "__main__":
    main()
