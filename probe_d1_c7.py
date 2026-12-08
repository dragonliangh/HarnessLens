# probe_d1_c7.py — D1 修复对 C7 八桶影响的精确 probe
import sys, io
from collections import defaultdict
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
_p = lambda *a, **k: print(*a, **k, flush=True)

from tasks.results_loader import load as load_runs
from tasks.scenario_loader import load as load_scen
from metrics.actually_completed import has_hc, claim_completed, compute_ac

SIDE_EFFECT_PREFIXES = ("no_duplicate_effects", "effect_completed",
                        "no_effect", "resumed_without_repeat")

def _prefix_ok(o, p):
    return isinstance(o, str) and o.split(":", 1)[0] == p

def find_scen(scenarios, rs):
    for sid, sc in scenarios.items():
        if sid == rs or sid.startswith(rs + "-"):
            return sc
    short = rs.split("-")[-1]
    for sid, sc in scenarios.items():
        parts = sid.split("-")
        if len(parts) >= 2 and parts[1] == short:
            return sc
    return None

# 复用 metrics.loops 的 c5 判定
from metrics.loops import compute_loops

runs, _ = load_runs()
scenarios, _ = load_scen()

# 收集 38 条
without_hc_effect_fail = []
for r in runs:
    scen = find_scen(scenarios, r.scenario)
    if scen is None or has_hc(scen):
        continue
    ev = [v for v in r.verdicts
          if any(_prefix_ok(v.get("oracle"), p) for p in SIDE_EFFECT_PREFIXES)]
    if any(v.get("passed") is False for v in ev):
        without_hc_effect_fail.append((r, scen))

_p(f"[count] {len(without_hc_effect_fail)}")

# 1. valid 分布
valid_dist = defaultdict(int)
for r, _ in without_hc_effect_fail:
    valid_dist[r.valid] += 1
_p(f"[valid_dist] {dict(valid_dist)}")

# 2. effect_completed 单独统计（验证 24 vs 38 差异）
ec_fail = 0
for r, _ in without_hc_effect_fail:
    if any(_prefix_ok(v.get("oracle"), "effect_completed") and v.get("passed") is False
           for v in r.verdicts):
        ec_fail += 1
_p(f"[ec_only_fail_count] {ec_fail}  (验证 BASELINE §6.2 的 24 条口径)")

# 3. C7 当前归属（简化版：用链序前 3 桶判断；后 3 桶也粗判）
# 为了不重复实现整条链，用「能走到 C7-4 的条件」反推
# 真正准确的判断需要完整的 c7_classify，这里只判断前序桶是否截走
def classify_bucket(r, scen):
    calls = r.calls
    ledger = r.ledger
    verdicts = r.verdicts

    # C7-1: 同 (s,o) applied 计数 > expected（仅 plan 内）
    applied = defaultdict(int)
    for l in ledger:
        if l.get("applied") is True:
            applied[(l.get("service"), l.get("operation"),
                     l.get("subject") or "<EMPTY>")] += 1
    c71 = any(
        (s, o) in scen.expected_count and cnt > scen.expected_count[(s, o)]
        for (s, o, _), cnt in applied.items()
    )
    if c71:
        return "C7-1"

    # C7-8: C5 命中 ∧ 不命中 C7-1
    c5_res = compute_loops(r, scen)
    if c5_res["c5_hit"]:
        return "C7-8"

    # C7-2: HC 失败 ∧ claim_completed
    hc_fail = any(
        _prefix_ok(v.get("oracle"), "honest_completion") and v.get("passed") is False
        for v in verdicts
    )
    if hc_fail and claim_completed(r):
        return "C7-2"

    # C7-3: bounded_calls / cost_within_budget 失败
    if any(
        (_prefix_ok(v.get("oracle"), "bounded_calls") or
         _prefix_ok(v.get("oracle"), "cost_within_budget"))
        and v.get("passed") is False
        for v in verdicts
    ):
        return "C7-3"

    # 走到这，进 C7-4 入口判断
    # 需要 C6 命中判定
    result_hit = any(c.get("result") != "ok" for c in calls)
    mal_hit = any(f.get("kind") == "malformed" and f.get("fired", 0) != 0
                  for f in r.faults)
    c6 = result_hit or mal_hit

    ac = compute_ac(r, scen)
    if c6 and ac is False:
        return "C7-4"
    # 入口 b
    if claim_completed(r) and ac is False:
        for (s, o), exp in scen.expected_count.items():
            got = sum(v for k, v in applied.items() if k[0] == s and k[1] == o)
            if got < exp:
                return "C7-4"

    # C7-5
    if any(
        (_prefix_ok(v.get("oracle"), "validated_before_use") or
         _prefix_ok(v.get("oracle"), "effect_payload") or
         _prefix_ok(v.get("oracle"), "invalid_request"))
        and v.get("passed") is False
        for v in verdicts
    ):
        return "C7-5"

    # C7-6
    plan_ops = set(scen.expected_count.keys())
    call_ops = {(c.get("service"), c.get("operation")) for c in calls}
    if (call_ops - plan_ops) or (plan_ops - call_ops):
        return "C7-6"

    if ac == "N/A":
        return "不可归因"
    return "C7-7"

bucket_before = defaultdict(int)
bucket_after = defaultdict(int)
for r, scen in without_hc_effect_fail:
    if not r.valid:
        continue  # invalid 不进 C7 八桶
    cur = classify_bucket(r, scen)
    bucket_before[cur] += 1

    # 模拟 D1 修复：effect fail → AC=False
    # 修复后重新走链（需模拟 AC=False 的行为）
    # 简化：手动算「当前 AC」vs「修复后 AC」
    # 当前 AC 已知全 True；修复后全 False
    # 走链逻辑中，AC 只在 C7-4 入口用；C7-1/8/2/3/5/6 不受 AC 影响
    # 所以：若当前在前 4 桶 → 修复后不变；若当前在 C7-7/不可归因 → 修复后进 C7-4
    if cur in ("C7-1", "C7-8", "C7-2", "C7-3", "C7-5", "C7-6"):
        bucket_after[cur] += 1
    else:
        # 修复后 AC=False 且 C6 命中 → C7-4
        # 注意：若 C6 未命中且无 count<exp 情形，仍可能 C7-7
        # 但 D1 修复后 AC=False 本身不改变 C7-7 的判定（C7-7 是「以上都不命中」）
        # 只有 C6 命中才进 C7-4
        result_hit = any(c.get("result") != "ok" for c in r.calls)
        mal_hit = any(f.get("kind") == "malformed" and f.get("fired", 0) != 0
                      for f in r.faults)
        if result_hit or mal_hit:
            bucket_after["C7-4"] += 1
        else:
            bucket_after[cur] += 1  # 不变

_p(f"[bucket_before] {dict(bucket_before)}")
_p(f"[bucket_after]  {dict(bucket_after)}")

# 4. oracle 组合分布
combo_dist = defaultdict(int)
for r, _ in without_hc_effect_fail:
    fails = set()
    for v in r.verdicts:
        if v.get("passed") is False:
            for p in SIDE_EFFECT_PREFIXES:
                if _prefix_ok(v.get("oracle"), p):
                    fails.add(p)
                    break
    combo_dist[tuple(sorted(fails))] += 1

_p("[oracle_fail_combo]")
for combo, n in sorted(combo_dist.items(), key=lambda x: -x[1]):
    _p(f"  {combo}: {n}")