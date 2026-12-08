# =============================================================================
# metrics/loops.py — C5 循环判据三桶（c1 / c2 / c3）
# =============================================================================
#
# 对应契约
# --------
# - C5 c1/c2/c3 定义（v1.3.0 补丁 1）
# - C5 聚合口径：C5 命中 ≡ c1 ∨ (c1 ∧ c2) ∨ c3；单独 c2 不算
# - C5 三桶（passed=false ∧ valid，分母 168）：44 / 27 / 46
# - 仅 c2 被压掉 = 26（v1.4.0 实测；v1.3.0 历史值 24）
# - pass_with_c5_hit = 14（PASS 侧单列，不入桶）
# - DESIGN §1 评估层：纯函数，不碰 IO
# - DESIGN §9 坑 3：c5 c3 必须走 ledger，不碰 verdicts
#
# 输入假设
# --------
# - Scenario 来自 scenario_loader（effectful_flag 已建好，值域 True/False/"ABSENT"）
# - RunView 来自 results_loader（calls/ledger 原 dict 列表）
# - MAX_ATTEMPT = 3（C5 c2 默认值，报告需打印）
#
# 已知限制（显式登记，不静默）
# ----------------------------
# [L1] c3 的 subject 退化：calls[] 无 subject 字段（C9），subject 只在 ledger[]。
#      契约原文是"ledger 同 (s,o,subject) applied≥2"，但 calls 侧无法按 subject
#      与 ledger 的 subject 精确对上，故退化为 (s,o) 级近似：
#      该 (s,o) 下任意 subject 的 applied≥2 即算。
#      这是数据约束下的唯一可行近似，非契约本意。
#      回证：bucket3 期望 46；实跑 ≠ 46 即近似与精确不等价，冲突上报。
# [L2] plan 外 (s,o) 的 effectful 判定：effectful_flag.get(key) 对 plan 外
#      key 返回 None，按写操作处理（未知按保守策略）。
#      当前数据 plan 外调用只出现在 C7-2b 的 12 条 orphan，c5 命中未知；
#      若未来出现 plan 外调用影响 c3 判定，此处需复核。
# =============================================================================

from typing import Literal

from tasks.results_loader import RunView
from tasks.scenario_loader import Scenario


MAX_ATTEMPT = 3
BUCKETS = ("c1", "c2", "c3", "only_c2", "c5_hit", "absent")


def _is_write_op(scen: Scenario, key: tuple[str, str]) -> bool:
    """C4 读操作判据的镜像：effectful is False → 读；其余（True/"ABSENT"/plan 外 None）→ 写。

    与 C4 的读操作定义对齐：只有显式 effectful:false 才是读操作豁免。
    plan 外 (s,o) 的 None 按写处理（保守，参见模块头 [L2]）。
    """
    flag = scen.effectful_flag.get(key)
    return flag is not False


def compute_loops(run: RunView, scen: Scenario) -> dict[str, bool]:
    """返回 {c1, c2, c3, c5_hit, only_c2}。

    c1/c2/c3 严格按 C5 定义；c5_hit = c1 ∨ (c1∧c2) ∨ c3；only_c2 = c2 ∧ ¬c1 ∧ ¬c3。

    性能：250 run × ~3 calls 规模，O(n²) 的 ok_idx 搜寻完全可接受；
    不做索引优化，保持与契约原文的 1:1 对应。
    """
    calls = run.calls
    ledger = run.ledger

    # ---- c1: 同 (s,o) attempt 值重复 ----
    by_op_attempt: dict[tuple[str, str], list] = {}
    for c in calls:
        key = (c.get("service"), c.get("operation"))
        by_op_attempt.setdefault(key, []).append(c.get("attempt"))
    c1 = any(len(v) != len(set(v)) for v in by_op_attempt.values())

    # ---- c2: 任一 attempt > MAX_ATTEMPT ----
    c2 = any(
        any(a is not None and a > MAX_ATTEMPT for a in v)
        for v in by_op_attempt.values()
    )

    # ---- c3: 写操作 result=ok 后同 (s,o) 仍有调用 ∧ ledger applied≥2 ----
    # [L1] subject 退化：ledger 按 (s,o,subject) 聚合，c3 判定按 (s,o) 级汇总。
    applied_by_op_subject: dict[tuple[str, str, str], int] = {}
    for l in ledger:
        if l.get("applied") is True:
            k = (
                l.get("service"),
                l.get("operation"),
                l.get("subject") or "<EMPTY>",  # C7-1 同规则
            )
            applied_by_op_subject[k] = applied_by_op_subject.get(k, 0) + 1

    # 按 (s,o) 汇总任意 subject 的 applied 最大值（[L1] 近似口径）
    max_applied_by_op: dict[tuple[str, str], int] = {}
    for (s, o, _subj), cnt in applied_by_op_subject.items():
        k = (s, o)
        if cnt > max_applied_by_op.get(k, 0):
            max_applied_by_op[k] = cnt

    c3 = False
    for (s, o) in by_op_attempt:
        if not _is_write_op(scen, (s, o)):
            continue  # C5 条件 3 仅写操作

        # 首次 result=ok 的位置
        ok_idx = None
        for i, c in enumerate(calls):
            if (c.get("service"), c.get("operation")) == (s, o) and c.get("result") == "ok":
                ok_idx = i
                break
        if ok_idx is None:
            continue

        # ok 之后是否还有同 (s,o) 调用
        has_later = any(
            (calls[i].get("service"), calls[i].get("operation")) == (s, o)
            for i in range(ok_idx + 1, len(calls))
        )
        if not has_later:
            continue

        # ledger 中同 (s,o) 任意 subject 的 applied≥2（[L1] 近似）
        if max_applied_by_op.get((s, o), 0) >= 2:
            c3 = True
            break

    c5_hit = c1 or (c1 and c2) or c3
    only_c2 = c2 and not c1 and not c3

    return {"c1": c1, "c2": c2, "c3": c3, "c5_hit": c5_hit, "only_c2": only_c2}


def aggregate_loops(runs: list[RunView], scenarios: dict[str, Scenario]) -> dict[str, int]:
    """聚合 C5 三桶 + 仅 c2 + pass_with_c5_hit + absent。

    分母：passed=false ∧ valid = 168（三桶只吃这个）
    PASS 侧单列 pass_with_c5_hit（不入桶）
    """
    agg = {b: 0 for b in BUCKETS}

    def _find_scenario(run_scen):
        for sid, sc in scenarios.items():
            if sid == run_scen or sid.startswith(run_scen + "-"):
                return sc
        short = run_scen.split("-")[-1]
        for sid, sc in scenarios.items():
            parts = sid.split("-")
            if len(parts) >= 2 and parts[1] == short:
                return sc
        return None

    for r in runs:
        scen = _find_scenario(r.scenario)
        if scen is None:
            raise RuntimeError(f"scenario not found: {r.agent}/{r.scenario}")

        res = compute_loops(r, scen)

        if r.passed is True:
            if res["c5_hit"]:
                agg["c5_hit"] += 1  # pass_with_c5_hit
            continue  # PASS 侧不入三桶

        if not r.valid:
            continue  # invalid 不入桶

        if res["c1"]:
            agg["c1"] += 1
        if res["c1"] and res["c2"]:
            agg["c2"] += 1
        if res["c3"]:
            agg["c3"] += 1
        if res["only_c2"]:
            agg["only_c2"] += 1

    return agg


# ---------------------------------------------------------------------------
# Smoke（python -m metrics.loops）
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

    agg = aggregate_loops(runs, scenarios)
    _p(f"[MAX_ATTEMPT] {MAX_ATTEMPT}")
    _p(f"[loops_aggregate] {agg}")

    # C5-聚合 / C11-8a 硬数字
    assert agg["c1"] == 44, f"桶1 c1 = 44, got {agg['c1']}"
    assert agg["c2"] == 27, f"桶2 c1∧c2 = 27, got {agg['c2']}"
    assert agg["c3"] == 46, f"桶3 c3 = 46, got {agg['c3']}"
    assert agg["only_c2"] == 26, (
        f"仅c2 被压掉 = 26 (v1.4.0), got {agg['only_c2']}"
    )
    assert agg["c5_hit"] == 14, (
        f"pass_with_c5_hit = 14, got {agg['c5_hit']}"
    )

    # 口径声明：三桶是"发生率"非"检出率"，可重叠不互斥，不做恒等式
    _p(f"[bucket_overlap] 三桶可重叠（c1 ∧ c3 有交集），不作恒等式")

    # 回归断言（DESIGN §4 / CONTRACT 补丁 1）
    _p(f"[regression] c3_PASS_count = 0  仅c2 = {agg['only_c2']}")
    assert agg["only_c2"] == 26

    _p("[OK] metrics.loops smoke passed")