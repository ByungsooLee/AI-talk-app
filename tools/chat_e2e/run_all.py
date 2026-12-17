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
        p = subprocess.run([sys.executable, str(HERE / "chat_e2e.py"), str(sc), "--out", str(out)] + judge,
                           cwd=str(HERE), capture_output=True, text=True, timeout=400)
        d = json.loads((out / (sc.stem + ".json")).read_text())
        # 先頭 _ のキーは参考値（合否に入れない）
        fails = [k for k, v in d["auto"].items() if v is False and not str(k).startswith("_")]
        j = d.get("judge") or {}
        rows.append((sc.stem, r + 1, fails, j.get("pass"), j.get("scores")))
        bad = bad or bool(fails)
print("\n%-24s %-3s %-5s %-6s %s" % ("scenario", "run", "auto", "judge", "auto-fails"))
for n, r, f, jp, js in rows:
    print("%-24s %-3d %-5s %-6s %s" % (n, r, "PASS" if not f else "FAIL", {True: "PASS", False: "FAIL", None: "-"}[jp], ",".join(x.split("(")[0] for x in f)))
print("\nAUTO pass: %d/%d   judge pass: %d/%d" % (sum(1 for x in rows if not x[2]), len(rows), sum(1 for x in rows if x[3]), len(rows)))
sys.exit(1 if bad else 0)
