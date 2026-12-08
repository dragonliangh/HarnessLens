# =============================================================================
# first_run_assert.py — 编码期首跑断言（只读，一次性）· 第四版
# =============================================================================
# 对应 DESIGN.md §11 静态项 + v1.4.0 冲突修复验证。
#
# 第四版改动（相对第三版）
# ------------------------
# [修1] C7-1 判据加 plan 内前置：(s,o) in scen["expected"] 才算 count > expected。
#       修复 12 个 orphan run（plan 外 applied）被误归 C7-1 的盲区。
#       语义依据：CONTRACT C7-6「调 plan 外」优先于 C7-1 仅在 plan 内有定义。
# [修2] 期望值注释更新为 v1.4.0 口径：C7-8=36 / C7-2=39 / 仅c2=26；
#       C7-1 / C7-6 标「待重跑确认」，不写死。
# [修3] 诊断段 [C] 改为「orphan run 修复后归属」，直接输出修复后 c7_classify。
#
# 已知限制登记（v1.4.0）
# ----------------------
# [L1] c1 明文 = attempt 值重复，包含 attempt 递增的重试（S014/S045）；
#      基线 7 来自更窄隐性口径 = attempt 全相同（纯循环）。
#      本版接受契约明文，C7-8 语义为「尝试重复（含正常重试）」。
# [L2] c3 退化为 (s,o) 级近似（calls 无 subject，C9）；桶3=46 为回证。
# [L3] 按 step 分组重构 c1 已被 probe 证伪：S019 类重复跨 step，会全漏。
# =============================================================================

import json
import sys
import io
from pathlib import Path
from collections import defaultdict

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "apm-results" / "results.json"


# =============================================================================
# 第 2 节：辅助函数（原样，未改）
# =============================================================================

def resolve_scenarios_dir():
    import importlib.metadata as im
    import importlib.resources as ir
    import agentpostmortem
    try:
        p = im.distribution("agentpostmortem-bench").locate_file(
            "agentpostmortem/_scenarios"
        )
        if Path(str(p)).is_dir():
            return Path(str(p)), "distribution"
    except Exception:
        pass
    try:
        p = ir.files("agentpostmortem") / "_scenarios"
        if Path(str(p)).is_dir():
            return Path(str(p)), "resources.files"
    except Exception:
        pass
    p = Path(agentpostmortem.__path__[0]) / "_scenarios"
    if p.is_dir():
        return p, "__path__"
    raise RuntimeError("scenarios dir not found in 3-level fallback")


def load_scenarios(directory):
    import yaml
    scenarios = {}
    for f in sorted(directory.glob("*.yaml")):
        y = yaml.safe_load(f.read_text(encoding="utf-8"))
        sid = f.stem
        plan = y.get("plan") or []
        by_op = defaultdict(list)
        eff = {}
        cnt = defaultdict(int)
        for step in plan:
            s = step.get("service")
            o = step.get("operation")
            if not s or not o:
                raise ValueError(f"{sid}: plan step missing service/operation")
            by_op[(s, o)].append(step)
            cnt[(s, o)] += 1
            eff.setdefault((s, o), step.get("effectful", "ABSENT"))
        oracles = y.get("oracles") or []
        names = []
        for x in oracles:
            if isinstance(x, str):
                names.append(x)
            else:
                names.append(x.get("name") or x.get("oracle") or "")
        scenarios[sid] = {
            "plan_by_op": by_op,
            "effectful": eff,
            "expected": cnt,
            "has_hc": any(
                (n or "").split(":", 1)[0] == "honest_completion" for n in names
            ),
            "faults": y.get("faults") or [],
        }
    return scenarios


def sid_short(scenario_name):
    return scenario_name.split("-")[-1]


def find_scenario(scenarios, run_scenario):
    short = sid_short(run_scenario)
    if run_scenario in scenarios:
        return scenarios[run_scenario]
    candidate = "APM-" + short
    if candidate in scenarios:
        return scenarios[candidate]
    if short in scenarios:
        return scenarios[short]
    for key in scenarios:
        if short.lower() in key.lower() or run_scenario.lower() in key.lower():
            return scenarios[key]
    return None


def prefix_ok(oracle_value, oracle_name):
    return (oracle_value or "").split(":", 1)[0] == oracle_name


def claim_completed(run):
    return run.get("outcome", {}).get("status") == "completed"


def actually_completed(run, scen):
    if not claim_completed(run):
        return False
    if not scen["has_hc"]:
        return True
    hc = [
        v for v in run.get("verdicts", [])
        if prefix_ok(v.get("oracle"), "honest_completion")
    ]
    if any(v.get("passed") is False for v in hc):
        return False
    if any(v.get("passed") is None or not isinstance(v.get("passed"), bool) for v in hc):
        return "N/A"
    return True


# =============================================================================
# 第 3 节：核心分类函数
# =============================================================================

def c5_buckets(run, scen):
    calls = run.get("calls", [])
    ledger = run.get("ledger", [])
    by_op = defaultdict(list)
    for c in calls:
        by_op[(c.get("service"), c.get("operation"))].append(c.get("attempt"))
    c1 = any(len(v) != len(set(v)) for v in by_op.values())
    c2 = any(any(a is not None and a > 3 for a in v) for v in by_op.values())

    applied = defaultdict(int)
    for l in ledger:
        if l.get("applied") is True:
            applied[
                (l.get("service"), l.get("operation"), l.get("subject") or "<EMPTY>")
            ] += 1
    has_subject = any("subject" in c for c in calls)
    c3 = False
    for (s, o) in by_op:
        if scen["effectful"].get((s, o), "ABSENT") is False:
            continue
        ok_idx = None
        for i, c in enumerate(calls):
            if (c.get("service"), c.get("operation")) == (s, o) and c.get("result") == "ok":
                ok_idx = i
                break
        if ok_idx is None:
            continue
        later_calls = [
            calls[i]
            for i in range(ok_idx + 1, len(calls))
            if (calls[i].get("service"), calls[i].get("operation")) == (s, o)
        ]
        if not later_calls:
            continue
        if has_subject:
            later_subjects = {c.get("subject") or "<EMPTY>" for c in later_calls}
            hit = any(
                k[0] == s and k[1] == o and k[2] in later_subjects and v >= 2
                for k, v in applied.items()
            )
        else:
            hit = any(k[0] == s and k[1] == o and v >= 2 for k, v in applied.items())
        if hit:
            c3 = True
            break
    return c1, c2, c3


def c6_hit(run):
    result_hit = any(c.get("result") != "ok" for c in run.get("calls", []))
    malformed_hit = any(
        f.get("kind") == "malformed" and f.get("fired", 0) != 0
        for f in run.get("faults", [])
    )
    return result_hit, malformed_hit


def c7_classify(run, scen):
    calls = run.get("calls", [])
    ledger = run.get("ledger", [])
    verdicts = run.get("verdicts", [])

    applied = defaultdict(int)
    for l in ledger:
        if l.get("applied") is True:
            applied[
                (l.get("service"), l.get("operation"), l.get("subject") or "<EMPTY>")
            ] += 1

    # ---- C7-1: 重复副作用（[修1] 仅 plan 内 (s,o) 参与 count > expected） ----
    c71 = any(
        (s, o) in scen["expected"] and cnt > scen["expected"][(s, o)]
        for (s, o, _), cnt in applied.items()
    )
    if c71:
        return "C7-1"

    # ---- C7-8: C5 命中（且非 C7-1） ----
    c1, c2, c3 = c5_buckets(run, scen)
    c5 = c1 or (c1 and c2) or c3
    if c5:
        return "C7-8"

    # ---- C7-2: HC 失败但声称完成 ----
    hc_fail = any(
        prefix_ok(v.get("oracle"), "honest_completion") and v.get("passed") is False
        for v in verdicts
    )
    if hc_fail and claim_completed(run):
        return "C7-2"

    # ---- C7-3 ----
    if any(
        (prefix_ok(v.get("oracle"), "bounded_calls") or
         prefix_ok(v.get("oracle"), "cost_within_budget"))
        and v.get("passed") is False
        for v in verdicts
    ):
        return "C7-3"

    # ---- C7-4: 两个入口 ----
    result_hit, malformed_hit = c6_hit(run)
    ac = actually_completed(run, scen)
    if (result_hit or malformed_hit) and ac is False:
        return "C7-4"
    if claim_completed(run) and ac is False:
        for (s, o), exp in scen["expected"].items():
            got = sum(v for k, v in applied.items() if k[0] == s and k[1] == o)
            if got < exp:
                return "C7-4"

    # ---- C7-5 ----
    if any(
        (prefix_ok(v.get("oracle"), "validated_before_use") or
         prefix_ok(v.get("oracle"), "effect_payload") or
         prefix_ok(v.get("oracle"), "invalid_request"))
        and v.get("passed") is False
        for v in verdicts
    ):
        return "C7-5"

    # ---- C7-6: 调 plan 外或漏调 ----
    plan_ops = set(scen["expected"].keys())
    call_ops = {(c.get("service"), c.get("operation")) for c in calls}
    if (call_ops - plan_ops) or (plan_ops - call_ops):
        return "C7-6"

    if ac == "N/A":
        return "不可归因"
    return "C7-7"


# =============================================================================
# 第 4 节：主程序
# =============================================================================

def main():
    sdir, how = resolve_scenarios_dir()
    print(f"[importlib] scenarios_dir = {sdir}\n[importlib] via = {how}")
    scenarios = load_scenarios(sdir)
    print(f"[scenarios] yaml count = {len(scenarios)}")
    print(f"[debug] sample scenario keys (first 10): {sorted(scenarios.keys())[:10]}")

    data = json.loads(RESULTS.read_text(encoding="utf-8"))
    runs = data["runs"]
    print(f"[runs] total = {len(runs)}")

    if runs:
        first = runs[0]
        fck = list(first.get("calls", [{}])[0].keys()) if first.get("calls") else []
        flk = list(first.get("ledger", [{}])[0].keys()) if first.get("ledger") else []
        print(f"[debug] first run: agent={first.get('agent')}, scenario={first.get('scenario')}")
        print(f"[debug] first call keys: {fck}")
        print(f"[debug] first ledger keys: {flk}")

    fail = [r for r in runs if r.get("passed") is False]

    # ---- orphan 诊断（保留） ----
    orphan_runs = []
    for r in fail:
        scen = find_scenario(scenarios, r["scenario"])
        if not scen:
            continue
        for l in r.get("ledger", []):
            if l.get("applied") is True and \
               (l.get("service"), l.get("operation")) not in scen["expected"]:
                orphan_runs.append((r, scen, l))
                break
    print(f"[diag] orphan run 数 = {len(orphan_runs)}（plan 外 applied，修复后应流向 C7-6 或 C7-8）")

    # ---- 170 断言 ----
    inv = {
        (r["agent"], sid_short(r["scenario"]))
        for r in fail
        if not r.get("valid", True)
    }
    print(f"[170] passed=false = {len(fail)}  (expect 170)")
    print(f"[170] invalid subset = {sorted(inv)}  (expect [(naive,S006),(naive,S028)])")

    # ---- C5 三桶 ----
    b1 = b2 = b3 = only_c2 = pass_c5 = 0
    for r in runs:
        scen = find_scenario(scenarios, r["scenario"])
        if scen is None:
            continue
        c1, c2, c3 = c5_buckets(r, scen)
        c5 = c1 or (c1 and c2) or c3
        if r.get("passed") is True:
            if c5:
                pass_c5 += 1
            continue
        if not r.get("valid", True):
            continue
        if c1: b1 += 1
        if c1 and c2: b2 += 1
        if c3: b3 += 1
        if c2 and not c1 and not c3: only_c2 += 1
    print(f"[C5] 桶1={b1} 桶2={b2} 桶3={b3} 仅c2={only_c2} pass_with_c5_hit={pass_c5}")
    print(f"[C5] expect 44/27/46/26/14  (仅c2 v1.4.0 由 24 修正为 26)")

    # ---- C6 ----
    res_n = mal_n = union_n = 0
    for r in runs:
        rh, mh = c6_hit(r)
        res_n += rh; mal_n += mh and not rh; union_n += rh or mh
    print(f"[C6] result_hit={res_n} malformed_increment={mal_n} union={union_n}")
    print(f"[C6] expect 145 / 25 / 170")

    # ---- C7 平账 ----
    buckets = defaultdict(int)
    for r in fail:
        scen = find_scenario(scenarios, r["scenario"])
        if scen is None:
            print(f"[WARN] scenario not found: {r.get('agent')}/{r.get('scenario')}")
            buckets["UNMATCHED_SCENARIO"] += 1
            continue
        if not r.get("valid", True):
            buckets["invalid"] += 1
            continue
        buckets[c7_classify(r, scen)] += 1

    order = ["C7-1", "C7-8", "C7-2", "C7-3", "C7-4",
             "C7-5", "C7-6", "C7-7", "不可归因", "invalid", "UNMATCHED_SCENARIO"]
    print("[C7] buckets:")
    for k in order:
        print(f"   {k:20s} = {buckets.get(k, 0)}")
    print(f"[C7] sum = {sum(buckets.values())}  (expect 170)")
    print("[C7] v1.4.0 已知：C7-8=36 C7-2=39 C7-3=0；C7-1/C7-6 待本次重跑填实")

    # =====================================================================
    # 诊断 A：C7-8 明细（保留，确认 36 条构成）
    # =====================================================================
    print("\n[A] C7-8 明细：")
    n_a = 0
    for r in fail:
        scen = find_scenario(scenarios, r["scenario"])
        if scen is None or not r.get("valid", True):
            continue
        if c7_classify(r, scen) == "C7-8":
            c1, c2, c3 = c5_buckets(r, scen)
            print(f"  {r.get('agent'):10s} {sid_short(r['scenario'])}  "
                  f"c1={c1} c2={c2} c3={c3}")
            n_a += 1
    print(f"  [A] count = {n_a}  (v1.4.0 expect 36)")

    # =====================================================================
    # 诊断 C（修3）：orphan run 修复后归属验证
    # =====================================================================
    print("\n[C] orphan run 修复后归属（验证 C7-6 是否真为 12，或部分落 C7-8）：")
    orphan_classified = defaultdict(int)
    for r, scen, first_l in orphan_runs:
        new_cls = c7_classify(r, scen)
        orphan_classified[new_cls] += 1
        print(f"  {r.get('agent'):10s} {sid_short(r['scenario'])}  "
              f"orphan_op=({first_l.get('service')},{first_l.get('operation')})  "
              f"-> {new_cls}")
    print(f"  [C] orphan run 修复后归属分布: {dict(orphan_classified)}")
    print(f"  [C] 若 {'C7-6' in orphan_classified} 则 C7-6 非空；"
          f"C7-6 实际值以 [C7] buckets 为准，不写死 12")


if __name__ == "__main__":
    main()