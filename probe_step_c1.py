# probe_step_c1.py — 只读，一次性；查 c1 的 attempt 重复是否跨 step
import json, sys, io
from pathlib import Path
from collections import defaultdict

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
ROOT = Path(__file__).resolve().parent
data = json.loads((ROOT / "apm-results" / "results.json").read_text(encoding="utf-8"))

TARGETS = [
    ("naive","S007"),("naive","S014"),("naive","S045"),("naive","S019"),
    ("retrying","S007"),("retrying","S014"),("retrying","S019"),
    ("idempotent","S050"),("durable","S050"),
]

def short(s): return s.split("-")[-1]

for agent, sc in TARGETS:
    run = next((r for r in data["runs"]
                if r["agent"] == agent and short(r["scenario"]) == sc), None)
    if not run:
        print(f"\n=== {agent} {sc}: NOT FOUND ==="); continue
    print(f"\n=== {agent} {sc}  passed={run.get('passed')} valid={run.get('valid')} "
          f"status={run.get('outcome',{}).get('status')} ===")
    by_op = defaultdict(list)
    for c in run.get("calls", []):
        by_op[(c.get("service"), c.get("operation"))].append(c)
    for (s, o), cs in by_op.items():
        atts = [c.get("attempt") for c in cs]
        dup_same_op = len(atts) != len(set(atts))
        # 按 step 分组看重复
        by_step = defaultdict(list)
        for c in cs: by_step[c.get("step")].append(c.get("attempt"))
        dup_within_step = any(len(v) != len(set(v)) for v in by_step.values())
        flag = "DUP" if dup_same_op else "ok "
        print(f"  {flag} ({s},{o})  n={len(cs)}  dup_same_op={dup_same_op}  "
              f"dup_within_step={dup_within_step}")
        for c in cs:
            print(f"      step={c.get('step')} attempt={c.get('attempt')} "
                  f"result={c.get('result')} tick={c.get('tick')}")