# =============================================================================
# metrics/f1.py — C4 预期调用集合 F1（micro / macro / gap）
# =============================================================================
#
# 对应契约
# --------
# - C4：F1 粒度 = 去重 (service, operation) 集合，不按调用次数
# - C4：读操作不进 A_r 与 E_r（按 effectful is False 排除）
# - C4：退化函数 f(TP, FP, FN) —— 精确实现，禁止自创语义
# - C4：micro = f(ΣTP_r, ΣFP_r, ΣFN_r)，**禁止池化并集**
# - C4：macro = mean(f 非 N/A 的 F1_r)；漏调多调 F1_r=0 计入
# - C4：gap = micro − macro；任一 N/A → N/A
# - C4：一致性断言 micro=N/A ⟺ macro=N/A ⟺ gap=N/A ⟺ 全体 valid run 全空
# - DESIGN §7.3：MetricResult 字段与 extra 闭集
# - DESIGN §1：评估层纯函数
#
# 与用户初稿的关键修正（P0-2 / P0-3）
# -----------------------------------
# 1. micro 从「池化并集」改为「ΣTP/ΣFP/ΣFN 后调用 f」
# 2. f() 中 TP+FP=0 时 P=0（不是 None）；TP+FN=0 时 R=0（不是 None）
# 3. f() 中 P+R=0 时 F1=0（不是 None）；只有 TP=FP=FN=0 才 N/A
# 4. micro 短路条件从 `if precision and recall` 改为显式 N/A 判定
# =============================================================================

from __future__ import annotations

from tasks.results_loader import RunView
from tasks.scenario_loader import Scenario
from metrics._types import MetricResult


def _extract_call_set(calls: list[dict]) -> set[tuple[str, str]]:
    """实际调用集合：去重 (s,o)，不按次数（C4）。"""
    return {(c.get("service"), c.get("operation")) for c in calls}


def _extract_expected_set(scen: Scenario) -> set[tuple[str, str]]:
    """预期调用集合：plan 中去重 (s,o)，排除读操作（C4）。

    读操作判据 = effectful is False；plan 外 key 已由 scenario_loader 保证不存在。
    """
    expected: set[tuple[str, str]] = set()
    for step in scen.plan:
        s = step.get("service")
        o = step.get("operation")
        if not s or not o:
            continue
        key = (s, o)
        if scen.effectful_flag.get(key) is False:
            continue  # 读操作不进 A_r 与 E_r
        expected.add(key)
    return expected


def _f(TP: int, FP: int, FN: int) -> float | None:
    """C4 退化函数。严格按契约实现，不自创语义。

    - TP=FP=FN=0 → None（N/A）
    - TP+FP=0 → P=0
    - TP+FN=0 → R=0
    - P+R=0 → F1=0
    - 其余 → 2PR/(P+R)
    """
    if TP == 0 and FP == 0 and FN == 0:
        return None
    P = TP / (TP + FP) if (TP + FP) > 0 else 0.0
    R = TP / (TP + FN) if (TP + FN) > 0 else 0.0
    if P + R == 0:
        return 0.0
    return 2 * P * R / (P + R)


def _tp_fp_fn(
    expected: set[tuple[str, str]],
    actual: set[tuple[str, str]],
) -> tuple[int, int, int]:
    """返回 (TP, FP, FN)。"""
    tp = len(expected & actual)
    fp = len(actual - expected)
    fn = len(expected - actual)
    return tp, fp, fn


def aggregate_f1(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> dict[str, MetricResult]:
    """返回 {micro, macro, gap}。"""

    def _find_scenario(run_scen: str) -> Scenario | None:
        for sid, sc in scenarios.items():
            if sid == run_scen or sid.startswith(run_scen + "-"):
                return sc
        short = run_scen.split("-")[-1]
        for sid, sc in scenarios.items():
            parts = sid.split("-")
            if len(parts) >= 2 and parts[1] == short:
                return sc
        return None

    # --- 累加器：逐 run 累加 TP/FP/FN，不池化并集 ---
    sum_tp = sum_fp = sum_fn = 0
    f1_per_run: list[float | None] = []
    macro_na_skipped = 0
    valid_runs = 0
    all_empty = True  # 一致性断言用：全体 valid run 是否全空

    for r in runs:
        if not r.valid:
            continue
        valid_runs += 1
        scen = _find_scenario(r.scenario)
        if scen is None:
            raise RuntimeError(f"scenario not found: {r.agent}/{r.scenario}")

        expected = _extract_expected_set(scen)
        actual = _extract_call_set(r.calls)
        tp, fp, fn = _tp_fp_fn(expected, actual)

        sum_tp += tp
        sum_fp += fp
        sum_fn += fn

        if not (tp == 0 and fp == 0 and fn == 0):
            all_empty = False

        f1_r = _f(tp, fp, fn)
        f1_per_run.append(f1_r)
        if f1_r is None:
            macro_na_skipped += 1

    # --- micro：f(ΣTP, ΣFP, ΣFN) ---
    micro_value = _f(sum_tp, sum_fp, sum_fn)
    micro = MetricResult(
        value=micro_value,
        na=(micro_value is None),
        na_reason="" if micro_value is not None else "全体 valid run TP=FP=FN=0",
        denominator=valid_runs,
        extra={"p_denominator": sum_tp + sum_fp, "r_denominator": sum_tp + sum_fn},
    )

    # --- macro：mean(f 非 N/A 的 F1_r) ---
    non_na = [x for x in f1_per_run if x is not None]
    if not non_na:
        macro = MetricResult(
            value=None,
            na=True,
            na_reason="f 非 N/A 的 run 数=0",
            denominator=valid_runs,
            extra={"macro_na_skipped": macro_na_skipped},
        )
    else:
        macro = MetricResult(
            value=sum(non_na) / len(non_na),
            na=False,
            na_reason="",
            denominator=valid_runs,
            extra={"macro_na_skipped": macro_na_skipped},
        )

    # --- gap ---
    if micro.value is None or macro.value is None:
        gap = MetricResult(
            value=None,
            na=True,
            na_reason="micro 或 macro 为 N/A",
            denominator=valid_runs,
            extra={},
        )
    else:
        gap = MetricResult(
            value=micro.value - macro.value,
            na=False,
            na_reason="",
            denominator=valid_runs,
            extra={},
        )

    # --- C4 一致性断言 ---
    all_na = micro.value is None and macro.value is None and gap.value is None
    assert all_na == all_empty, (
        f"C4 一致性断言失败: all_na={all_na}, all_empty={all_empty}"
    )

    return {"micro": micro, "macro": macro, "gap": gap}


# ---------------------------------------------------------------------------
# Smoke（python -m metrics.f1）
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

    result = aggregate_f1(runs, scenarios)
    _p("[F1]")
    for name in ("micro", "macro", "gap"):
        mr = result[name]
        _p(f"  {name}: value={mr.value}, denominator={mr.denominator}, "
           f"na={mr.na}, na_reason={mr.na_reason!r}, extra={mr.extra}")

    micro, macro, gap = result["micro"], result["macro"], result["gap"]

    # C4 范围检查
    if micro.applicable:
        assert 0.0 <= micro.value <= 1.0, f"micro out of range: {micro.value}"
    if macro.applicable:
        assert 0.0 <= macro.value <= 1.0, f"macro out of range: {macro.value}"

    # C4 一致性断言（已内嵌，此处输出供诊断）
    _p(f"[consistency] micro_na={micro.na} macro_na={macro.na} gap_na={gap.na}")

    # C4 micro / macro 口径隔离说明
    _p(f"[isolation] micro 累加 TP/FP/FN，未池化并集")

    _p("[OK] metrics.f1 smoke passed")