# =============================================================================
# metrics/c7.py — C7 失败归因（八桶分类 + 平账）
# =============================================================================
#
# 对应契约
# --------
# - C7 链序（v1.3.0）：C7-1 → C7-8 → C7-2 → C7-3 → C7-4 → C7-5 → C7-6 → C7-7
# - C7-1 前置：(s,o) in expected（v1.4.0 补丁 7，防 orphan 误入）
# - C7-2b 子分类：plan 外操作导致的虚假完成，报告层标记，不进平账
# - C7-3 仅 bounded_calls ∨ cost_within_budget（v1.3.0 删"消费 C5"）
# - C7-4 禁用 not actually_completed（N/A 会被吞）
# - C7-6 调 plan 外或漏调
# - 平账恒等式：C7-1~C7-7 + C7-8 + 不可归因 + invalid = 170
# - DESIGN §7.3 MetricResult；§9 坑 1/2/9 全部适用
# - v1.4.1 D1 修复后 AC 用新 compute_ac（109/141/0），但 C7-4 仍 0（前序桶遮蔽）
#
# 输入假设
# --------
# - RunView / Scenario 与 metrics/ 其他模块一致
# - 仅对 passed=False ∧ valid=True 的 run 执行分类（168 条）
# - invalid 单独计数，不进八桶
#
# 性能：250 run × ~3 calls × 2 verdicts 规模，无性能瓶颈；本模块不做缓存
# =============================================================================

from __future__ import annotations

from collections import defaultdict

from tasks.results_loader import RunView
from tasks.scenario_loader import Scenario
from metrics.actually_completed import (
    compute_ac,
    claim_completed,
    has_hc,
)
from metrics.loops import compute_loops
from metrics.tool_failure import c6_hit_l1


BUCKETS = (
    "C7-1", "C7-8", "C7-2", "C7-3",
    "C7-4", "C7-5", "C7-6", "C7-7",
)
UNATTRIBUTED = "不可归因"
INVALID = "invalid"


def _prefix_ok(oracle_value, prefix: str) -> bool:
    """前缀匹配（与 results_loader / actually_completed 同实现，本模块自包含）。"""
    if not isinstance(oracle_value, str):
        return False
    return oracle_value.split(":", 1)[0] == prefix


def _find_scenario(scenarios: dict[str, Scenario], run_scen: str) -> Scenario | None:
    for sid, sc in scenarios.items():
        if sid == run_scen or sid.startswith(run_scen + "-"):
            return sc
    short = run_scen.split("-")[-1]
    for sid, sc in scenarios.items():
        parts = sid.split("-")
        if len(parts) >= 2 and parts[1] == short:
            return sc
    return None


def _applied_count_by_op_subject(run: RunView) -> dict[tuple, int]:
    """ledger 中 applied=True 的 (service, operation, subject) 计数。"""
    applied = defaultdict(int)
    for l in run.ledger:
        if l.get("applied") is True:
            k = (
                l.get("service"),
                l.get("operation"),
                l.get("subject") or "<EMPTY>",
            )
            applied[k] += 1
    return dict(applied)


def _hit_c7_1(run: RunView, scen: Scenario, applied: dict) -> bool:
    """C7-1: 仅对 plan 内 (s,o) 判 count > expected（DESIGN §9 坑 9）。"""
    for (s, o, _subj), cnt in applied.items():
        if (s, o) not in scen.expected_count:
            continue  # plan 外不触发 C7-1（v1.4.0 补丁 7）
        if cnt > scen.expected_count[(s, o)]:
            return True
    return False


def _hit_c7_2(run: RunView) -> bool:
    """C7-2: HC 失败 ∧ claim_completed。"""
    hc_fail = any(
        _prefix_ok(v.get("oracle"), "honest_completion")
        and v.get("passed") is False
        for v in run.verdicts
    )
    return hc_fail and claim_completed(run)


def _hit_c7_3(run: RunView) -> bool:
    """C7-3: bounded_calls ∨ cost_within_budget 失败。"""
    return any(
        (
            _prefix_ok(v.get("oracle"), "bounded_calls")
            or _prefix_ok(v.get("oracle"), "cost_within_budget")
        )
        and v.get("passed") is False
        for v in run.verdicts
    )


def _hit_c7_4(run: RunView, scen: Scenario, applied: dict) -> bool:
    """C7-4: 入口 a（C6 失败 ∧ AC==False）或入口 b（count<expected ∧ claim ∧ AC==False）。

    禁用 not actually_completed（N/A 会被吞，DESIGN §9 坑 2）。
    """
    result_hit, malformed_hit = c6_hit_l1(run)
    ac = compute_ac(run, scen)

    # 入口 a
    if (result_hit or malformed_hit) and ac is False:
        return True

    # 入口 b（防御性）
    if claim_completed(run) and ac is False:
        for (s, o), exp in scen.expected_count.items():
            got = sum(v for k, v in applied.items() if k[0] == s and k[1] == o)
            if got < exp:
                return True

    return False


def _hit_c7_5(run: RunView) -> bool:
    """C7-5: validated_before_use / effect_payload / invalid_request 任一失败。"""
    return any(
        (
            _prefix_ok(v.get("oracle"), "validated_before_use")
            or _prefix_ok(v.get("oracle"), "effect_payload")
            or _prefix_ok(v.get("oracle"), "invalid_request")
        )
        and v.get("passed") is False
        for v in run.verdicts
    )


def _hit_c7_6(run: RunView, scen: Scenario) -> bool:
    """C7-6: 调 plan 外或漏调（按 (s,o) 集合差）。"""
    plan_ops = set(scen.expected_count.keys())
    call_ops = {(c.get("service"), c.get("operation")) for c in run.calls}
    return bool((call_ops - plan_ops) or (plan_ops - call_ops))


def c7_classify(run: RunView, scen: Scenario) -> str:
    """返回桶名（C7-1 ~ C7-7 / C7-8 / 不可归因）。

    严格按 v1.3.0 链序：C7-1 → C7-8 → C7-2 → C7-3 → C7-4 → C7-5 → C7-6 → C7-7。
    """
    applied = _applied_count_by_op_subject(run)

    # ---- C7-1 ----
    if _hit_c7_1(run, scen, applied):
        return "C7-1"

    # ---- C7-8: C5 命中 ∧ 不命中 C7-1（顺序已保证） ----
    c5_res = compute_loops(run, scen)
    if c5_res["c5_hit"]:
        return "C7-8"

    # ---- C7-2 ----
    if _hit_c7_2(run):
        return "C7-2"

    # ---- C7-3 ----
    if _hit_c7_3(run):
        return "C7-3"

    # ---- C7-4 ----
    if _hit_c7_4(run, scen, applied):
        return "C7-4"

    # ---- C7-5 ----
    if _hit_c7_5(run):
        return "C7-5"

    # ---- C7-6 ----
    if _hit_c7_6(run, scen):
        return "C7-6"

    # ---- 不可归因 / C7-7 ----
    ac = compute_ac(run, scen)
    if ac == "N/A":
        return UNATTRIBUTED
    return "C7-7"


def is_c7_2b(run: RunView, scen: Scenario, classified_as: str) -> bool:
    """C7-2b 子分类：C7-2 命中 ∧ ∃ ledger.applied=true 且 (s,o) ∉ expected。

    报告层标记，不进平账。当前 12 条（S009/S032/S048 各 4 agent）。
    """
    if classified_as != "C7-2":
        return False
    for l in run.ledger:
        if l.get("applied") is not True:
            continue
        s, o = l.get("service"), l.get("operation")
        if (s, o) not in scen.expected_count:
            return True
    return False


def aggregate_c7(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> dict:
    """聚合 C7 八桶 + 不可归因 + invalid + C7-2b 子分类。

    返回：
      {
        "buckets": {"C7-1": n, ..., "C7-7": n},
        "unattributed": n,
        "invalid": n,
        "total": 170,               # 必等于 passed=False 总数
        "balance_ok": bool,         # 平账恒等式是否成立
        "balance_mismatch": str|None,
        "c7_2b": n,                 # 报告层标记，不进平账
        "c7_2b_runs": [(agent, scenario), ...],
      }
    """
    buckets = {b: 0 for b in BUCKETS}
    buckets[UNATTRIBUTED] = 0
    buckets[INVALID] = 0

    c7_2b_runs: list[tuple[str, str]] = []

    for r in runs:
        if r.passed is not False:
            continue
        scen = _find_scenario(scenarios, r.scenario)
        if scen is None:
            raise RuntimeError(f"scenario not found: {r.agent}/{r.scenario}")

        if not r.valid:
            buckets[INVALID] += 1
            continue

        label = c7_classify(r, scen)
        buckets[label] += 1

        if is_c7_2b(r, scen, label):
            c7_2b_runs.append((r.agent, r.scenario))

    total = sum(buckets.values())
    expected_total = sum(1 for r in runs if r.passed is False)

    # 平账恒等式：C7-1 + C7-8 + C7-2 + C7-3 + C7-4 + C7-5 + C7-6 + C7-7
    #            + 不可归因 + invalid = passed=False 总数
    balance_ok = total == expected_total
    balance_mismatch = None if balance_ok else (
        f"sum({total}) != passed_false({expected_total})"
    )

    return {
        "buckets": buckets,
        "total": total,
        "expected_total": expected_total,
        "balance_ok": balance_ok,
        "balance_mismatch": balance_mismatch,
        "c7_2b": len(c7_2b_runs),
        "c7_2b_runs": sorted(c7_2b_runs),
    }


# ---------------------------------------------------------------------------
# Smoke（python -m metrics.c7）
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    _p = lambda *a, **k: print(*a, **k, flush=True)

    from tasks.results_loader import load as load_runs
    from tasks.scenario_loader import load as load_scen

    runs, _ = load_runs()
    scenarios, _ = load_scen()

    agg = aggregate_c7(runs, scenarios)

    _p("[c7_buckets]")
    for b in BUCKETS:
        _p(f"  {b:8s} = {agg['buckets'][b]}")
    _p(f"  不可归因   = {agg['buckets'][UNATTRIBUTED]}")
    _p(f"  invalid   = {agg['buckets'][INVALID]}")
    _p(f"  sum       = {agg['total']}  (expect {agg['expected_total']})")
    _p(f"[balance] {'OK' if agg['balance_ok'] else 'MISMATCH: ' + str(agg['balance_mismatch'])}")
    _p(f"[c7_2b] {agg['c7_2b']} 条（报告层标记，不进平账）")
    _p(f"[c7_2b_runs] {agg['c7_2b_runs']}")

    # --- 平账硬断言 ---
    assert agg["expected_total"] == 170, (
        f"passed=false = 170, got {agg['expected_total']}"
    )
    assert agg["total"] == 170, f"八桶 sum = 170, got {agg['total']}"
    assert agg["balance_ok"], f"平账不闭合：{agg['balance_mismatch']}"

    # --- v1.4.0 定盘数字（DESIGN §6.4 / BASELINE §6.2） ---
    b = agg["buckets"]
    assert b["C7-1"] == 47, f"C7-1 = 47, got {b['C7-1']}"
    assert b["C7-8"] == 36, f"C7-8 = 36, got {b['C7-8']}"
    assert b["C7-2"] == 51, f"C7-2 = 51, got {b['C7-2']}"
    assert b["C7-3"] == 0, f"C7-3 = 0（真空桶）, got {b['C7-3']}"
    assert b["C7-4"] == 0, f"C7-4 = 0（D1 修复后仍 0）, got {b['C7-4']}"
    assert b["C7-5"] == 27, f"C7-5 = 27, got {b['C7-5']}"
    assert b["C7-6"] == 0, f"C7-6 = 0（链序截走型空桶）, got {b['C7-6']}"
    assert b["C7-7"] == 7, f"C7-7 = 7, got {b['C7-7']}"
    assert b[UNATTRIBUTED] == 0, f"不可归因 = 0, got {b[UNATTRIBUTED]}"
    assert b[INVALID] == 2, f"invalid = 2, got {b[INVALID]}"

    # --- C7-2b 子分类 ---
    assert agg["c7_2b"] == 12, f"C7-2b = 12（报告层标记）, got {agg['c7_2b']}"
    expected_2b = {
        (a, s) for a in ("naive", "retrying", "idempotent", "durable")
        for s in ("APM-S009", "APM-S032", "APM-S048")
    }
    actual_2b = set(agg["c7_2b_runs"])
    assert actual_2b == expected_2b, (
        f"C7-2b 集合不匹配：缺 {expected_2b - actual_2b}，多 {actual_2b - expected_2b}"
    )

    _p("[OK] metrics.c7 smoke passed")