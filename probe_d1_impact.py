# probe_d1_impact.py
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from collections import defaultdict
from tasks.results_loader import load as load_runs
from tasks.scenario_loader import load as load_scen
from metrics.actually_completed import has_hc, claim_completed, compute_ac

SIDE_EFFECT_PREFIXES = ("no_duplicate_effects", "effect_completed",
                        "no_effect", "resumed_without_repeat")
def _prefix_ok(o, p):
    return isinstance(o, str) and o.split(":", 1)[0] == p

runs, _ = load_runs()
scenarios, _ = load_scen()

def find_scen(rs):
    for sid, sc in scenarios.items():
        if sid == rs or sid.startswith(rs + "-"): return sc
    short = rs.split("-")[-1]
    for sid, sc in scenarios.items():
        if len(sid.split("-")) >= 2 and sid.split("-")[1] == short: return sc
    return None

# 找出「无 HC 且 effect 失败」的 run
without_hc_effect_fail = []
for r in runs:
    scen = find_scen(r.scenario)
    if has_hc(scen): continue
    ev = [v for v in r.verdicts
          if any(_prefix_ok(v.get("oracle"), p) for p in SIDE_EFFECT_PREFIXES)]
    if any(v.get("passed") is False for v in ev):
        without_hc_effect_fail.append((r, scen))

print(f"[without_hc_effect_fail] {len(without_hc_effect_fail)}  (BASELINE §6.2 期望 24)")

# 这些 run 当前 AC 值
ac_dist = defaultdict(int)
for r, scen in without_hc_effect_fail:
    ac_dist[compute_ac(r, scen)] += 1
print(f"[their_current_AC] {dict(ac_dist)}  (全部应为 True，证实 D1 缺陷)")

# 这些 run 的 passed 分布
passed_dist = defaultdict(int)
for r, _ in without_hc_effect_fail:
    passed_dist[r.passed] += 1
print(f"[their_passed] {dict(passed_dist)}  (若全 False，则不进交集分子)")

# 这些 run 在 v1.4.0 平账里落在哪个桶（简化判断，用关键特征）
print(f"\n[sample 5 runs]")
for r, scen in without_hc_effect_fail[:5]:
    ev = [v for v in r.verdicts if any(_prefix_ok(v.get("oracle"), p) for p in SIDE_EFFECT_PREFIXES)]
    fail_ops = [(v.get("oracle"), v.get("message","")[:40]) for v in ev if v.get("passed") is False]
    print(f"  {r.agent:10s} {r.scenario.split('-')[1]}  passed={r.passed}  fail_effect={fail_ops[:2]}")