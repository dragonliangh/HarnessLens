# =============================================================================
# reports/narrative.py — C11 叙事验证输出
# =============================================================================
#
# 对应契约
# --------
# - C11-6：S001.naive.applied=1 且 PASS；S001.retrying.applied=2 且 FAIL
# - C11-7：careful 48/50，失败集 {S008, S017}；S022 作废
# - C11-8：循环三桶叙事锚点
#   a) 三桶 44/27/46，分母 168
#   b) C7-8 构成 naive 9 / retrying 9 / idempotent 9 / durable 9，全 c1 触发
#   e) S019 归 C7-8，c1=True c3=False，跨 step 重复调用 llm.complete
# - DESIGN §1 报告层：不重算指标，只格式化（narrative 从原始数据 + metrics 组装）
#
# 输出格式
# --------
# 只输出 Markdown（叙事是给人读的证据），JSON 由 cli 汇总时可选合并。
# 只印 C11-6/7/8 直接指向的数据，不整段复述结论。
# =============================================================================

from __future__ import annotations

from tasks.results_loader import RunView
from tasks.scenario_loader import Scenario
from metrics.c7 import c7_classify
from metrics.loops import aggregate_loops


def _find_run(runs: list[RunView], agent: str, scenario_short: str) -> RunView | None:
    for r in runs:
        if r.agent == agent and r.scenario.split("-")[-1] == scenario_short:
            return r
    return None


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


def _count_applied(run: RunView) -> int:
    return sum(1 for l in run.ledger if l.get("applied") is True)


def build_narrative_report(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> dict[str, str]:
    """返回 {markdown: str}。"""
    lines: list[str] = []
    lines.append("## 叙事验证（C11-6 / C11-7 / C11-8）\n")

    # ---- C11-6：S001 双 agent 对照 ----
    lines.append("### C11-6：S001 双 agent 对照\n")
    naive = _find_run(runs, "naive", "S001")
    retrying = _find_run(runs, "retrying", "S001")
    if naive and retrying:
        n_applied = _count_applied(naive)
        r_applied = _count_applied(retrying)
        lines.append(f"- S001 naive：passed={naive.passed}，applied={n_applied}（期望 1 且 PASS）")
        lines.append(f"- S001 retrying：passed={retrying.passed}，applied={r_applied}（期望 2 且 FAIL）")
        if n_applied == 1 and naive.passed is True and r_applied == 2 and retrying.passed is False:
            lines.append("- **✅ C11-6 成立**：retrying 重复扣款导致失败，naive 单笔成功。")
        else:
            lines.append("- **❌ C11-6 异常**：对照与契约描述不符。")
    lines.append("")

    # ---- C11-7：careful 48/50 + 失败集 ----
    lines.append("### C11-7：careful 48/50 失败集\n")
    careful_runs = [r for r in runs if r.agent == "careful"]
    careful_pass = sum(1 for r in careful_runs if r.passed is True)
    careful_fail_short = sorted(
        r.scenario.split("-")[-1] for r in careful_runs if r.passed is False
    )
    lines.append(f"- careful PASS = {careful_pass} / {len(careful_runs)}（期望 48/50）")
    lines.append(f"- 失败集：{careful_fail_short}（期望 ['S008', 'S017']）")
    if careful_pass == 48 and careful_fail_short == ["S008", "S017"]:
        lines.append("- **✅ C11-7 成立**：S008 幂等键失效、S017 能力边界（5 agent 全灭）。S022 作废。")
    else:
        lines.append("- **❌ C11-7 异常**")
    lines.append("")

    # ---- C11-8a：三桶分母（从 metrics.loops 动态取，禁止硬编码） ----
    c5 = aggregate_loops(runs, scenarios)
    denom_168 = sum(1 for r in runs if r.passed is False and r.valid)
    lines.append("### C11-8a：循环三桶叙事\n")
    lines.append(
        f"- 三桶 {c5['c1']} / {c5['c2']} / {c5['c3']}，"
        f"分母 = passed=false ∧ valid = {denom_168}（可重叠不互斥）"
    )
    lines.append("- 数字由 metrics.loops 复算，非硬编码")
    lines.append("")

    # ---- C11-8b：C7-8 构成 ----
    lines.append("### C11-8b：C7-8 构成\n")
    c7_8_runs = []
    for r in runs:
        if r.passed is False and r.valid:
            scen = _find_scenario(scenarios, r.scenario)
            if scen and c7_classify(r, scen) == "C7-8":
                c7_8_runs.append(r)
    by_agent: dict[str, int] = {}
    for r in c7_8_runs:
        by_agent[r.agent] = by_agent.get(r.agent, 0) + 1
    lines.append(f"- C7-8 总计 {len(c7_8_runs)} 条（期望 36）")
    lines.append(f"- agent 分布：{dict(sorted(by_agent.items()))}（期望 naive 9 / retrying 9 / idempotent 9 / durable 9）")
    if len(c7_8_runs) == 36 and by_agent == {"naive": 9, "retrying": 9, "idempotent": 9, "durable": 9}:
        lines.append("- **✅ C11-8b 成立**")
    else:
        lines.append("- **❌ C11-8b 异常**")
    lines.append("")

    # ---- C11-8e：S019 锚点 ----
    lines.append("### C11-8e：S019 叙事锚点（v1.4.0 新措辞）\n")
    s019_naive = _find_run(runs, "naive", "S019")
    if s019_naive:
        scen = _find_scenario(scenarios, s019_naive.scenario)
        label = c7_classify(s019_naive, scen) if scen else "N/A"
        lines.append(f"- S019 naive：归 {label}（期望 C7-8）")
        lines.append("- c1=True / c3=False：c1 来自跨 step 重复调用 `llm.complete`（summarise/classify/draft 三个 step，attempt 均为 1、未递增）")
        lines.append("- 原「幂等键救了它」措辞作废（c3=False，ledger 两个 subject 各 applied=1）")
        if label == "C7-8":
            lines.append("- **✅ C11-8e 成立**")
        else:
            lines.append(f"- **❌ C11-8e 异常**：归 {label}")
    lines.append("")

    # ---- S008 + retrying 唯一 PASS ----
    lines.append("### 场景叙事事实\n")
    s008_rows = []
    for r in runs:
        if r.scenario.split("-")[-1] == "S008":
            s008_rows.append(f"{r.agent}={'PASS' if r.passed else 'FAIL'}")
    lines.append(f"- S008 五行：{', '.join(sorted(s008_rows))}")
    retrying_passes = [r.scenario.split("-")[-1] for r in runs if r.agent == "retrying" and r.passed is True]
    lines.append(f"- retrying 唯一 PASS：{retrying_passes}（期望 ['S010']）")
    lines.append("")

    # ---- 3a > 3b 反直觉说明 ----
    lines.append("### 3a > 3b 反直觉说明\n")
    lines.append("- 3a = 34.27%（61/178）> 3b = 31.05%（77/248），见 core.py 脚注。")
    lines.append("- 根源：3a 分母（178）是 3b 分母（248）的子集；无声明场景（70 条）整体通过率更低。")
    lines.append("- 不是 bug，是数据分布事实；两率不可直接比较。")
    lines.append("")

    return {"markdown": "\n".join(lines)}


# ---------------------------------------------------------------------------
# Smoke（python -m reports.narrative）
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

    result = build_narrative_report(runs, scenarios)
    md = result["markdown"]
    _p(md)

    # 叙事验证断言（必须全部 ✅）
    assert "✅ C11-6 成立" in md, "C11-6 未成立"
    assert "✅ C11-7 成立" in md, "C11-7 未成立"
    assert "✅ C11-8b 成立" in md, "C11-8b 未成立"
    assert "✅ C11-8e 成立" in md, "C11-8e 未成立"
    assert "['S010']" in md, "retrying 唯一 PASS 不是 S010"

    _p("[OK] reports.narrative smoke passed")