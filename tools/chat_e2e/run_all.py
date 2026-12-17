#!/usr/bin/env python3
"""Run every scenario in scenarios/ through chat_e2e.py (real free LLM), then print a summary table.
usage: python3 run_all.py [--judge] [--repeat N] [--only substr]   exit code 1 if any AUTO check fails.
Needs GEMINI_API_KEY in the environment (never printed). Transcripts: transcripts/<scenario>[_rN].{json,md}"""
import json, os, subprocess, sys, pathlib
HERE = pathlib.Path(__file__).parent
rep = int(sys.argv[sys.argv.index("--repeat") + 1]) if "--repeat" in sys.argv else 1
only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
judge = ["--judge"] if "--judge" in sys.argv else []
rows = []; bad = False
for sc in sorted((HERE / "scenarios").glob("*.json")):
    if only and only not in sc.stem: continue
    for r in range(rep):
        out = HERE / "transcripts" / (f"run{r+1}" if rep > 1 else "")
        out.mkdir(parents=True, exist_ok=True)
        stem = sc.stem
        err_path = out / (stem + ".stderr.txt")
        try:
            p = subprocess.run(
                [sys.executable, str(HERE / "chat_e2e.py"), str(sc), "--out", str(out)] + judge,
                cwd=str(HERE), capture_output=True, text=True, timeout=400,
            )
        except subprocess.TimeoutExpired as e:
            err_path.write_text(
                "TIMEOUT\nstdout:\n%s\nstderr:\n%s\n" % (e.stdout or "", e.stderr or ""),
                encoding="utf-8",
            )
            rows.append((stem, r + 1, ["child_timeout"], None, None))
            bad = True
            continue
        if (p.stderr or "").strip():
            err_path.write_text(p.stderr, encoding="utf-8")
        elif p.returncode != 0 and (p.stdout or "").strip():
            err_path.write_text(p.stdout, encoding="utf-8")
        result_path = out / (stem + ".json")
        if p.returncode != 0 or not result_path.is_file():
            fails = ["child_fail"]
            if p.returncode != 0:
                fails.append("exit_%d" % p.returncode)
            if not result_path.is_file():
                fails.append("no_json")
            # 子が落ちても全体は止めない
            rows.append((stem, r + 1, fails, None, None))
            bad = True
            continue
        try:
            d = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception as e:
            err_path.write_text("bad_json: %s\n" % e, encoding="utf-8")
            rows.append((stem, r + 1, ["bad_json"], None, None))
            bad = True
            continue
        # 先頭 _ のキーは参考値（合否に入れない）
        fails = [k for k, v in (d.get("auto") or {}).items() if v is False and not str(k).startswith("_")]
        j = d.get("judge") or {}
        rows.append((stem, r + 1, fails, j.get("pass"), j.get("scores")))
        bad = bad or bool(fails)
print("\n%-24s %-3s %-5s %-6s %s" % ("scenario", "run", "auto", "judge", "auto-fails"))
for n, r, f, jp, js in rows:
    print("%-24s %-3d %-5s %-6s %s" % (n, r, "PASS" if not f else "FAIL", {True: "PASS", False: "FAIL", None: "-"}[jp], ",".join(x.split("(")[0] for x in f)))
print("\nAUTO pass: %d/%d   judge pass: %d/%d" % (sum(1 for x in rows if not x[2]), len(rows), sum(1 for x in rows if x[3]), len(rows)))
sys.exit(1 if bad else 0)
