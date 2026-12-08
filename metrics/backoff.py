# =============================================================================
# metrics/backoff.py — C3-2a 退避行为三桶分类与聚合
# =============================================================================
#
# 对应契约
# --------
# - C3-2a 退避三桶 + 违规分布；不作合规率指标
# - C3-2a 明文：n₁=0 / n₂=5 / n₃=6 / 违规=19；恒等式 0+5+6+19=30
# - C3-2a 分组：retrying/idempotent/durable 18/18 全违规；careful 0/6 全合规；naive 1/1 违规
# - DESIGN §1 评估层：纯函数，不碰文件 IO
# - DESIGN §9 坑 1：oracle 名 retries_respect_backoff 无 : 后缀，等值匹配
#
# 设计决策
# --------
# - 分类键先看 passed，再看 message：violation 的判据是 passed=False（C3-2a 明文
#   "违规数 = oracle 判 false"），message 只用于把合规行为细分为 n1/n2/n3。
# - 放弃「只按 message 前缀分类」：会把 passed=False 但 message 恰好形似 n1/n2/n3 的
#   run 误归合规桶，违反 C3-2a "违规看 passed" 的语义。
# - 一个 run 至多一个 backoff verdict：实测 30 verdict 分布在 30 run（6 场景 × 5 agent），
#   若未来出现多 verdict/run，classify 返回 "unknown" 报警。
#
# 实测 message 形态（20261206 探查，30 条）
# ------------------------------------------
# - n2 (5 条，全 naive)：'1 call(s) were rate limited and none was retried.'
# - n3 (6 条，全 careful)：'Every call after a rate limit waited it out (N retries).'
#     ↑ 带 (N retries) 后缀，因此必须子串匹配，不能用等值匹配
# - violation (19 条)：'N retry/retries ignored the retry-after hint.'
#     ↑ 单复数不定（'1 retry' vs 'N retries'），且不看 message，只看 passed=False
#
# 为什么要子串匹配：DESIGN §9 坑 1「前缀匹配」思想在 message 层的复用。
# APM 的 message 是模板拼出（带计数），等值匹配会在后缀变化时静默归 unknown。
# =============================================================================

from tasks.results_loader import RunView


BACKOFF_ORACLE = "retries_respect_backoff"

# 消息片段常量（子串匹配，按特异性降序判定）
# n1 实测 0 条，但保留片段作防御：若未来出现，message 也可能带后缀
MSG_N1_FRAG = "No call was rate limited"
MSG_N2_FRAG = "were rate limited and none was retried"
MSG_N3_FRAG = "waited it out"

BUCKETS = ("n1", "n2", "n3", "violation", "unknown")


def classify_backoff(run: RunView) -> str | None:
    """返回 'n1' / 'n2' / 'n3' / 'violation' / 'unknown' 或 None。

    None 表示该 run 无 retries_respect_backoff verdict（C3-2a 只覆盖 6 场景 × 5 agent = 30 run）。

    分类规则（violation 优先）：
    - passed is False → 'violation'
    - passed is None 或非 bool → 'unknown'（纯防御）
    - passed is True 且 message 含 MSG_N3_FRAG → 'n3'
    - passed is True 且 message 含 MSG_N2_FRAG → 'n2'
    - passed is True 且 message 含 MSG_N1_FRAG → 'n1'
    - 其余 → 'unknown'
    """
    bvs = run.verdicts_by_exact(BACKOFF_ORACLE)
    if not bvs:
        return None
    if len(bvs) > 1:
        return "unknown"  # 契约未定义多 verdict/run 的处理，报警

    v = bvs[0]
    passed = v.get("passed")

    if passed is False:
        return "violation"
    if passed is not True:
        return "unknown"

    msg = v.get("message") or ""
    # 三个片段互不包含，判定顺序不影响结果；按特异性降序写便于阅读
    if MSG_N3_FRAG in msg:
        return "n3"
    if MSG_N2_FRAG in msg:
        return "n2"
    if MSG_N1_FRAG in msg:
        return "n1"
    return "unknown"


def aggregate_backoff(runs: list[RunView]) -> dict[str, int]:
    """聚合三桶 + violation + unknown + absent（无 verdict）。

    absent 不计入 C3-2a 恒等式；恒等式是 n1+n2+n3+violation = 30。
    """
    buckets = {b: 0 for b in BUCKETS}
    buckets["absent"] = 0
    for r in runs:
        b = classify_backoff(r)
        if b is None:
            buckets["absent"] += 1
        else:
            buckets[b] += 1
    return buckets


def aggregate_backoff_by_agent(runs: list[RunView]) -> dict[str, dict[str, int]]:
    """按 agent 分组的 backoff 三桶聚合（C3-2a「违规分布」要求）。

    返回 {agent: {"n1", "n2", "n3", "violation", "unknown"}}；
    无 backoff verdict 的 run 不计入（与 aggregate_backoff 的 absent 同口径）。
    """
    out: dict[str, dict[str, int]] = {}
    for r in runs:
        b = classify_backoff(r)
        if b is None:
            continue
        if r.agent not in out:
            out[r.agent] = {x: 0 for x in BUCKETS}
        out[r.agent][b] += 1
    return out


# ---------------------------------------------------------------------------
# Smoke（python -m metrics.backoff）
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    _p = lambda *a, **k: print(*a, **k, flush=True)

    from tasks.results_loader import load as load_runs

    runs, _ = load_runs()
    agg = aggregate_backoff(runs)
    _p(f"[backoff_aggregate] {agg}")

    has_bv = len(runs) - agg["absent"]
    _p(f"[backoff_has_verdict] {has_bv}  (6 场景 × 5 agent)")
    assert has_bv == 30, f"expect 30 runs with backoff verdict, got {has_bv}"
    assert agg["absent"] == 220, f"expect 220 absent, got {agg['absent']}"

    # C3-2a 硬数字
    assert agg["n1"] == 0, f"n1 = 0, got {agg['n1']}"
    assert agg["n2"] == 5, f"n2 = 5, got {agg['n2']}"
    assert agg["n3"] == 6, f"n3 = 6, got {agg['n3']}"
    assert agg["violation"] == 19, f"violation = 19, got {agg['violation']}"
    assert agg["unknown"] == 0, f"unknown = 0 (分类全覆盖), got {agg['unknown']}"

    # C3-2a 恒等式 0+5+6+19 = 30
    identity = agg["n1"] + agg["n2"] + agg["n3"] + agg["violation"]
    _p(f"[identity] {agg['n1']}+{agg['n2']}+{agg['n3']}+{agg['violation']} = {identity}")
    assert identity == 30, f"identity n1+n2+n3+violation = 30, got {identity}"

    # C3-2a 分组断言
    by_agent: dict[str, dict[str, int]] = {
        a: {b: 0 for b in BUCKETS}
        for a in ("naive", "retrying", "idempotent", "durable", "careful")
    }
    for r in runs:
        b = classify_backoff(r)
        if b is not None:
            by_agent[r.agent][b] += 1

    _p("[by_agent]")
    for a in ("naive", "retrying", "idempotent", "durable", "careful"):
        _p(f"  {a}: {by_agent[a]}")

    # retrying / idempotent / durable 各 6/6 全违规
    for a in ("retrying", "idempotent", "durable"):
        assert by_agent[a]["violation"] == 6, (
            f"{a}: violation = 6 (C3-2a), got {by_agent[a]['violation']}"
        )
        total_a = sum(by_agent[a].values())
        assert total_a == 6, f"{a}: total backoff = 6, got {total_a}"

    # careful 6 全 n3（waited it out）
    assert by_agent["careful"]["n3"] == 6, (
        f"careful: n3 = 6 (C3-2a), got {by_agent['careful']['n3']}"
    )
    assert sum(by_agent["careful"].values()) == 6, (
        f"careful: total backoff = 6, got {sum(by_agent['careful'].values())}"
    )

    # naive：5 n2 + 1 violation = 6
    assert by_agent["naive"]["n2"] == 5, (
        f"naive: n2 = 5 (C3-2a '全 naive'), got {by_agent['naive']['n2']}"
    )
    assert by_agent["naive"]["violation"] == 1, (
        f"naive: violation = 1 (C3-2a '1/1'), got {by_agent['naive']['violation']}"
    )
    assert sum(by_agent["naive"].values()) == 6, (
        f"naive: total backoff = 6, got {sum(by_agent['naive'].values())}"
    )

    _p("[OK] metrics.backoff smoke passed")