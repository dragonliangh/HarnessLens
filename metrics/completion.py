# =============================================================================
# metrics/completion.py — C3 完成率（三列 + 双列交集）+ AC 分布诊断
# =============================================================================
#
# 对应契约
# --------
# - C3 三列：APM 判定通过率 / 副作用复核通过率 / 完成率（交集）
# - C3-2b（v1.4.1 追认 1）副作用类 oracle 4 类前缀
# - C3-2c（v1.4.1 追认 2）完成率交集双列 3a / 3b
# - C3-4（v1.4.1 追认 3）silent_effect plan 内外都覆盖
# - C3-5 分母表：APM = 248；3a = 声明了 4 类的 valid run；3b = 248
# - C3-6 AC 是独立诊断，不进 C3 三列
# - DESIGN §7.3 MetricResult 字段与 extra 闭集
# - DESIGN §9 坑 1 前缀匹配
#
# 实现要点
# --------
# 1. APM 判定通过率：passed=True / valid run（分母 248）
# 2. 副作用复核通过率：4 类 oracle 全 pass / 声明了 4 类的 valid run
# 3. 3a 声明层完成率：passed ∧ 副作用 pass ∧ ¬silent_effect / 声明了 4 类的 valid run
# 4. 3b 全量完成率：passed ∧ (副作用 pass ∨ N/A) ∧ ¬silent_effect / 248
# 5. silent_effect：plan 内一对多从宽 + plan 外直接算（v1.4.1 追认 3）
# 6. ac_distribution 独立诊断，分母 250
# =============================================================================

from __future__ import annotations

from typing import Literal

from tasks.results_loader import RunView
from tasks.scenario_loader import Scenario
from metrics._types import MetricResult
from metrics.actually_completed import (
    compute_ac,
    has_side_effect_oracle,
    SIDE_EFFECT_PREFIXES,
)


SIDE_EFFECT_STATUS = Literal["pass", "fail", "N/A"]


def _prefix_ok(oracle_value, prefix: str) -> bool:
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


def side_effect_status(run: RunView) -> SIDE_EFFECT_STATUS:
    """一个 run 的副作用复核结果（4 类 oracle 取与）。"""
    relevant = [
        v for v in run.verdicts
        if any(_prefix_ok(v.get("oracle"), p) for p in SIDE_EFFECT_PREFIXES)
    ]
    if not relevant:
        return "N/A"
    if all(v.get("passed") is True for v in relevant):
        return "pass"
    return "fail"


def silent_effect_items(run: RunView, scen: Scenario) -> list[dict]:
    """返回 run 的全部 silent_effect 条目（C3-4 + v1.4.1 追认 3）。

    - plan 内：一对多从宽（任一 step id 在 completed_steps 即不算）
    - plan 外：直接算 silent_effect（该副作用未在任何 plan step 中声明）
    """
    completed = set(run.outcome.get("completed_steps") or [])
    items = []
    for l in run.ledger:
        if l.get("applied") is not True:
            continue
        s = l.get("service")
        o = l.get("operation")
        plan_steps = scen.plan_by_op.get((s, o), [])

        if not plan_steps:
            # Case 1：plan 外调用（v1.4.1 追认 3）
            items.append({
                "key": (s, o),
                "case": "plan_external",
                "subject": l.get("subject"),
            })
            continue

        # Case 2：plan 内一对多从宽
        step_ids = {st.get("id") for st in plan_steps if st.get("id")}
        if not (step_ids & completed):
            items.append({
                "key": (s, o),
                "case": "plan_internal",
                "step_ids": sorted(step_ids),
                "subject": l.get("subject"),
            })
    return items


def completion_rates(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> dict[str, MetricResult]:
    """C3 三列 + 双列交集 + AC 分布。

    返回 key：
      apm_pass               — APM 判定通过率（分母 248）
      side_effect_review     — 副作用复核通过率（分母 = 声明了 4 类的 valid run）
      completion_3a          — 声明层完成率（分母 = 声明了 4 类的 valid run）
      completion_3b          — 全量完成率（分母 248）
      ac_true / ac_false / ac_na — AC 分布（分母 250，独立诊断）
    """
    # 累加器
    valid_n = 0
    apm_pass_n = 0

    se_denom = 0          # 声明了 4 类的 valid run
    se_pass_n = 0         # 其中副作用全 pass

    intersect_3a_n = 0    # 3a 分子
    intersect_3b_n = 0    # 3b 分子

    ac_counts = {True: 0, False: 0, "N/A": 0}
    total_n = len(runs)   # C12-4：AC 分母从数据推导（P0 下仍为 250）

    for r in runs:
        # AC 分布吃全部 run（不按 valid 过滤）
        scen = _find_scenario(scenarios, r.scenario)
        if scen is None:
            raise RuntimeError(f"scenario not found: {r.agent}/{r.scenario}")
        ac = compute_ac(r, scen)
        ac_counts[ac] += 1

        if not r.valid:
            continue
        valid_n += 1

        passed = r.passed is True
        if passed:
            apm_pass_n += 1

        se = side_effect_status(r)
        has_se_decl = has_side_effect_oracle(scen)

        if has_se_decl:
            se_denom += 1
            if se == "pass":
                se_pass_n += 1

        has_silent = len(silent_effect_items(r, scen)) > 0

        # 3a：声明层完成（严格）
        if passed and se == "pass" and not has_silent:
            intersect_3a_n += 1

        # 3b：全量完成（N/A 视为通过）
        if passed and se in ("pass", "N/A") and not has_silent:
            intersect_3b_n += 1

    def _rate(num: int, denom: int) -> MetricResult:
        if denom == 0:
            return MetricResult(
                value=None, na=True, na_reason="分母=0",
                denominator=0, extra={},
            )
        return MetricResult(
            value=num / denom, na=False, na_reason="",
            denominator=denom, extra={},
        )

    result = {
        "apm_pass": _rate(apm_pass_n, valid_n),
        "side_effect_review": _rate(se_pass_n, se_denom),
        "completion_3a": _rate(intersect_3a_n, se_denom),
        "completion_3b": _rate(intersect_3b_n, valid_n),
        "ac_true": _rate(ac_counts[True], total_n),
        "ac_false": _rate(ac_counts[False], total_n),
        "ac_na": _rate(ac_counts["N/A"], total_n),
    }
    # 附上原始计数供 smoke 断言
    result["_raw"] = {
        "valid_n": valid_n,
        "apm_pass_n": apm_pass_n,
        "se_denom": se_denom,
        "se_pass_n": se_pass_n,
        "intersect_3a_n": intersect_3a_n,
        "intersect_3b_n": intersect_3b_n,
        "ac_counts": dict(ac_counts),
    }
    return result


# ---------------------------------------------------------------------------
# Smoke（python -m metrics.completion）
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

    r = completion_rates(runs, scenarios)
    raw = r["_raw"]

    _p("[C3 三列 + 双列交集]")
    for name in ("apm_pass", "side_effect_review", "completion_3a", "completion_3b"):
        mr = r[name]
        _p(f"  {name}: value={mr.value}, denom={mr.denominator}, "
           f"na={mr.na}, na_reason={mr.na_reason!r}")

    _p("[AC 分布（独立诊断，分母 250）]")
    for name in ("ac_true", "ac_false", "ac_na"):
        mr = r[name]
        _p(f"  {name}: value={mr.value}, denom={mr.denominator}")

    _p(f"[raw] {raw}")

    # --- 硬断言 ---
    assert raw["valid_n"] == 248, f"valid_n = 248, got {raw['valid_n']}"
    assert raw["apm_pass_n"] == 80, f"apm_pass_n = 80, got {raw['apm_pass_n']}"

    # AC 分布 v1.4.1 D1 修复后
    assert raw["ac_counts"][True] == 109, (
        f"AC True = 109 (v1.4.1), got {raw['ac_counts'][True]}"
    )
    assert raw["ac_counts"][False] == 141, (
        f"AC False = 141 (v1.4.1), got {raw['ac_counts'][False]}"
    )
    assert raw["ac_counts"]["N/A"] == 0, (
        f"AC N/A = 0, got {raw['ac_counts']['N/A']}"
    )

    # 3a 分子 ≤ APM 通过数 80；3b 分子 ≤ 80
    assert 0 <= raw["intersect_3a_n"] <= 80, (
        f"3a 分子范围 [0,80], got {raw['intersect_3a_n']}"
    )
    assert 0 <= raw["intersect_3b_n"] <= 80, (
        f"3b 分子范围 [0,80], got {raw['intersect_3b_n']}"
    )
    # 3a ≤ 3b（3a 是 3b 的严格子集）
    assert raw["intersect_3a_n"] <= raw["intersect_3b_n"], (
        f"3a ≤ 3b 期望成立，got 3a={raw['intersect_3a_n']} 3b={raw['intersect_3b_n']}"
    )

    # se_denom 应当 > 0（必须有声明了副作用 oracle 的 valid run）
    assert raw["se_denom"] > 0, f"se_denom must > 0, got {raw['se_denom']}"

    _p("[OK] metrics.completion smoke passed")