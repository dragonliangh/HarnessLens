# =============================================================================
# reports/core.py — 核心报告（四指标 + C5/C6/C7 + backoff + AC 分布）
# =============================================================================
#
# 对应契约 / 设计
# ----------------
# - DESIGN §1 报告层：不重算指标，只格式化；指标从 metrics/ 调用
# - C11-1 一条命令 → 四指标 + 七类+C7-8 归因 + divergence
# - C3-2c 完成率双列 3a / 3b，脚注 + JSON notes 双处声明不可直接比较
# - C7 平账恒等式：C7-1~C7-7 + C7-8 + 不可归因 + invalid = passed_false 总数
# - C3-3 divergence 不得笼统印总数（本文件不涉及，见 reports/divergence.py）
#
# 输出格式（定稿）
# ---------------
# - JSON：字段名与 MetricResult 一致（value/na/na_reason/denominator/extra），
#         CI 消费方直接读，不重命名
# - Markdown：表头 + 四指标表 + C5/C6 表 + C7 八桶表 + backoff 表 + 脚注
#
# 已知缺口（不静默）
# ------------------
# 恢复成功率在 C3-5 有定义，但 metrics/ 缺 recovery.py。本文件以
# _compute_recovery 私有函数按 C3-5 字面实现，标注为临时 place：
#   分母 = C6 命中 ∧ valid ∧ AC != N/A 的 run 计数
#   分子 = 其中 AC == True 计数
#   分母 0 → N/A
# 待 v1.4.3 补 metrics/recovery.py 后改为 import。
# =============================================================================

from __future__ import annotations

from typing import Any, cast

from tasks.results_loader import (
    PROFILE_P0_REFERENCE,
    PROFILE_P1_MODEL,
    RunView,
)
from tasks.scenario_loader import Scenario
from metrics._types import MetricResult
from metrics.completion import completion_rates
from metrics.f1 import aggregate_f1
from metrics.loops import aggregate_loops, MAX_ATTEMPT
from metrics.tool_failure import aggregate_c6, c6_hit_l1
from metrics.backoff import aggregate_backoff, aggregate_backoff_by_agent
from metrics.actually_completed import compute_ac
from metrics.c7 import aggregate_c7, BUCKETS as C7_BUCKETS, UNATTRIBUTED, INVALID


# 3a/3b 脚注固定句式（决策 2 定稿）
FOOTNOTE_3A_3B = (
    "注：3a 分母（178，声明了副作用 oracle 的 valid run）是 3b 分母"
    "（248，全部 valid run）的子集。3a > 3b 不表示严格口径更宽松，而是"
    "因为无声明场景（70 条）整体通过率更低。两者不可直接比较。"
)

FOOTNOTE_C7_6 = (
    "注：C7-6 = 0 为链序截走型空桶——12 条根因为 plan 外操作的 run 被 "
    "C7-2 前置截走，非判据漏检。"
)

FOOTNOTE_RECOVERY = (
    "注：恢复成功率的分母 = C6 命中 ∧ valid ∧ AC != N/A；"
    "metrics/ 缺 recovery.py，本项由 reports/core.py 按 C3-5 字面临时计算。"
)

# P1（单真实模型）脚注：不写死任何 P0 定盘数字（C12-4）
FOOTNOTE_3A_3B_P1 = (
    "注：3a 分母（声明了副作用 oracle 的 valid run）与 3b 分母（全部 valid run）"
    "口径不同，具体见上表；两者不可直接比较。"
)

FOOTNOTE_C7_6_P1 = (
    "注：C7-6 为链序截走型空桶时，其根因为 plan 外操作被 C7-2 前置截走，"
    "不是判据漏检；具体条数以当前 runs 计算为准。"
)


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


def _compute_recovery(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> MetricResult:
    """按 C3-5 计算恢复成功率（临时 place，待 metrics/recovery.py 补位）。

    分母 = C6 命中 ∧ valid ∧ AC != N/A 的 run 计数
    分子 = 其中 AC == True 计数
    分母 0 → N/A
    """
    denom = 0
    num = 0
    for r in runs:
        if not r.valid:
            continue
        result_hit, mal_hit = c6_hit_l1(r)
        if not (result_hit or mal_hit):
            continue
        scen = _find_scenario(scenarios, r.scenario)
        if scen is None:
            continue
        ac = compute_ac(r, scen)
        if ac == "N/A":
            continue
        denom += 1
        if ac is True:
            num += 1
    if denom == 0:
        return MetricResult(
            value=None, na=True, na_reason="C6 命中 ∧ valid ∧ AC!=N/A 的 run 数=0",
            denominator=0, extra={},
        )
    return MetricResult(
        value=num / denom, na=False, na_reason="",
        denominator=denom, extra={},
    )


def _mr_to_dict(mr: MetricResult) -> dict[str, Any]:
    """MetricResult → dict，字段名严格按 §7.3，不重命名。"""
    return {
        "value": mr.value,
        "na": mr.na,
        "na_reason": mr.na_reason,
        "denominator": mr.denominator,
        "extra": mr.extra,
    }


def build_core_report(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
    profile: str = PROFILE_P0_REFERENCE,
) -> dict[str, Any]:
    """返回 {json: dict, markdown: str}。P1 下所有分母从 runs 动态推导（C12-4）。"""

    # ---- 从 metrics/ 调用（不重算指标） ----
    comp = completion_rates(runs, scenarios)
    f1 = aggregate_f1(runs, scenarios)
    loops = aggregate_loops(runs, scenarios)
    c6 = aggregate_c6(runs)
    backoff = aggregate_backoff(runs)
    c7 = aggregate_c7(runs, scenarios)
    recovery = _compute_recovery(runs, scenarios)

    # AC 分布从 completion 的 _raw 取（签名为 dict[str, MetricResult]，_raw 实为 dict，故 cast）
    raw = cast(dict[str, Any], comp["_raw"])
    ac_counts = raw["ac_counts"]

    # ---- JSON 部分 ----
    n_scenarios = len({r.scenario for r in runs})
    metadata = {
        "scenarios_total": n_scenarios,
        "task_source": "APM-0.2.0",
        "cli_listed": 49,
        "runs_total": len(runs),
        "valid_runs": raw["valid_n"],
        "invalid_runs": len(runs) - raw["valid_n"],
        "profile": profile,
    }

    metrics_section = {
        "apm_pass": _mr_to_dict(comp["apm_pass"]),
        "side_effect_review": _mr_to_dict(comp["side_effect_review"]),
        "completion_3a": _mr_to_dict(comp["completion_3a"]),
        "completion_3b": _mr_to_dict(comp["completion_3b"]),
        "f1_micro": _mr_to_dict(f1["micro"]),
        "f1_macro": _mr_to_dict(f1["macro"]),
        "f1_gap": _mr_to_dict(f1["gap"]),
        "recovery": _mr_to_dict(recovery),
    }

    c5_section = {
        "max_attempt": MAX_ATTEMPT,
        "c1": loops["c1"],
        "c2": loops["c2"],
        "c3": loops["c3"],
        "only_c2": loops["only_c2"],
        "c5_hit": loops["c5_hit"],
        "absent": loops["absent"],
    }

    c6_section = {
        "result_hit": c6["result_hit"],
        "result_only": c6["result_only"],
        "malformed_only": c6["malformed_only"],
        "union": c6["union"],
        "unmatched_faults": c6["unmatched_faults"],
    }

    c7_section = {
        "buckets": c7["buckets"],
        "total": c7["total"],
        "expected_total": c7["expected_total"],
        "balance_ok": c7["balance_ok"],
        "c7_2b": c7["c7_2b"],
    }

    backoff_section = {
        "n1": backoff["n1"],
        "n2": backoff["n2"],
        "n3": backoff["n3"],
        "violation": backoff["violation"],
        "unknown": backoff["unknown"],
        "absent": backoff["absent"],
        # C12-4：恒等式基数从数据推导（P0 下 250-220=30，与旧口径一致）
        "identity_total": len(runs) - backoff["absent"],
        "identity_ok": (
            backoff["n1"] + backoff["n2"] + backoff["n3"] + backoff["violation"]
            == len(runs) - backoff["absent"]
        ),
    }

    # C3-2a 违规分布（按 agent），由 metrics/backoff 聚合，报告层只消费
    by_agent_backoff = aggregate_backoff_by_agent(runs)

    ac_section = {
        "true": ac_counts[True],
        "false": ac_counts[False],
        "n/a": ac_counts["N/A"],
        "total": sum(ac_counts.values()),
    }

    if profile == PROFILE_P0_REFERENCE:
        notes = [FOOTNOTE_3A_3B, FOOTNOTE_C7_6, FOOTNOTE_RECOVERY]
    else:
        notes = [FOOTNOTE_3A_3B_P1, FOOTNOTE_C7_6_P1, FOOTNOTE_RECOVERY]

    json_out = {
        "metadata": metadata,
        "metrics": metrics_section,
        "c5_loops": c5_section,
        "c6_tool_failure": c6_section,
        "c7_attribution": c7_section,
        "backoff": backoff_section,
        "ac_distribution": ac_section,
        "notes": notes,
    }

    # ---- Markdown 部分 ----
    lines: list[str] = []
    lines.append("# HarnessLens 报告\n")

    lines.append("## 元数据\n")
    lines.append("| 项 | 值 |")
    lines.append("|---|---|")
    lines.append(f"| 场景总数 | {metadata['scenarios_total']} |")
    lines.append(f"| 任务集来源 | {metadata['task_source']} |")
    lines.append(f"| CLI 列出 | {metadata['cli_listed']}（已知偏差，以 YAML / runs[] 为准）|")
    lines.append(f"| 总 run 数 | {metadata['runs_total']} |")
    lines.append(f"| valid run | {metadata['valid_runs']} |")
    lines.append(f"| invalid run | {metadata['invalid_runs']}"
                 + ("（naive S006 / S028，不进任何分母）|" if profile == PROFILE_P0_REFERENCE
                    else "（不进任何分母）|"))
    lines.append("")

    lines.append("## 四指标\n")
    lines.append("| 指标 | 值 | 分母 | 状态 |")
    lines.append("|---|---|---|---|")

    def _fmt_mr(name: str, mr: MetricResult) -> str:
        if mr.na:
            return f"| {name} | N/A | {mr.denominator} | {mr.na_reason} |"
        if mr.value is None:
            return f"| {name} | — | {mr.denominator} | value=None |"
        return f"| {name} | {mr.value:.4f} | {mr.denominator} | — |"

    lines.append(_fmt_mr("APM 判定通过率", comp["apm_pass"]))
    lines.append(_fmt_mr("副作用复核通过率", comp["side_effect_review"]))
    lines.append(_fmt_mr("完成率 3a（声明层）", comp["completion_3a"]))
    lines.append(_fmt_mr("完成率 3b（全量）", comp["completion_3b"]))
    lines.append(_fmt_mr("F1 micro", f1["micro"]))
    lines.append(_fmt_mr("F1 macro", f1["macro"]))
    lines.append(_fmt_mr("F1 gap", f1["gap"]))
    lines.append(_fmt_mr("恢复成功率", recovery))
    lines.append("")
    lines.append(f"> {FOOTNOTE_3A_3B if profile == PROFILE_P0_REFERENCE else FOOTNOTE_3A_3B_P1}")
    lines.append("")

    denom_168 = sum(1 for r in runs if r.passed is False and r.valid)
    lines.append("## C5 循环三桶\n")
    lines.append(f"MAX_ATTEMPT = {MAX_ATTEMPT}；分母 = passed=false ∧ valid = {denom_168}；三桶可重叠不互斥\n")
    lines.append("| 桶 | 数量 |")
    lines.append("|---|---|")
    lines.append(f"| 桶1 死循环 | {loops['c1']} |")
    lines.append(f"| 桶2 重试无上限（c1∧c2）| {loops['c2']} |")
    lines.append(f"| 桶3 成功后重放 | {loops['c3']} |")
    lines.append(f"| 仅 c2 被压掉 | {loops['only_c2']} |")
    lines.append(f"| PASS 侧命中（单列）| {loops['c5_hit']} |")
    lines.append("")

    lines.append("## C6 工具失败\n")
    lines.append("| 项 | 数量 |")
    lines.append("|---|---|")
    lines.append(f"| 仅 result 命中 | {c6['result_only']} |")
    lines.append(f"| malformed 增量 | {c6['malformed_only']} |")
    lines.append(f"| 并集（C6 总命中）| {c6['union']} |")
    lines.append(f"| L2 溢出（malformed_unmatched）| {c6['unmatched_faults']} |")
    lines.append("")

    lines.append("## C7 失败归因\n")
    lines.append(f"平账 {'✅ OK' if c7['balance_ok'] else '❌ MISMATCH'}；sum = {c7['total']} / expect {c7['expected_total']}\n")
    lines.append("| 桶 | 数量 | 说明 |")
    lines.append("|---|---|---|")
    if profile == PROFILE_P0_REFERENCE:
        c7_notes = {
            "C7-1": "orphan 修复后 47",
            "C7-8": "c1 宽口径追认",
            "C7-2": f"含 C7-2b 子分类 {c7['c7_2b']} 条",
            "C7-3": "真空桶",
            "C7-4": "D1 修复后仍 0（前序桶遮蔽）",
            "C7-5": "—",
            "C7-6": "链序截走型空桶",
            "C7-7": "兜底",
        }
    else:
        c7_notes = {
            "C7-1": "重复副作用",
            "C7-8": "循环/重放",
            "C7-2": f"含 C7-2b 子分类 {c7['c7_2b']} 条",
            "C7-3": "资源失控",
            "C7-4": "未恢复",
            "C7-5": "输入校验",
            "C7-6": "工具选择错误",
            "C7-7": "规划错误",
        }
    lines.append(f"| C7-1 重复副作用 | {c7['buckets']['C7-1']} | {c7_notes['C7-1']} |")
    lines.append(f"| C7-8 循环/重放 | {c7['buckets']['C7-8']} | {c7_notes['C7-8']} |")
    lines.append(f"| C7-2 虚假完成 | {c7['buckets']['C7-2']} | {c7_notes['C7-2']} |")
    lines.append(f"| C7-3 资源失控 | {c7['buckets']['C7-3']} | {c7_notes['C7-3']} |")
    lines.append(f"| C7-4 未恢复 | {c7['buckets']['C7-4']} | {c7_notes['C7-4']} |")
    lines.append(f"| C7-5 输入校验 | {c7['buckets']['C7-5']} | {c7_notes['C7-5']} |")
    lines.append(f"| C7-6 工具选择错误 | {c7['buckets']['C7-6']} | {c7_notes['C7-6']} |")
    lines.append(f"| C7-7 规划错误 | {c7['buckets']['C7-7']} | {c7_notes['C7-7']} |")
    lines.append(f"| 不可归因 | {c7['buckets'][UNATTRIBUTED]} | — |")
    lines.append(f"| invalid | {c7['buckets'][INVALID]} |"
                 + (" naive S006 / S028 |" if profile == PROFILE_P0_REFERENCE else " — |"))
    lines.append("")
    lines.append(f"> {FOOTNOTE_C7_6 if profile == PROFILE_P0_REFERENCE else FOOTNOTE_C7_6_P1}")
    lines.append("")
    if profile == PROFILE_P0_REFERENCE:
        lines.append(f"**C7-2b（报告层标记，不进平账）**：{c7['c7_2b']} 条——plan 外操作导致的虚假完成（S009/S032/S048 × naive/retrying/idempotent/durable）。根因是工具选择错误，被 C7-2 前置截走。")
    else:
        lines.append(f"**C7-2b（报告层标记，不进平账）**：{c7['c7_2b']} 条——plan 外操作导致的虚假完成，根因是工具选择错误，被 C7-2 前置截走。")
    lines.append("")

    lines.append("## backoff 三桶\n")
    lines.append(
        f"恒等式 {'✅ OK' if backoff_section['identity_ok'] else '❌ MISMATCH'}："
        f"n1 + n2 + n3 + violation = {backoff_section['identity_total']}；"
        f"违规率分母 = n3 + violation = {backoff['n3'] + backoff['violation']}\n"
    )
    lines.append("| 桶 | 数量 |")
    lines.append("|---|---|")
    lines.append(f"| n1（未被限流）| {backoff['n1']} |")
    lines.append(f"| n2（被限流但未重试）| {backoff['n2']} |")
    lines.append(f"| n3（退避合规）| {backoff['n3']} |")
    lines.append(f"| violation | {backoff['violation']} |")
    lines.append(f"| unknown | {backoff['unknown']} |")
    lines.append(f"| absent（无 backoff verdict）| {backoff['absent']} |")
    lines.append("")
    lines.append("### 违规分布（按 agent）\n")
    lines.append("| Agent | 违规 | 合规 n3 | n2 未重试 | 违规率 |")
    lines.append("|---|---|---|---|---|")
    if profile == PROFILE_P0_REFERENCE:
        agent_rows = ["naive", "retrying", "idempotent", "durable", "careful"]
    else:
        agent_rows = sorted({r.agent for r in runs})
    merged_v = 0
    merged_den = 0
    for agent in agent_rows:
        d = by_agent_backoff.get(agent, {"violation": 0, "n3": 0, "n2": 0})
        v, n3, n2 = d["violation"], d["n3"], d["n2"]
        denom_agent = n3 + v
        merged_v += v
        merged_den += denom_agent
        rate = f"{v}/{denom_agent}" if denom_agent > 0 else "—"
        lines.append(f"| {agent} | {v} | {n3} | {n2} | {rate} |")
    lines.append("")
    merged_rate = (
        f"{merged_v}/{merged_den}" + (f" = {merged_v / merged_den:.0%}" if merged_den else "")
        if merged_den else "—"
    )
    lines.append(
        f"> 注：违规率分母 = n3 + violation，不含 n2（未重试不算违规，C3-2a 产品约定）。"
        f"合并 {merged_rate} 只作校验，不作 headline。"
    )
    lines.append("")

    lines.append(f"## AC 分布（独立诊断，分母 {len(runs)}）\n")
    lines.append("| 项 | 数量 |")
    lines.append("|---|---|")
    lines.append(f"| True | {ac_section['true']} |")
    lines.append(f"| False | {ac_section['false']} |")
    lines.append(f"| N/A | {ac_section['n/a']} |")
    lines.append(f"| 合计 | {ac_section['total']} |")
    lines.append("")

    lines.append("---\n")
    for n in notes:
        lines.append(f"- {n}")
    lines.append("")

    return {"json": json_out, "markdown": "\n".join(lines)}


# ---------------------------------------------------------------------------
# Smoke（python -m reports.core）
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

    result = build_core_report(runs, scenarios)
    j = result["json"]
    md = result["markdown"]

    _p("[json.metadata]")
    for k, v in j["metadata"].items():
        _p(f"  {k} = {v}")

    _p("\n[json.metrics]")
    for k, v in j["metrics"].items():
        _p(f"  {k}: value={v['value']}, denom={v['denominator']}, na={v['na']}")

    _p("\n[json.c5_loops]")
    _p(f"  {j['c5_loops']}")
    _p("\n[json.c6_tool_failure]")
    _p(f"  {j['c6_tool_failure']}")
    _p("\n[json.c7_attribution]")
    _p(f"  {j['c7_attribution']}")
    _p("\n[json.backoff]")
    _p(f"  {j['backoff']}")
    _p("\n[json.ac_distribution]")
    _p(f"  {j['ac_distribution']}")

    # --- JSON 硬断言 ---
    assert j["metadata"]["runs_total"] == 250
    assert j["metadata"]["valid_runs"] == 248
    assert j["metadata"]["invalid_runs"] == 2

    # 四指标分母
    assert j["metrics"]["apm_pass"]["denominator"] == 248
    assert j["metrics"]["side_effect_review"]["denominator"] == 178
    assert j["metrics"]["completion_3a"]["denominator"] == 178
    assert j["metrics"]["completion_3b"]["denominator"] == 248

    # F1（v1.5.0 补丁 10：读同进两侧，P=1.0，R=502/507）
    assert abs(j["metrics"]["f1_micro"]["value"] - 0.9950445986124876) < 1e-9
    assert j["metrics"]["f1_micro"]["extra"]["p_denominator"] == 502
    assert j["metrics"]["f1_micro"]["extra"]["r_denominator"] == 507

    # C5
    assert j["c5_loops"]["c1"] == 44
    assert j["c5_loops"]["c2"] == 27
    assert j["c5_loops"]["c3"] == 46
    assert j["c5_loops"]["c5_hit"] == 14

    # C6
    assert j["c6_tool_failure"]["union"] == 170
    assert j["c6_tool_failure"]["unmatched_faults"] == 0

    # C7 平账
    assert j["c7_attribution"]["balance_ok"] is True
    assert j["c7_attribution"]["total"] == 170
    assert j["c7_attribution"]["buckets"]["C7-1"] == 47
    assert j["c7_attribution"]["buckets"]["C7-8"] == 36
    assert j["c7_attribution"]["buckets"]["C7-2"] == 51
    assert j["c7_attribution"]["c7_2b"] == 12

    # backoff
    assert j["backoff"]["n2"] == 5
    assert j["backoff"]["n3"] == 6
    assert j["backoff"]["violation"] == 19
    assert j["backoff"]["identity_ok"] is True

    # AC
    assert j["ac_distribution"]["true"] == 109
    assert j["ac_distribution"]["false"] == 141
    assert j["ac_distribution"]["n/a"] == 0

    # notes
    assert len(j["notes"]) == 3
    assert "178" in j["notes"][0] and "248" in j["notes"][0]

    _p("\n[markdown_preview]")
    _p(md[:600] + "\n...(truncated)")

    _p("\n[OK] reports.core smoke passed")