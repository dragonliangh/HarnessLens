# =============================================================================
# tests/test_c11.py — C11 验收测试（C11-1~4 + C11-6~8）
# =============================================================================
#
# 覆盖：
#   C11-1  一条命令 → 四指标 + 七类+C7-8 归因 + divergence
#   C11-2  每条失败有且仅有一个归因（八桶 sum = 170），带证据指针（C7-2b 透明）
#   C11-3  所有 N/A 显式标注原因
#   C11-4  五 agent 齐全 + scenario 数 50
#   C11-6  S001 双 agent 对照
#   C11-7  careful 48/50，失败集 {S008, S017}，S022 作废
#   C11-8a/b/c/d/e/f  循环三桶叙事验证六子条
#
# 不覆盖：
#   C11-5  哈希一致性 → tests/test_c11_hash.py（需跑两遍 apm run）
#
# 设计要点：
# - pytest fixture（session 级别）避免重复加载 250 run + 50 YAML
# - 与 smoke 不重复：smoke 验证「模块内部正确」，本测试验证「C11 契约对外可执行」
# - C11-1 用 cli_main() 直接调用而非 subprocess（更快，不依赖控制台编码）
# =============================================================================

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import pytest

# 项目根入 sys.path（pytest 从项目根运行时通常已包含，此处显式保险）
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tasks.scenario_loader import load as load_scen
from tasks.results_loader import load as load_runs
from metrics.c7 import aggregate_c7, c7_classify
from metrics.actually_completed import compute_ac
from metrics.loops import compute_loops
from reports.core import build_core_report
from reports.divergence import build_divergence_report
from reports.narrative import build_narrative_report
from cli.__main__ import main as cli_main


# ---------------------------------------------------------------------------
# Fixtures（session 级别）
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def scenarios():
    sc, _ = load_scen()
    return sc


@pytest.fixture(scope="session")
def runs():
    r, _ = load_runs()
    return r


@pytest.fixture(scope="session")
def scen_lookup(scenarios):
    """run.scenario (APM-S001) → Scenario（APM-S001-xxx）。"""
    def _lookup(run_scen: str):
        for sid, sc in scenarios.items():
            if sid == run_scen or sid.startswith(run_scen + "-"):
                return sc
        short = run_scen.split("-")[-1]
        for sid, sc in scenarios.items():
            parts = sid.split("-")
            if len(parts) >= 2 and parts[1] == short:
                return sc
        return None
    return _lookup


@pytest.fixture(scope="session")
def core(runs, scenarios):
    return build_core_report(runs, scenarios)


@pytest.fixture(scope="session")
def divergence(runs, scenarios):
    return build_divergence_report(runs, scenarios)


@pytest.fixture(scope="session")
def narrative(runs, scenarios):
    return build_narrative_report(runs, scenarios)


# ---------------------------------------------------------------------------
# C11-1：一条命令跑通
# ---------------------------------------------------------------------------

def test_c11_1_one_command(tmp_path):
    """C11-1：一条命令 → 四指标 + 七类+C7-8 归因 + divergence。"""
    rc = cli_main(["--out", str(tmp_path), "--format", "both"])
    assert rc == 0, f"cli 退出码 {rc} != 0"
    assert (tmp_path / "report.md").is_file()
    assert (tmp_path / "report.json").is_file()
    assert (tmp_path / "divergence_details.json").is_file()
    # report.md 必须包含四块
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    for section in ("## 元数据", "## C7 失败归因", "## Divergence", "## 叙事验证"):
        assert section in md, f"report.md 缺区块：{section}"


# ---------------------------------------------------------------------------
# C11-2：每条失败有且仅有一个归因
# ---------------------------------------------------------------------------

def test_c11_2_one_attribution_per_failure(runs, scenarios):
    """C11-2：每条失败有且仅有一个归因（八桶 sum = 170），C7-2b 子标记透明。"""
    c7 = aggregate_c7(runs, scenarios)
    assert c7["balance_ok"], c7["balance_mismatch"]
    assert c7["total"] == c7["expected_total"] == 170

    # 八桶具体数字（与 CONTRACT §C7 定盘一致）
    b = c7["buckets"]
    assert b["C7-1"] == 47
    assert b["C7-8"] == 36
    assert b["C7-2"] == 51
    assert b["C7-3"] == 0
    assert b["C7-4"] == 0
    assert b["C7-5"] == 27
    assert b["C7-6"] == 0
    assert b["C7-7"] == 7
    assert b["不可归因"] == 0
    assert b["invalid"] == 2

    # C7-2b 子标记：C7-2 内 12 条 plan 外操作 run
    assert c7["c7_2b"] == 12

    # 唯一归因的结构性保证：c7_classify 是 if-elif-else 链，第一命中即 return
    # 再分类一遍，结果稳定（幂等）
    for r in runs:
        if r.passed is not False or not r.valid:
            continue
        scen = next(
            (sc for sid, sc in scenarios.items()
             if sid == r.scenario or sid.startswith(r.scenario + "-")),
            None,
        )
        if scen is None:
            continue
        a = c7_classify(r, scen)
        b2 = c7_classify(r, scen)
        assert a == b2, f"{r.agent}/{r.scenario}: c7_classify 非幂等"


# ---------------------------------------------------------------------------
# C11-3：所有 N/A 显式标注原因
# ---------------------------------------------------------------------------

def test_c11_3_na_explicit_reason(core):
    """C11-3：所有 N/A 显式标注原因。"""
    metrics = core["json"]["metrics"]
    for name, m in metrics.items():
        if m["na"]:
            assert m["na_reason"], f"metrics.{name} na=True 但 na_reason 为空"

    # 当前数据下所有指标均非 N/A（纯防御未来）
    na_count = sum(1 for m in metrics.values() if m["na"])
    assert na_count == 0, f"当前数据应无 N/A 指标，got {na_count}"


# ---------------------------------------------------------------------------
# C11-4：五 agent + 50 场景
# ---------------------------------------------------------------------------

def test_c11_4_five_agents_50_scenarios(runs):
    """C11-4：set(runs[].agent) 五元齐全；scenario 去重 = 50。"""
    assert {r.agent for r in runs} == {
        "naive", "retrying", "idempotent", "durable", "careful"
    }
    assert len({r.scenario for r in runs}) == 50
    assert len(runs) == 250


# ---------------------------------------------------------------------------
# C11-6：S001 双 agent 对照
# ---------------------------------------------------------------------------

def test_c11_6_s001_narrative(runs):
    """C11-6：S001.naive.applied=1 且 PASS；S001.retrying.applied=2 且 FAIL。"""
    def find(agent: str):
        return next(
            r for r in runs
            if r.agent == agent and r.scenario.split("-")[-1] == "S001"
        )

    naive = find("naive")
    retrying = find("retrying")

    assert naive.passed is True
    naive_applied = sum(1 for l in naive.ledger if l.get("applied") is True)
    assert naive_applied == 1, f"S001.naive.applied = {naive_applied}, 期望 1"

    assert retrying.passed is False
    retrying_applied = sum(1 for l in retrying.ledger if l.get("applied") is True)
    assert retrying_applied == 2, f"S001.retrying.applied = {retrying_applied}, 期望 2"


# ---------------------------------------------------------------------------
# C11-7：careful 48/50
# ---------------------------------------------------------------------------

def test_c11_7_careful_48_50(runs):
    """C11-7：careful 48/50，失败集 {S008, S017}，S022 作废（实际 PASS）。"""
    careful = [r for r in runs if r.agent == "careful"]
    assert len(careful) == 50

    pass_count = sum(1 for r in careful if r.passed is True)
    assert pass_count == 48, f"careful PASS = {pass_count}, 期望 48"

    fails = sorted(r.scenario.split("-")[-1] for r in careful if r.passed is False)
    assert fails == ["S008", "S017"], f"careful 失败集 = {fails}, 期望 ['S008', 'S017']"

    # S022 作废：careful 实际 PASS
    s022 = next(r for r in careful if r.scenario.split("-")[-1] == "S022")
    assert s022.passed is True


# ---------------------------------------------------------------------------
# C11-8：循环三桶叙事验证（六个子条）
# ---------------------------------------------------------------------------

def test_c11_8a_three_buckets(core):
    """C11-8a：三桶 44/27/46，分母 168。"""
    c5 = core["json"]["c5_loops"]
    assert (c5["c1"], c5["c2"], c5["c3"]) == (44, 27, 46)
    assert c5["c5_hit"] == 14
    assert c5["only_c2"] == 26


def test_c11_8b_c7_8_agent_distribution(runs, scen_lookup):
    """C11-8b：C7-8 = 36 条，agent 分布 naive 9 / retrying 9 / idempotent 9 / durable 9。"""
    c78 = []
    for r in runs:
        if r.passed is not False or not r.valid:
            continue
        scen = scen_lookup(r.scenario)
        if scen is None:
            continue
        if c7_classify(r, scen) == "C7-8":
            c78.append(r)

    assert len(c78) == 36, f"C7-8 = {len(c78)}, 期望 36"
    dist = Counter(r.agent for r in c78)
    assert dict(dist) == {
        "naive": 9, "retrying": 9, "idempotent": 9, "durable": 9
    }, f"C7-8 agent 分布 {dict(dist)}"


def test_c11_8c_c7_2_count(core):
    """C11-8c：C7-2 = 51（含 +12 orphan 流入）。"""
    assert core["json"]["c7_attribution"]["buckets"]["C7-2"] == 51


def test_c11_8d_bucket3_ne_n3(core):
    """C11-8d：桶3（c3 成功后重放 46）≠ C3-2a 的 n₃（退避合规 6）。"""
    c5 = core["json"]["c5_loops"]
    backoff = core["json"]["backoff"]
    assert c5["c3"] == 46
    assert backoff["n3"] == 6
    assert c5["c3"] != backoff["n3"], "口径隔离：两数语义不同，禁止对齐"


def test_c11_8e_s019_anchor(runs, scen_lookup):
    """C11-8e：S019 naive 归 C7-8，c1=True c3=False。"""
    s019 = next(
        r for r in runs
        if r.agent == "naive" and r.scenario.split("-")[-1] == "S019"
    )
    scen = scen_lookup(s019.scenario)
    assert scen is not None

    assert c7_classify(s019, scen) == "C7-8"

    c5 = compute_loops(s019, scen)
    assert c5["c1"] is True
    assert c5["c3"] is False


def test_c11_8f_reproducible(core, runs, scenarios):
    """C11-8f：三桶与八桶数字可由程序复算，不硬编码。"""
    core2 = build_core_report(runs, scenarios)
    assert core["json"]["c5_loops"] == core2["json"]["c5_loops"]
    assert core["json"]["c7_attribution"] == core2["json"]["c7_attribution"]
    assert core["json"]["backoff"] == core2["json"]["backoff"]


# ---------------------------------------------------------------------------
# 附加：报告层一致性（不作为 C11 条款，作为交付证据）
# ---------------------------------------------------------------------------

def test_report_layers_consistent(core, divergence, narrative):
    """报告三层输出相互一致，无内部矛盾。"""
    # 1. divergence 的 pass_with_c5_hit 与 c5_loops.c5_hit 一致
    c5_hit_report = core["json"]["c5_loops"]["c5_hit"]
    c5_hit_div = divergence["json"]["counts"]["pass_with_c5_hit"]
    assert c5_hit_report == c5_hit_div == 14

    # 2. narrative 的 C11-6~8 全 ✅
    md = narrative["markdown"]
    for k in ("C11-6", "C11-7", "C11-8b", "C11-8e"):
        assert f"✅ {k} 成立" in md, f"narrative.{k} 未成立"