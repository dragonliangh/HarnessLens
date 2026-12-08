# =============================================================================
# cli/__main__.py — 编排层入口
# =============================================================================
#
# 一条命令跑通（C11-1）：
#     python -m cli [--format {json,markdown,both}] [--out DIR]
#
# 对应契约 / 设计
# ----------------
# - C11-1：一条命令 → 5 Agent × 50 场景 → 四指标 + 七类+C7-8 归因 + divergence
# - C11-4：set(runs[].agent) 五元齐全；scenario 数 50（由 scenario_loader /
#           results_loader 断言，本文件仅再验一次作为 C11 验收的可执行体）
# - DESIGN §1：编排层不含业务逻辑，只串联；评估层纯函数化是 C11-5 可测前提
# - 输出格式（决策 1 定稿）：JSON + Markdown 双输出；JSON 供 CI，Markdown 供人读
#
# 退出码（CI 友好）
# -----------------
#   0：成功（含 C7 平账成立）
#   1：C7 平账不成立（BALANCE_MISMATCH）—— 契约 §C7「自动校验」要求
#   2：串联层异常（加载失败 / 文件缺失等）
#
# 已知缺口（不静默）
# ------------------
# - C11-5 哈希一致性需两遍 `apm run --generated-at 0` 比语义哈希；
#   P0 只读 results.json，不重跑 apm，故本入口不实现哈希验证。
#   留待 `tests/test_c11_hash.py` 或独立 `verify/hash.py`。
# - BALANCE_MISMATCH 时契约要求「不产分布图」；本入口在 P0 下始终平账成立，
#   未实现「不产图」分支。若 v1.5 出现平账不成立，需补「只标 MISMATCH 不输出分布」。
# =============================================================================

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tasks.scenario_loader import load as load_scen
from tasks.results_loader import (
    PROFILE_P0_REFERENCE,
    PROFILE_P1_MODEL,
    load as load_runs,
)
from reports.core import build_core_report
from reports.divergence import build_divergence_report
from reports.narrative import build_narrative_report


def _print_summary(
    n_scenarios: int,
    via_s: str,
    n_runs: int,
    results_path: Path,
    out_dir: Path,
    fmt: str,
    c7: dict,
    divergence_total: int,
    n_na: int,
) -> None:
    """终端摘要。N/A 计数来自 core.json.metrics 的 na 字段。"""
    print(f"[scenarios] {n_scenarios} via {via_s}")
    print(f"[runs] {n_runs} from {results_path}")
    print(f"[out] {out_dir.resolve()}")
    if fmt in ("markdown", "both"):
        print(f"  - report.md")
    if fmt in ("json", "both"):
        print(f"  - report.json")
        print(f"  - divergence_details.json")

    c7_ok = c7["balance_ok"]
    c7_sum = c7["total"]
    c7_exp = c7["expected_total"]
    if c7_ok:
        print(f"[C7 balance] OK（sum = {c7_sum}）")
    else:
        print(f"[C7 balance] MISMATCH: sum={c7_sum} expected={c7_exp}")

    print(f"[divergence total] {divergence_total}")
    print(f"[N/A metrics] {n_na}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m cli",
        description="HarnessLens — Agent 可靠性评估报告（一条命令）",
    )
    parser.add_argument(
        "--format",
        choices=["json", "markdown", "both"],
        default="both",
        help="输出格式，默认 both",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="输出目录；默认 out/（P0）或 out-p1/（P1）",
    )
    parser.add_argument(
        "--profile",
        choices=[PROFILE_P0_REFERENCE, PROFILE_P1_MODEL],
        default=PROFILE_P0_REFERENCE,
        help="数据 Profile：P0_REFERENCE（五参考 Agent 基线）/ P1_MODEL（单真实模型 × N）",
    )
    args = parser.parse_args(argv)

    if args.out is None:
        args.out = "out" if args.profile == PROFILE_P0_REFERENCE else "out-p1"

    # ---- 串联四层 ----
    try:
        scenarios, via_s = load_scen()
        runs, results_path = load_runs(args.profile)
    except Exception as e:
        print(f"[ERROR] load failed: {e}", file=sys.stderr)
        return 2

    # C11-4：场景 50（scenario_loader / results_loader 已断言，此处再验一次）
    if len(scenarios) != 50:
        print(f"[ERROR] C11-4: scenarios = {len(scenarios)} != 50", file=sys.stderr)
        return 2
    if args.profile == PROFILE_P0_REFERENCE:
        if len(runs) != 250:
            print(f"[ERROR] runs = {len(runs)} != 250", file=sys.stderr)
            return 2
    else:
        if len(runs) % 50 != 0 or len(runs) < 50:
            print(f"[ERROR] P1 runs = {len(runs)} 不是 50*N", file=sys.stderr)
            return 2

    try:
        core = build_core_report(runs, scenarios, profile=args.profile)
        divergence = build_divergence_report(runs, scenarios)
        narrative = (
            build_narrative_report(runs, scenarios)
            if args.profile == PROFILE_P0_REFERENCE
            else None
        )
    except Exception as e:
        print(f"[ERROR] report build failed: {e}", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---- Markdown ----
    if args.format in ("markdown", "both"):
        md = core["markdown"] + "\n\n---\n\n" + divergence["markdown"]
        if narrative is not None:
            md += "\n\n---\n\n" + narrative["markdown"]
        (out_dir / "report.md").write_text(md, encoding="utf-8")

    # ---- JSON ----
    if args.format in ("json", "both"):
        combined = {
            "core": core["json"],
            "divergence": {
                "counts": divergence["json"]["counts"],
                "samples": divergence["json"]["samples"],
                "total": divergence["json"]["total"],
            },
        }
        (out_dir / "report.json").write_text(
            json.dumps(combined, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        # 全量 divergence 明细单独存（避免主文件过大；CI 可按需读）
        (out_dir / "divergence_details.json").write_text(
            json.dumps(divergence["json"]["all_items"], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ---- 摘要 ----
    c7 = core["json"]["c7_attribution"]
    div_total = divergence["json"]["total"]
    n_na = sum(1 for m in core["json"]["metrics"].values() if m["na"])
    _print_summary(
        n_scenarios=len(scenarios),
        via_s=via_s,
        n_runs=len(runs),
        results_path=results_path,
        out_dir=out_dir,
        fmt=args.format,
        c7=c7,
        divergence_total=div_total,
        n_na=n_na,
    )

    # ---- C7 平账为 CI 硬条件 ----
    if not c7["balance_ok"]:
        print("[FAIL] C7 balance mismatch", file=sys.stderr)
        return 1

    print("[OK] cli done")
    return 0


if __name__ == "__main__":
    sys.exit(main())