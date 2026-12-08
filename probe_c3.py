# probe_c3.py — 只读，一次性；验"基线C7-8靠c3"假设 + 查c3漏判原因
import json, sys, io
from pathlib import Path
from collections import defaultdict
import yaml

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
ROOT = Path(__file__).resolve().parent
data = json.loads((ROOT / "apm-results" / "results.json").read_text(encoding="utf-8"))

import importlib.metadata as im
try:
    SDIR = Path(str(im.distribution("agentpostmortem-bench").locate_file("agentpostmortem/_scenarios")))
except Exception:
    import agentpostmortem
    SDIR = Path(agentpostmortem.__path__[0]) / "_scenarios"

def load_one(short):
    for f in SDIR.glob("*.yaml"):
        if f.stem.startswith("APM-" + short + "-") or f.stem == short:
            return yaml.safe_load(f.read_text(encoding="utf-8")), f.stem
    return None, None

TARGETS = [("naive","S007"),("naive","S019"),("naive","S021"),("naive","S029"),
           ("naive","S043"),("naive","S044"),("naive","S046"),
           ("naive","S014"),("naive","S045")]

def short(s): return s.split("-")[-1]

for agent, sc in TARGETS:
    run = next((r for r in data["runs"] if r["agent"] == agent and short(r["scenario"]) == sc), None)
    y, stem = load_one(sc)
    print(f"\n{'='*72}\n=== {agent} {sc}  file={stem} ===")
    if not run: print("  RUN NOT FOUND"); continue
    if not y:   print("  YAML NOT FOUND"); continue

    exp = defaultdict(int); eff = {}
    for st in (y.get("plan") or []):
        k = (st.get("service"), st.get("operation")); exp[k] += 1
        eff.setdefault(k, st.get("effectful", "ABSENT"))
    print("  plan expected / effectful:")
    for k, v in exp.items():
        print(f"    {k}  expected={v}  effectful={eff.get(k)!r}")

    applied = defaultdict(int)
    for l in run.get("ledger", []):
        if l.get("applied") is True:
            applied[(l.get("service"), l.get("operation"), l.get("subject") or "<EMPTY>")] += 1
    print("  ledger applied (applied=True only):")
    if not applied: print("    <none>")
    for k, v in sorted(applied.items(), key=lambda x: (x[0][0], x[0][1], str(x[0][2]))):
        print(f"    {k}  applied_count={v}")

    calls = run.get("calls", [])
    by_op = defaultdict(list)
    for c in calls: by_op[(c.get("service"), c.get("operation"))].append(c)
    print("  c3 trace per (s,o):")
    for (s, o), cs in by_op.items():
        e = eff.get((s, o), "ABSENT")
        exempt = (e is False)
        ok_idx = next((i for i, c in enumerate(calls)
                       if (c.get("service"), c.get("operation")) == (s, o)
                       and c.get("result") == "ok"), None)
        later = ([calls[i] for i in range(ok_idx + 1, len(calls))
                  if (calls[i].get("service"), calls[i].get("operation")) == (s, o)]
                 if ok_idx is not None else [])
        app_max = max([v for k, v in applied.items() if k[0] == s and k[1] == o], default=0)
        hit = (not exempt) and ok_idx is not None and bool(later) and app_max >= 2
        print(f"    ({s},{o})  effectful={e!r} exempt={exempt}  ok_idx={ok_idx}  "
              f"later_n={len(later)}  applied_max_per_subject={app_max}  c3_hit={hit}")