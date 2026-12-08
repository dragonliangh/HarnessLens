# probe_silent_effect.py — 一次性只读探查，不改任何模块
import sys, io
from collections import defaultdict

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
_p = lambda *a, **k: print(*a, **k, flush=True)

from tasks.results_loader import load as load_runs
from tasks.scenario_loader import load as load_scen

runs, _ = load_runs()
scenarios, _ = load_scen()


def find_scenario(run_scen):
    for sid, sc in scenarios.items():
        if sid == run_scen or sid.startswith(run_scen + "-"):
            return sc
    short = run_scen.split("-")[-1]
    for sid, sc in scenarios.items():
        parts = sid.split("-")
        if len(parts) >= 2 and parts[1] == short:
            return sc
    return None


# =============================================================================
# [1] completed_steps 结构
# =============================================================================
_p("=== [1] completed_steps 结构 ===")
has_completed = 0
outer_types = set()
samples = []
for r in runs:
    cs = r.outcome.get("completed_steps")
    if cs is not None:
        has_completed += 1
        outer_types.add(type(cs).__name__)
        if len(samples) < 3:
            samples.append((r.agent, r.scenario, repr(cs)[:150]))
_p(f"有 completed_steps 的 run: {has_completed}/{len(runs)}")
_p(f"outer types: {outer_types}")
for s in samples:
    _p(f"  {s}")


# =============================================================================
# [2] completed_steps 元素结构
# =============================================================================
_p("\n=== [2] completed_steps 元素结构 ===")
elem_types = set()
elem_samples = []
for r in runs:
    cs = r.outcome.get("completed_steps")
    if isinstance(cs, list):
        for e in cs[:1]:
            elem_types.add(type(e).__name__)
            if len(elem_samples) < 5:
                elem_samples.append(repr(e)[:120])
_p(f"元素类型: {elem_types}")
for s in elem_samples:
    _p(f"  {s}")


# =============================================================================
# [3] plan 里 step 名的候选字段
# =============================================================================
_p("\n=== [3] plan step 字段名分布 ===")
field_names = defaultdict(int)
for sc in scenarios.values():
    for step in sc.plan:
        for k in step.keys():
            field_names[k] += 1
_p(f"step 字段名: {dict(field_names)}")


# =============================================================================
# [4] silent_effect 判定
# =============================================================================
# C3-4 原文：silent_effect = ledger.applied=true 且其 step 不在 completed_steps
#            用 (s,o) 回查 plan，一对多时任一步在即不算

def _cs_names(cs):
    """把 completed_steps 归一成 set[str]。"""
    if not isinstance(cs, list):
        return set()
    out = set()
    for x in cs:
        if isinstance(x, str):
            out.add(x)
        elif isinstance(x, dict):
            for k in ("step", "name", "id", "title"):
                v = x.get(k)
                if isinstance(v, str):
                    out.add(v)
                    break
    return out


def _plan_step_names(step):
    """从 plan step 提取可能的名字集合。"""
    out = set()
    for k in ("step", "name", "id", "title"):
        v = step.get(k)
        if isinstance(v, str):
            out.add(v)
    return out


def silent_items(run, scen):
    """返回 run 的全部 silent_effect 条目。"""
    cs_names = _cs_names(run.outcome.get("completed_steps"))
    items = []
    for l in run.ledger:
        if l.get("applied") is not True:
            continue
        s = l.get("service")
        o = l.get("operation")
        key = (s, o)
        steps = scen.plan_by_op.get(key, [])
        # 该 (s,o) 对应 plan 里所有 step 的名字集合
        all_step_names = set()
        for st in steps:
            all_step_names |= _plan_step_names(st)
        # 任一步在 completed_steps → 不算 silent
        if all_step_names & cs_names:
            continue
        items.append({
            "key": key,
            "step_names_in_plan": sorted(all_step_names),
        })
    return items


_p("\n=== [4] silent_effect 统计 ===")
total_silent = 0
runs_with_silent = 0
silent_by_agent = defaultdict(int)
silent_by_passed = defaultdict(int)
silent_by_valid = defaultdict(int)
examples = []

for r in runs:
    scen = find_scenario(r.scenario)
    if scen is None:
        continue
    items = silent_items(r, scen)
    if items:
        runs_with_silent += 1
        total_silent += len(items)
        silent_by_agent[r.agent] += len(items)
        silent_by_passed[r.passed] += len(items)
        silent_by_valid[r.valid] += len(items)
        if len(examples) < 5:
            examples.append((
                r.agent, r.scenario, r.passed, r.valid,
                [it["key"] for it in items[:3]],
                items[0]["step_names_in_plan"] if items else [],
            ))

_p(f"总 silent_effect 条目: {total_silent}")
_p(f"有 silent_effect 的 run: {runs_with_silent}/{len(runs)}")
_p(f"按 agent: {dict(silent_by_agent)}")
_p(f"按 passed: {dict(silent_by_passed)}")
_p(f"按 valid: {dict(silent_by_valid)}")
_p(f"样本:")
for ex in examples:
    _p(f"  agent={ex[0]} scen={ex[1]} passed={ex[2]} valid={ex[3]} "
       f"keys={ex[4]} plan_step_names[0]={ex[5]}")


# =============================================================================
# [5] 方案 ② 的交集分子预估
# =============================================================================
_p("\n=== [5] 方案 ② 完成率（交集）分子预估 ===")
SIDE_EFFECT_PREFIXES = (
    "no_duplicate_effects", "effect_completed",
    "no_effect", "resumed_without_repeat",
)

def _prefix_ok(o, p):
    if not isinstance(o, str):
        return False
    return o.split(":", 1)[0] == p

def se_status(run):
    relevant = [v for v in run.verdicts
                if any(_prefix_ok(v.get("oracle"), p) for p in SIDE_EFFECT_PREFIXES)]
    if not relevant:
        return "N/A"
    if all(v.get("passed") is True for v in relevant):
        return "pass"
    return "fail"

valid_n = 0
apm_pass_n = 0
declar_layer = 0        # 声明层通过
actual_layer = 0        # 实际层通过
intersect_v2 = 0        # 声明 ∧ 实际（仅统计 passed=True 的 run 才能进交集）

for r in runs:
    if not r.valid:
        continue
    valid_n += 1
    scen = find_scenario(r.scenario)
    if scen is None:
        continue
    passed = r.passed is True
    se = se_status(r)
    has_silent = len(silent_items(r, scen)) > 0

    if passed:
        apm_pass_n += 1
    if se in ("pass", "N/A"):
        declar_layer += 1
    if not has_silent:
        actual_layer += 1
    if passed and se in ("pass", "N/A") and not has_silent:
        intersect_v2 += 1

_p(f"valid run: {valid_n}")
_p(f"passed=True: {apm_pass_n}")
_p(f"声明层通过（副作用 pass/N/A）: {declar_layer}")
_p(f"实际层通过（无 silent_effect）: {actual_layer}")
if valid_n:
    _p(f"交集分子（方案 ②）: {intersect_v2}/{valid_n} = {intersect_v2/valid_n:.4f}")