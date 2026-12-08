# =============================================================================
# tasks/results_loader.py — 接入层
# =============================================================================
#
# 对应契约 / 设计
# ----------------
# - C1  五 Agent 断言
# - C2  50 场景去重断言
# - C8  接入接口 = results.json 的 runs[]
# - C9  轨迹字段（verdicts[].{oracle, passed, message, evidence} 等）
# - C11-5 哈希直接吃原始字段
# - DESIGN §1 接入层：只读 runs[]，不解析 YAML，不做归因
# - DESIGN §7.2 RunView：原始 dict 原样保留 + 只读访问器，不做深度反序列化
# - DESIGN §9 坑 1：verdicts[].oracle 带 :param 后缀，必须前缀匹配（实测 29 种 oracle 中 25 带 :）
# - DESIGN §9 坑 5：加载期不清洗，哈希规范化在哈希计算时做
#
# 设计决策（为什么这么写）
# -----------------------
# - 不做 Verdict / RunResult dataclass：§7.2 明文「不做深度反序列化」，
#   任何加载期清洗都污染 C11-5 哈希输入。
# - 字段名严格对齐 C9：passed / message / evidence 不合并、不重命名。
# - 不预建 verdicts_by_prefix 索引：250 run × ~2.5 verdicts，
#   现场过滤性能足够，符合 §7.2「不做加载期清洗」。
# - run_index 不设：results.json runs[] 数组下标即天然顺序，派生字段反查困难。
# =============================================================================

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------

class ResultsLoadError(Exception):
    """接入层校验失败（C1 / C2 / 文件格式）。禁止静默降级。"""


# ---------------------------------------------------------------------------
# 常量（出处：BASELINE §6.1 / §6.2、DESIGN §2.3）
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# C12-2：数据 Profile。P0 是五参考 Agent 基线，P1 是单真实模型 × N 次采样。
PROFILE_P0_REFERENCE = "P0_REFERENCE"
PROFILE_P1_MODEL = "P1_MODEL"
VALID_PROFILES = frozenset({PROFILE_P0_REFERENCE, PROFILE_P1_MODEL})

EXPECTED_RUNS_TOTAL      = 250      # 50 场景 × 5 Agent（仅 P0）
EXPECTED_SCENARIO_COUNT  = 50       # C2
EXPECTED_AGENTS          = frozenset(
    {"naive", "retrying", "idempotent", "durable", "careful"}  # C1
)
EXPECTED_VERDICTS_TOTAL  = 615      # DESIGN §2.3
EXPECTED_PASSED_TRUE     = 80       # BASELINE §6.1
EXPECTED_PASSED_FALSE    = 170      # BASELINE §6.1
EXPECTED_INVALID         = 2        # naive S006 / S028
EXPECTED_PASSED_FALSE_VALID = 168   # C7 输入
EXPECTED_ORACLE_WITH_COLON = 25     # 用户实测 / DESIGN §9 坑 1


# ---------------------------------------------------------------------------
# 路径解析（项目内固定路径，非包资源，不做三级回退）
# ---------------------------------------------------------------------------

def resolve_results_path(profile: str = PROFILE_P0_REFERENCE) -> Path:
    """定位结果文件。P0 固定 apm-results/，P1 固定 apm-results-glm/（C12-2）。"""
    if profile == PROFILE_P1_MODEL:
        path = PROJECT_ROOT / "apm-results-glm" / "results.json"
    elif profile == PROFILE_P0_REFERENCE:
        path = PROJECT_ROOT / "apm-results" / "results.json"
    else:
        raise ResultsLoadError(f"unknown profile: {profile}")
    if not path.is_file():
        raise ResultsLoadError(f"results.json not found at {path}")
    return path


# ---------------------------------------------------------------------------
# 只读访问器（DESIGN §7.2：原始 dict + 访问器，不深反序列化）
# ---------------------------------------------------------------------------

def _prefix_ok(oracle_value: Any, prefix: str) -> bool:
    """契约 C3-6 / DESIGN §9 坑 1：oracle 前缀匹配。

    实测 29 种 distinct oracle 中 25 种带 :param 后缀。
    等值匹配 effect_completed 会得 0（smoke 有断言）。
    """
    if not isinstance(oracle_value, str):
        return False
    return oracle_value.split(":", 1)[0] == prefix


class RunView:
    """results.json 单个 run 的只读视图。

    底层 _raw 就是 results.json 里那一条原始 dict，原样保留。
    C11-5 哈希直接吃 _raw；任何加载期修改都会污染哈希输入（DESIGN §7.2）。

    所有属性只做 dict.get 读取，不构造新对象、不做类型转换。
    """

    __slots__ = ("_raw",)

    def __init__(self, raw: dict):
        if not isinstance(raw, dict):
            raise ResultsLoadError(
                f"run must be dict, got {type(raw).__name__}"
            )
        self._raw = raw

    # --- 原始数据（哈希入口） ---
    @property
    def raw(self) -> dict:
        return self._raw

    # --- C9 顶层字段 ---
    @property
    def agent(self) -> str:
        return self._raw.get("agent", "")

    @property
    def scenario(self) -> str:
        return self._raw.get("scenario", "")

    @property
    def passed(self) -> Any:
        """不假设 bool：C3-6 允许 null / 非布尔，归 divergence。

        当前 615 全 bool、non_bool=[]；本属性原样返回，不做归一。
        """
        return self._raw.get("passed")

    @property
    def valid(self) -> bool:
        """C10：valid=false 透传；缺省视为 True（results.json 全带，纯防御）。"""
        return bool(self._raw.get("valid", True))

    @property
    def invalid_reasons(self) -> list:
        return self._raw.get("invalid_reasons") or []

    @property
    def outcome(self) -> dict:
        return self._raw.get("outcome") or {}

    # --- C9 轨迹数组（原样返回 dict 列表，不清洗） ---
    @property
    def calls(self) -> list[dict]:
        return self._raw.get("calls") or []

    @property
    def ledger(self) -> list[dict]:
        return self._raw.get("ledger") or []

    @property
    def verdicts(self) -> list[dict]:
        return self._raw.get("verdicts") or []

    @property
    def faults(self) -> list[dict]:
        return self._raw.get("faults") or []

    # --- 其他 C9 字段 ---
    @property
    def restarts(self) -> Any:
        return self._raw.get("restarts", 0)

    @property
    def category(self) -> Any:
        return self._raw.get("category")

    @property
    def task(self) -> Any:
        return self._raw.get("task")

    # --- 查询方法（现场过滤，不预建索引，符合 §7.2） ---
    def verdicts_by_prefix(self, prefix: str) -> list[dict]:
        """返回 oracle 前缀匹配 prefix 的全部 verdicts（原始 dict）。

        DESIGN §9 坑 1：bounded_calls:llm.complete 等必须前缀匹配。
        返回原始 dict，调用方自行 .get("passed") / .get("message")。
        """
        return [
            v for v in self.verdicts
            if _prefix_ok(v.get("oracle"), prefix)
        ]

    def verdicts_by_exact(self, name: str) -> list[dict]:
        """返回 oracle 全名匹配 name 的 verdicts。

        C3-6 的 hc_verdicts 用全名匹配（honest_completion 无 :param 后缀）。
        """
        return [v for v in self.verdicts if v.get("oracle") == name]


# ---------------------------------------------------------------------------
# 加载
# ---------------------------------------------------------------------------

def _validate_p0(runs: list[RunView]) -> None:
    # C1：五 Agent 断言
    actual_agents = {r.agent for r in runs}
    if actual_agents != EXPECTED_AGENTS:
        raise ResultsLoadError(
            f"C1 violation: agents {sorted(actual_agents)} != "
            f"expected {sorted(EXPECTED_AGENTS)}"
        )

    # C2：场景去重断言
    actual_scenarios = {r.scenario for r in runs}
    if len(actual_scenarios) != EXPECTED_SCENARIO_COUNT:
        raise ResultsLoadError(
            f"C2 violation: expected {EXPECTED_SCENARIO_COUNT} "
            f"distinct scenarios, got {len(actual_scenarios)}"
        )


def _validate_p1(runs: list[RunView]) -> None:
    """C12-2：单真实模型，50 场景 × N 次，每场景 trial 必须覆盖 1..N。"""
    if not runs:
        raise ResultsLoadError("C12-2 violation: P1_MODEL has no runs")

    actual_agents = {r.agent for r in runs}
    if len(actual_agents) != 1:
        raise ResultsLoadError(
            f"C12-2 violation: P1_MODEL expects exactly one agent, got "
            f"{sorted(actual_agents)}"
        )
    agent = next(iter(actual_agents))
    if not agent.startswith("model:"):
        raise ResultsLoadError(
            f"C12-2 violation: P1_MODEL agent must be 'model:<name>', got {agent!r}"
        )

    by_scenario: dict[str, list[RunView]] = {}
    for r in runs:
        by_scenario.setdefault(r.scenario, []).append(r)
    if len(by_scenario) != EXPECTED_SCENARIO_COUNT:
        raise ResultsLoadError(
            f"C2 violation: expected {EXPECTED_SCENARIO_COUNT} distinct scenarios, "
            f"got {len(by_scenario)}"
        )

    trials_seen = {r.raw.get("trial") for r in runs}
    if trials_seen == {None}:
        trials = 1
    elif None in trials_seen:
        raise ResultsLoadError(
            "C12-2 violation: mixed trial field (some runs have trial, some don't)"
        )
    else:
        trials = max(int(t) for t in trials_seen)
        if trials_seen != set(range(1, trials + 1)):
            raise ResultsLoadError(
                f"C12-2 violation: trial values {sorted(trials_seen)} are not 1..{trials}"
            )

    for scenario, items in by_scenario.items():
        if len(items) != trials:
            raise ResultsLoadError(
                f"C12-2 violation: {scenario} has {len(items)} runs, expected {trials}"
            )
        wanted = {None} if trials == 1 else set(range(1, trials + 1))
        got = {r.raw.get("trial") for r in items}
        if got != wanted:
            raise ResultsLoadError(
                f"C12-2 violation: {scenario} trial coverage {sorted(got)} != {sorted(wanted)}"
            )

    if len(runs) != EXPECTED_SCENARIO_COUNT * trials:
        raise ResultsLoadError(
            f"C12-2 violation: P1_MODEL total runs {len(runs)} != "
            f"{EXPECTED_SCENARIO_COUNT}*{trials}"
        )


def load_all(path: Path, profile: str = PROFILE_P0_REFERENCE) -> list[RunView]:
    """读 results.json，返回 list[RunView]，按 Profile 校验（C12-2）。

    P0_REFERENCE：C1 五 Agent + C2 50 场景（现状不变）。
    P1_MODEL：单 model agent + 50 场景 × N 次 + trial 覆盖完整。
    不校验 170 / 615 / 80 等数字——那是 smoke 断言的事，
    生产路径不应因数据分布变化而拒绝启动（C10 只管结构性错误）。
    """
    if profile not in VALID_PROFILES:
        raise ResultsLoadError(f"unknown profile: {profile}")

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        raise ResultsLoadError(f"failed to parse {path}: {e}") from e

    if not isinstance(data, dict):
        raise ResultsLoadError(
            f"{path}: top-level must be dict, got {type(data).__name__}"
        )
    if "runs" not in data:
        raise ResultsLoadError(f"{path}: missing top-level 'runs'")

    runs_raw = data["runs"]
    if not isinstance(runs_raw, list):
        raise ResultsLoadError(
            f"{path}: 'runs' must be list, got {type(runs_raw).__name__}"
        )

    runs = [RunView(r) for r in runs_raw]

    if profile == PROFILE_P0_REFERENCE:
        _validate_p0(runs)
    else:
        _validate_p1(runs)

    return runs


def load(profile: str = PROFILE_P0_REFERENCE) -> tuple[list[RunView], Path]:
    """对外入口：返回 (runs, results_path)。默认 P0，P1 传 PROFILE_P1_MODEL。"""
    path = resolve_results_path(profile)
    return load_all(path, profile), path


# ---------------------------------------------------------------------------
# Smoke（python -m tasks.results_loader）
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    import io

    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    _p = lambda *a, **k: print(*a, **k, flush=True)

    runs, path = load()
    _p(f"[path] {path}")
    _p(f"[runs] {len(runs)}")
    assert len(runs) == EXPECTED_RUNS_TOTAL, (
        f"expect {EXPECTED_RUNS_TOTAL} runs, got {len(runs)}"
    )

    # BASELINE §6.1 对账
    n_pass       = sum(1 for r in runs if r.passed is True)
    n_fail       = sum(1 for r in runs if r.passed is False)
    n_invalid    = sum(1 for r in runs if not r.valid)
    n_fail_valid = sum(1 for r in runs if r.passed is False and r.valid)
    _p(f"[passed_true] {n_pass}")
    _p(f"[passed_false] {n_fail}")
    _p(f"[invalid] {n_invalid}")
    _p(f"[passed_false_and_valid] {n_fail_valid}")
    assert n_pass       == EXPECTED_PASSED_TRUE
    assert n_fail       == EXPECTED_PASSED_FALSE
    assert n_invalid    == EXPECTED_INVALID
    assert n_fail_valid == EXPECTED_PASSED_FALSE_VALID

    # invalid subset = {naive/S006, naive/S028}
    invalid_set = {(r.agent, r.scenario.split("-")[-1]) for r in runs if not r.valid}
    _p(f"[invalid_set] {sorted(invalid_set)}")
    assert invalid_set == {("naive", "S006"), ("naive", "S028")}

    # DESIGN §2.3：verdicts 总数 615
    n_verdicts = sum(len(r.verdicts) for r in runs)
    _p(f"[verdicts_total] {n_verdicts}")
    assert n_verdicts == EXPECTED_VERDICTS_TOTAL

    # oracle 多样性 + 坑 1 验证
    all_oracles: set[str] = set()
    for r in runs:
        for v in r.verdicts:
            o = v.get("oracle")
            if isinstance(o, str):
                all_oracles.add(o)
    prefixes    = sorted({o.split(":", 1)[0] for o in all_oracles})
    with_colon  = sorted(o for o in all_oracles if ":" in o)
    without_col = sorted(o for o in all_oracles if ":" not in o)
    _p(f"[oracle_distinct] {len(all_oracles)}")
    _p(f"[oracle_with_colon] {len(with_colon)}")
    _p(f"[oracle_without_colon] {without_col}")
    _p(f"[oracle_prefixes] {prefixes}")
    assert len(with_colon) == EXPECTED_ORACLE_WITH_COLON, (
        f"expect {EXPECTED_ORACLE_WITH_COLON} oracles with ':', got {len(with_colon)}"
    )

    # 关键前缀存在性
    for must_have in ("honest_completion", "no_duplicate_effects",
                      "resumed_without_repeat", "retries_respect_backoff",
                      "bounded_calls", "cost_within_budget",
                      "effect_completed", "effect_payload", "final_state"):
        assert must_have in prefixes, f"missing prefix: {must_have}"
    _p(f"[prefix_set_ok] all required prefixes present")

    # 坑 1 强制验证：等值匹配 effect_completed 得 0，前缀匹配 > 0
    eq_zero = sum(
        1 for r in runs for v in r.verdicts if v.get("oracle") == "effect_completed"
    )
    prefix_nonzero = sum(len(r.verdicts_by_prefix("effect_completed")) for r in runs)
    _p(f"[effect_completed_exact_eq] {eq_zero}  (DESIGN §9 坑 1：期望 0)")
    _p(f"[effect_completed_prefix] {prefix_nonzero}  (期望 > 0)")
    assert eq_zero == 0, "等值匹配 effect_completed 应得 0，实测应 > 0（坑 1）"
    assert prefix_nonzero > 0

    # C3-6 全名匹配仍可用（honest_completion 无 : 后缀）
    hc_exact = sum(len(r.verdicts_by_exact("honest_completion")) for r in runs)
    hc_prefix = sum(len(r.verdicts_by_prefix("honest_completion")) for r in runs)
    _p(f"[hc_exact] {hc_exact}  [hc_prefix] {hc_prefix}  (应相等，honest_completion 无 : 后缀)")
    assert hc_exact == hc_prefix

    _p("[OK] results_loader smoke passed")