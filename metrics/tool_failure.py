# =============================================================================
# metrics/tool_failure.py — C6 工具失败口径 L1（run 级） / L2（call 级证据）
# =============================================================================
#
# 对应契约
# --------
# - C6 失败 = (∃ calls[].result != "ok") ∨ (∃ faults[].kind=="malformed" ∧ fired != 0)
# - C6 L1：run 级布尔，选 A（key 存在性）；fired 是 int，"非 0 即生效"
# - C6 L2：按 (s,o) 分组，组内按 seq 升序，第 i 条 fault 对第 i 次 call
#          溢出（fault > call）记 malformed_unmatched，当前 0，纯防御
# - DESIGN §2.3：C6 命中 170（result 145 + malformed 增量 25）
# - DESIGN §9 坑 4：fired 写 != 0，不写 is True；L1 用 key 存在性（A 法）
# - DESIGN §1 评估层：纯函数，不碰 IO
#
# 已知限制
# --------
# - faults 无 subject（C9），L2 粒度止于 (s,o)；subject 级证据靠 ledger 回查。
# - L2 的"第 i 条 fault 对第 i 次 call"是契约设计，不校验语义合理性
#   （例如 fault 是否真该在那一 tick 生效）；若未来出现语义错位，
#   需在 C10 加"fault 与 call 的 tick 一致性"检查。
# =============================================================================

from tasks.results_loader import RunView


def c6_hit_l1(run: RunView) -> tuple[bool, bool]:
    """C6 L1：返回 (result_hit, malformed_hit)。

    result_hit: ∃ calls[].result != "ok"
    malformed_hit: ∃ faults[].kind=="malformed" ∧ fired != 0
    （C6 整体命中 = result_hit ∨ malformed_hit；本函数分开返回便于 145/25 对账）
    """
    result_hit = any(c.get("result") != "ok" for c in run.calls)
    malformed_hit = any(
        f.get("kind") == "malformed" and f.get("fired", 0) != 0
        for f in run.faults
    )
    return result_hit, malformed_hit


def c6_hit(run: RunView) -> bool:
    """C6 L1 聚合：run 是否命中 C6。"""
    result_hit, malformed_hit = c6_hit_l1(run)
    return result_hit or malformed_hit


def c6_l2_evidence(run: RunView) -> dict:
    """C6 L2：返回 call 级证据指针 + 溢出记录。

    返回：
        {
            "matched":  [{(s,o), fault_idx, call_seq, fault, call}],
            "unmatched":[{(s,o), fault_idx, fault}],  # fault>call，当前 0
        }
    """
    matched: list[dict] = []
    unmatched: list[dict] = []

    # 按 (s,o) 分组，组内按 seq 升序
    calls_by_op: dict[tuple[str, str], list[dict]] = {}
    for c in run.calls:
        key = (c.get("service"), c.get("operation"))
        calls_by_op.setdefault(key, []).append(c)
    for key in calls_by_op:
        calls_by_op[key].sort(key=lambda c: c.get("seq", 0))

    faults_by_op: dict[tuple[str, str], list[dict]] = {}
    for f in run.faults:
        if f.get("kind") != "malformed":
            continue
        if f.get("fired", 0) == 0:  # 非生效 fault 不参与 L2 证据
            continue
        key = (f.get("service"), f.get("operation"))
        faults_by_op.setdefault(key, []).append(f)

    for key, faults in faults_by_op.items():
        calls = calls_by_op.get(key, [])
        for i, fault in enumerate(faults):
            if i < len(calls):
                matched.append({
                    "key": key,
                    "fault_idx": i,
                    "call_seq": calls[i].get("seq"),
                    "fault": fault,
                    "call": calls[i],
                })
            else:
                unmatched.append({"key": key, "fault_idx": i, "fault": fault})

    return {"matched": matched, "unmatched": unmatched}


def aggregate_c6(runs: list[RunView]) -> dict[str, int]:
    """聚合 C6 命中与 L2 溢出统计。

    对账目标（DESIGN §2.3）：
        result_only     = 145  (仅 result != "ok")
        malformed_only  = 25   (仅 malformed，result 全 ok)
        union           = 170
        malformed_unmatched (L2 溢出) = 0
    """
    agg = {
        "result_hit": 0,
        "malformed_hit": 0,
        "result_and_mal": 0,
        "result_only": 0,
        "malformed_only": 0,
        "union": 0,
        "unmatched_faults": 0,
    }
    for r in runs:
        rh, mh = c6_hit_l1(r)
        agg["result_hit"] += int(rh)
        agg["malformed_hit"] += int(mh)
        if rh and mh:
            agg["result_and_mal"] += 1
        elif rh:
            agg["result_only"] += 1
        elif mh:
            agg["malformed_only"] += 1
        if rh or mh:
            agg["union"] += 1

        l2 = c6_l2_evidence(r)
        agg["unmatched_faults"] += len(l2["unmatched"])

    return agg


# ---------------------------------------------------------------------------
# Smoke（python -m metrics.tool_failure）
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    _p = lambda *a, **k: print(*a, **k, flush=True)

    from tasks.results_loader import load as load_runs

    runs, _ = load_runs()
    agg = aggregate_c6(runs)
    _p(f"[c6_aggregate] {agg}")

    # DESIGN §2.3 精确对账
    assert agg["result_hit"] == 145, (
        f"result_hit = 145 (C6 补丁 6), got {agg['result_hit']}"
    )
    assert agg["malformed_only"] == 25, (
        f"malformed_only = 25 (C6 补丁 6), got {agg['malformed_only']}"
    )
    assert agg["union"] == 170, (
        f"union = 170, got {agg['union']}"
    )
    assert agg["unmatched_faults"] == 0, (
        f"L2 溢出 (malformed_unmatched) = 0, got {agg['unmatched_faults']}"
    )

    # 一致性：union = result_only + malformed_only + result_and_mal
    identity = agg["result_only"] + agg["malformed_only"] + agg["result_and_mal"]
    _p(f"[identity] {agg['result_only']}+{agg['malformed_only']}+{agg['result_and_mal']} "
       f"= {identity}  (= union {agg['union']})")
    assert identity == agg["union"]

    _p("[OK] metrics.tool_failure smoke passed")