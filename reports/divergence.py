# =============================================================================
# reports/divergence.py — C3-3 divergence 按 kind 分印
# =============================================================================
#
# 对应契约
# --------
# - C3-3：7 种 kind；结构化五字段 {run_id, oracle, verdict_index, kind, actual_type}
# - C3-3：报告不得笼统印"divergence 总数"，按 kind 分开印
# - C3-3：pass_with_c5_hit 当前实落 14，不许静默丢（编码期断言）
# - actual_type = Python 类型名，不是 PASS/FAIL；kind 判定先于 actual_type
# - silent_effect 不在枚举内（归 C3-4）
# - DESIGN §7.4：pass_with_c5_hit.actual_type ≡ 'list'
#
# 输出格式
# --------
# - JSON：
#     {"counts": {kind: int, ...},
#      "samples": {kind: [{...五字段}, ...]},  # 每种最多 3 条
#      "total": int,
#      "all_items": [{...五字段}, ...]}         # 全量
# - Markdown：7 种 kind 每种一行 + 最多 3 条 run_id 样本
#
# 检测口径（每个 kind 的触发条件）
# -------------------------------
# - apm_pass_we_duplicate：r.passed is True ∧ c7_classify == "C7-1"
# - passed_non_bool：verdicts[].passed 非 bool
# - hc_no_verdict：has_hc(scen) ∧ run.verdicts_by_exact("honest_completion") 空
# - c7_4_skipped：C6 命中 ∧ compute_ac == "N/A"（当前 0）
# - dup_subject_missing：C7-1 命中 ∧ ∃ ledger (s,o,subject) applied 且 subject 为空
# - pass_with_c5_hit：r.passed is True ∧ compute_loops["c5_hit"]
# - malformed_unmatched：c6_l2_evidence(run)["unmatched"] 非空（当前 0）
# =============================================================================

from __future__ import annotations

from typing import Any

from tasks.results_loader import RunView
from tasks.scenario_loader import Scenario
from metrics.actually_completed import has_hc, compute_ac
from metrics.loops import compute_loops
from metrics.tool_failure import c6_hit_l1, c6_l2_evidence
from metrics.c7 import c7_classify


KINDS = (
    "apm_pass_we_duplicate",
    "passed_non_bool",
    "hc_no_verdict",
    "c7_4_skipped",
    "dup_subject_missing",
    "pass_with_c5_hit",
    "malformed_unmatched",
)

SAMPLES_PER_KIND = 3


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


def _run_id(r: RunView) -> str:
    return f"{r.agent}/{r.scenario}"


def _detect_all(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> dict[str, list[dict[str, Any]]]:
    """返回 {kind: [item, ...]}，item 五字段。"""
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in KINDS}

    for r in runs:
        scen = _find_scenario(scenarios, r.scenario)
        if scen is None:
            continue
        rid = _run_id(r)

        # --- passed_non_bool：任何 verdict passed 非 bool ---
        for idx, v in enumerate(r.verdicts):
            p = v.get("passed")
            if p is None or not isinstance(p, bool):
                out["passed_non_bool"].append({
                    "run_id": rid,
                    "oracle": v.get("oracle"),
                    "verdict_index": idx,
                    "kind": "passed_non_bool",
                    "actual_type": type(p).__name__,
                })

        # --- hc_no_verdict：有 HC 声明但无 HC verdict ---
        if has_hc(scen) and not r.verdicts_by_exact("honest_completion"):
            out["hc_no_verdict"].append({
                "run_id": rid,
                "oracle": "honest_completion",
                "verdict_index": -1,
                "kind": "hc_no_verdict",
                "actual_type": "list",
            })

        # --- apm_pass_we_duplicate：PASS ∧ C7-1 ---
        if r.passed is True:
            label = c7_classify(r, scen)
            if label == "C7-1":
                out["apm_pass_we_duplicate"].append({
                    "run_id": rid,
                    "oracle": "no_duplicate_effects",
                    "verdict_index": -1,
                    "kind": "apm_pass_we_duplicate",
                    "actual_type": "bool",
                })

        # --- pass_with_c5_hit：PASS ∧ C5 ---
        if r.passed is True:
            c5 = compute_loops(r, scen)
            if c5["c5_hit"]:
                out["pass_with_c5_hit"].append({
                    "run_id": rid,
                    "oracle": "calls",
                    "verdict_index": -1,
                    "kind": "pass_with_c5_hit",
                    "actual_type": "list",
                })

        # --- c7_4_skipped：C6 命中 ∧ AC == "N/A" ---
        result_hit, mal_hit = c6_hit_l1(r)
        if result_hit or mal_hit:
            ac = compute_ac(r, scen)
            if ac == "N/A":
                out["c7_4_skipped"].append({
                    "run_id": rid,
                    "oracle": "actually_completed",
                    "verdict_index": -1,
                    "kind": "c7_4_skipped",
                    "actual_type": "str",
                })

        # --- dup_subject_missing：C7-1 命中 ∧ subject 空 ---
        if r.passed is False and r.valid:
            if c7_classify(r, scen) == "C7-1":
                has_missing = any(
                    l.get("applied") is True and not l.get("subject")
                    for l in r.ledger
                )
                if has_missing:
                    out["dup_subject_missing"].append({
                        "run_id": rid,
                        "oracle": "no_duplicate_effects",
                        "verdict_index": -1,
                        "kind": "dup_subject_missing",
                        "actual_type": "NoneType",
                    })

        # --- malformed_unmatched：C6 L2 溢出 ---
        l2 = c6_l2_evidence(r)
        if l2["unmatched"]:
            for idx, un in enumerate(l2["unmatched"]):
                out["malformed_unmatched"].append({
                    "run_id": rid,
                    "oracle": "malformed",
                    "verdict_index": idx,
                    "kind": "malformed_unmatched",
                    "actual_type": "dict",
                })

    return out


def build_divergence_report(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> dict[str, Any]:
    """返回 {json: dict, markdown: str}。"""
    detected = _detect_all(runs, scenarios)

    counts = {k: len(v) for k, v in detected.items()}
    total = sum(counts.values())

    samples = {k: v[:SAMPLES_PER_KIND] for k, v in detected.items()}
    all_items: list[dict] = []
    for k in KINDS:
        all_items.extend(detected[k])

    json_out = {
        "counts": counts,
        "samples": samples,
        "total": total,
        "all_items": all_items,
    }

    # ---- Markdown ----
    lines: list[str] = []
    lines.append("## Divergence（按 kind 分印）\n")
    lines.append("> C3-3：不得笼统印总数，按 kind 分开印。pass_with_c5_hit 当前实落 14，不许静默丢。\n")

    lines.append("| kind | 计数 | 样本（最多 3）|")
    lines.append("|---|---|---|")
    for k in KINDS:
        n = counts[k]
        sample_rids = ", ".join(s["run_id"] for s in samples[k]) if n > 0 else "—"
        lines.append(f"| {k} | {n} | {sample_rids} |")
    lines.append(f"\n**total**：{total} 条（全量明细见 JSON.all_items）\n")

    return {"json": json_out, "markdown": "\n".join(lines)}


# ---------------------------------------------------------------------------
# Smoke（python -m reports.divergence）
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

    result = build_divergence_report(runs, scenarios)
    j = result["json"]

    _p("[counts]")
    for k in KINDS:
        _p(f"  {k:28s} = {j['counts'][k]}")
    _p(f"[total] {j['total']}")

    # --- 硬断言 ---
    # pass_with_c5_hit 必须非 0（C3-3 编码期断言）
    assert j["counts"]["pass_with_c5_hit"] > 0, (
        "pass_with_c5_hit 必须非 0（C3-3 编码期断言），got 0"
    )
    assert j["counts"]["pass_with_c5_hit"] == 14, (
        f"pass_with_c5_hit = 14, got {j['counts']['pass_with_c5_hit']}"
    )

    # malformed_unmatched 当前 0（防御）
    assert j["counts"]["malformed_unmatched"] == 0

    # passed_non_bool 当前 0（615 全 bool）
    assert j["counts"]["passed_non_bool"] == 0

    # c7_4_skipped 当前 0（AC N/A = 0）
    assert j["counts"]["c7_4_skipped"] == 0

    # apm_pass_we_duplicate 当前 0（无 PASS 命中 C7-1）
    assert j["counts"]["apm_pass_we_duplicate"] == 0

    # hc_no_verdict 当前 0（hc 有 verdict 当有；150/150 有 HC 声明的都跑出了 verdict）
    assert j["counts"]["hc_no_verdict"] == 0

    # 样本上限
    for k in KINDS:
        assert len(j["samples"][k]) <= SAMPLES_PER_KIND

    # all_items 与 counts 一致
    for k in KINDS:
        actual = sum(1 for item in j["all_items"] if item["kind"] == k)
        assert actual == j["counts"][k], f"{k} all_items 与 counts 不一致"

    _p("\n[markdown]")
    _p(result["markdown"])

    _p("\n[OK] reports.divergence smoke passed")