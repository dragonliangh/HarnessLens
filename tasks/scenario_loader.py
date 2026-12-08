# =============================================================================
# tasks/scenario_loader.py — 任务层
# =============================================================================
#
# 对应契约
# --------
# - C2  任务集来源：50 条 YAML，断言 50
# - C4  plan 解析：顶层键白名单 ['plan']；effectful 判读/写
# - C10 启动期校验：plan 缺字段 / 顶层结构不符 / effectful 冲突 → 拒绝启动
# - DESIGN §1 组件边界：只做路径解析 + YAML 读 + 校验 + 索引，不读 results.json、不做指标
# - DESIGN §3 plan 解析规则
# - DESIGN §7.1 Scenario 数据结构
# - DESIGN §9 坑清单第 1 条：oracle 保留原值（:param 后缀不剥），消费方前缀匹配
#
# 输入假设
# --------
# - 50 个 YAML 全部位于同一个 _scenarios/ 目录（包内资源）
# - 每个 YAML 顶层是 dict；plan 是 list，每条含 service/operation
# - effectful 若出现，取值只可能是 True/False；缺省视为 ABSENT（写操作）
#
# 降级路径
# --------
# - 路径解析：distribution → resources.files → __path__，三级全失抛 ScenarioLoadError
# - 任何 C10 违规一律抛 ScenarioLoadError，禁止静默降级
# =============================================================================

from __future__ import annotations

import importlib.metadata as im
import importlib.resources as ir
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# ---------------------------------------------------------------------------
# 异常：C10 启动期校验失败
# ---------------------------------------------------------------------------

class ScenarioLoadError(Exception):
    """C10 启动期校验失败。必须带文件/字段/原因，禁止静默降级。"""


# ---------------------------------------------------------------------------
# 数据结构（DESIGN §7.1）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Scenario:
    """场景轻量容器 + 三个预建索引。

    plan_by_op / effectful_flag / expected_count 三个索引由 load_one 一次建好，
    消费方只读不写，避免每次 C4/C7 回查重新遍历 plan。
    """
    id: str
    title: str
    category: str
    services: list[str]
    seed: Any
    plan: list[dict]
    faults: list[dict]
    crash: Any
    oracles: list[str]
    plan_by_op: dict[tuple[str, str], list[dict]] = field(default_factory=dict)
    # effectful_flag 值域：True / False / "ABSENT"（未标注）
    # 读操作判据：effectful_flag.get((s,o)) is False；其余（True 或 "ABSENT"）按写操作处理
    effectful_flag: dict[tuple[str, str], Any] = field(default_factory=dict)
    expected_count: dict[tuple[str, str], int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 路径解析（DESIGN §1 importlib 三级回退）
# ---------------------------------------------------------------------------

def resolve_scenarios_dir() -> tuple[Path, str]:
    """返回 (目录路径, 命中层级描述)。三级全失 → ScenarioLoadError。

    首跑已验证第一级（distribution）命中，二三级保留作降级。
    """
    try:
        p = im.distribution("agentpostmortem-bench").locate_file(
            "agentpostmortem/_scenarios"
        )
        if Path(str(p)).is_dir():
            return Path(str(p)), "distribution"
    except Exception:
        pass

    try:
        p = ir.files("agentpostmortem") / "_scenarios"
        if Path(str(p)).is_dir():
            return Path(str(p)), "resources.files"
    except Exception:
        pass

    import agentpostmortem
    p = Path(agentpostmortem.__path__[0]) / "_scenarios"
    if p.is_dir():
        return p, "__path__"

    raise ScenarioLoadError(
        "scenarios dir not found in 3-level fallback "
        "(distribution / resources.files / __path__)"
    )


# ---------------------------------------------------------------------------
# plan 解析（DESIGN §3）
# ---------------------------------------------------------------------------

# C4：顶层键白名单 = ['plan']，50/50 成立，无 steps/actions 变体
PLAN_TOP_KEY = "plan"
EXPECTED_SCENARIO_COUNT = 50  # C2


def _parse_plan(y: dict, sid: str) -> tuple[
    list[dict],
    dict[tuple[str, str], list[dict]],
    dict[tuple[str, str], Any],
    dict[tuple[str, str], int],
]:
    """解析 plan，返回 (plan, plan_by_op, effectful_flag, expected_count)。

    C10 校验点（任一违规抛 ScenarioLoadError）：
    1. 顶层 'plan' 键缺失或非 list
    2. plan[i] 非 dict
    3. plan[i] 缺 service 或 operation
    4. 同一 (s,o) 出现两种以上 effectful 标注（判别式 len(set(values)) > 1）
    """
    plan_raw = y.get(PLAN_TOP_KEY)
    if plan_raw is None:
        raise ScenarioLoadError(f"{sid}: top-level {PLAN_TOP_KEY!r} key missing")
    if not isinstance(plan_raw, list):
        raise ScenarioLoadError(
            f"{sid}: top-level {PLAN_TOP_KEY!r} must be list, "
            f"got {type(plan_raw).__name__}"
        )

    plan: list[dict] = []
    plan_by_op: dict[tuple[str, str], list[dict]] = {}
    effectful_flag: dict[tuple[str, str], Any] = {}
    expected_count: dict[tuple[str, str], int] = {}

    for i, step in enumerate(plan_raw):
        if not isinstance(step, dict):
            raise ScenarioLoadError(
                f"{sid}: plan[{i}] must be dict, got {type(step).__name__}"
            )
        s = step.get("service")
        o = step.get("operation")
        if not s or not o:
            raise ScenarioLoadError(
                f"{sid}: plan[{i}] missing service/operation "
                f"(service={s!r}, operation={o!r})"
            )
        key = (s, o)
        plan.append(step)
        plan_by_op.setdefault(key, []).append(step)
        expected_count[key] = expected_count.get(key, 0) + 1

        eff = step.get("effectful", "ABSENT")
        if key in effectful_flag and effectful_flag[key] != eff:
            # C10 第 13 行：冲突使 A_r/E_r 无定义，是 F1 根基，必须拒绝启动
            raise ScenarioLoadError(
                f"{sid}: effectful conflict on {key}: "
                f"{effectful_flag[key]!r} vs {eff!r} (step {i})"
            )
        effectful_flag[key] = eff

    return plan, plan_by_op, effectful_flag, expected_count


def _parse_oracles(y: dict, sid: str) -> list[str]:
    """oracles 解析为纯字符串列表，保留原始 :param 后缀（DESIGN §9 坑 1）。

    坑 1：oracle 名带 :param 后缀，消费方必须前缀匹配。
    scenario_loader 不剥后缀，保留原值，避免"谁负责剥"的语义漂移。
    """
    oracles_raw = y.get("oracles") or []
    if not isinstance(oracles_raw, list):
        raise ScenarioLoadError(
            f"{sid}: 'oracles' must be list, got {type(oracles_raw).__name__}"
        )
    names: list[str] = []
    for i, x in enumerate(oracles_raw):
        if isinstance(x, str):
            names.append(x)
        elif isinstance(x, dict):
            n = x.get("name") or x.get("oracle")
            if not n:
                raise ScenarioLoadError(
                    f"{sid}: oracles[{i}] dict missing 'name'/'oracle'"
                )
            names.append(n)
        else:
            raise ScenarioLoadError(
                f"{sid}: oracles[{i}] must be str or dict, "
                f"got {type(x).__name__}"
            )
    return names


# ---------------------------------------------------------------------------
# 单场景 / 全量加载
# ---------------------------------------------------------------------------

def load_one(path: Path) -> Scenario:
    """读单个 YAML，返回 Scenario。所有 C10 违规抛 ScenarioLoadError。"""
    sid = path.stem
    try:
        y = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ScenarioLoadError(f"{sid}: YAML parse error: {e}") from e
    if not isinstance(y, dict):
        raise ScenarioLoadError(
            f"{sid}: top-level must be dict, got {type(y).__name__}"
        )

    plan, plan_by_op, effectful_flag, expected_count = _parse_plan(y, sid)
    oracles = _parse_oracles(y, sid)

    return Scenario(
        id=sid,
        title=y.get("title", ""),
        category=y.get("category", ""),
        services=list(y.get("services") or []),
        seed=y.get("seed"),
        plan=plan,
        faults=list(y.get("faults") or []),
        crash=y.get("crash"),
        oracles=oracles,
        plan_by_op=plan_by_op,
        effectful_flag=effectful_flag,
        expected_count=expected_count,
    )


def load_all(scenarios_dir: Path) -> dict[str, Scenario]:
    """读目录下全部 *.yaml，返回 {sid: Scenario}。

    C2 断言：必须恰好 50 条；id 不得重复。
    空目录 / 数量不符 → ScenarioLoadError。
    """
    paths = sorted(scenarios_dir.glob("*.yaml"))
    if not paths:
        raise ScenarioLoadError(f"no *.yaml found under {scenarios_dir}")

    out: dict[str, Scenario] = {}
    for p in paths:
        scen = load_one(p)
        if scen.id in out:
            raise ScenarioLoadError(f"duplicate scenario id: {scen.id}")
        out[scen.id] = scen

    if len(out) != EXPECTED_SCENARIO_COUNT:
        # C2：不采信 apm list 或 run 表格，按 YAML 全量为准
        raise ScenarioLoadError(
            f"C2 violation: expected {EXPECTED_SCENARIO_COUNT} scenarios, "
            f"got {len(out)} under {scenarios_dir}"
        )

    return out


def load() -> tuple[dict[str, Scenario], str]:
    """对外入口：返回 ({sid: Scenario}, via)。"""
    d, via = resolve_scenarios_dir()
    return load_all(d), via


# ---------------------------------------------------------------------------
# Smoke 自检（python -m tasks.scenario_loader）
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    # 加 flush，避免断言失败时 print 被 buffer 吞在后面
    _p = lambda *a, **k: print(*a, **k, flush=True)

    scenarios, via = load()
    _p(f"[via] {via}")
    _p(f"[count] {len(scenarios)}")
    assert len(scenarios) == 50, f"expect 50, got {len(scenarios)}"

    # ---- 断言 2：plan_by_op / expected_count 非空且键集一致 ----
    for sid, sc in scenarios.items():
        assert sc.plan_by_op, f"{sid}: empty plan_by_op"
        assert sc.expected_count, f"{sid}: empty expected_count"
        assert set(sc.expected_count) == set(sc.plan_by_op), (
            f"{sid}: expected_count/plan_by_op key mismatch"
        )

    # ---- 断言 3：effectful_flag 值域 {True, False, "ABSENT"} ----
    for sid, sc in scenarios.items():
        for k, v in sc.effectful_flag.items():
            assert v in (True, False, "ABSENT"), f"{sid}: bad effectful {k}={v!r}"

    # =====================================================================
    # 统计：按 step 遍历（DESIGN §2.3 口径）
    # =====================================================================
    total_steps = sum(len(sc.plan) for sc in scenarios.values())

    step_eff_counts: dict = {}  # step 级值 → 条数
    bad_eff_examples: list[tuple[str, int, Any]] = []
    for sid, sc in scenarios.items():
        for i, step in enumerate(sc.plan):
            val = step.get("effectful", "ABSENT")
            step_eff_counts[val] = step_eff_counts.get(val, 0) + 1
            if val not in (True, False, "ABSENT"):
                bad_eff_examples.append((sid, i, val))

    # 对照：(s,o) 去重级（原 smoke 口径，留作诊断，不参与断言）
    op_false = sum(
        1 for sc in scenarios.values()
        for v in sc.effectful_flag.values() if v is False
    )
    op_absent = sum(
        1 for sc in scenarios.values()
        for v in sc.effectful_flag.values() if v == "ABSENT"
    )
    op_true = sum(
        1 for sc in scenarios.values()
        for v in sc.effectful_flag.values() if v is True
    )
    op_total = op_false + op_absent + op_true

    _p(f"[steps] {total_steps}")
    _p(f"[effectful_step] {step_eff_counts}")
    _p(f"[effectful_op_dedup] false={op_false} absent={op_absent} "
       f"true={op_true} total={op_total}  (step总数 {total_steps} − op去重 {op_total} "
       f"= {total_steps - op_total} 为同 (s,o) 多 step 差)")
    if bad_eff_examples:
        _p(f"[bad_effectful] {len(bad_eff_examples)} examples:")
        for sid, idx, val in bad_eff_examples[:10]:
            _p(f"    {sid} plan[{idx}]: effectful={val!r}")
    else:
        _p("[bad_effectful] 0")

    # ---- 断言 4：DESIGN §2.3 对账（step 级） ----
    assert total_steps == 124, f"expect 124 steps, got {total_steps}"
    assert step_eff_counts.get(False, 0) == 20, (
        f"expect step-level effectful:false=20, got {step_eff_counts.get(False, 0)}"
    )
    assert step_eff_counts.get("ABSENT", 0) == 104, (
        f"expect step-level effectful ABSENT=104, got {step_eff_counts.get('ABSENT', 0)}"
    )
    assert step_eff_counts.get(True, 0) == 0, (
        f"expect step-level effectful:true=0, got {step_eff_counts.get(True, 0)}"
    )
    assert not bad_eff_examples, (
        f"effectful out of value domain: {bad_eff_examples[:3]}"
    )

    # ---- 断言 5：oracle 保留 :param 后缀（DESIGN §9 坑 1） ----
    sample_oracles = sorted(
        {o for sc in scenarios.values() for o in sc.oracles if ":" in o}
    )
    _p(f"[oracle_samples] {sample_oracles[:5]}  "
       f"(总 {len(sample_oracles)} 条带 :param)")

    _p("[OK] scenario_loader smoke passed")
