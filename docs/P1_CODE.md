# P1 完整代码附录

> 以下为 `main`（`0e757f2`）当前文件原样，注释未删改。  
> 文件头、`# ----` 分节、关键分支的“为什么”注释，就是仓库既有注释风格。  
> 若代码与本文不一致，以 `git show <commit>:<path>` 为准。


## `p1/run_glm.py`

```python
"""P1 GLM 接入薄包装（契约 C12-1）。

只做四件事：
1. 读 `.env`（APM 子进程只认 os.environ，不认 .env）；
2. 按场景串行调用 APM 原生 CLI（`apm run --model ... --trials N`）；
3. 429 / 1305 / “访问量过大” 指数退避重试，已完成的场景直接续跑（C12-5）；
4. 把各场景的 APM 原生结果合并为一份 `results.json`（schema/summary/reliability 全部复用 APM）。

不自建 Agent、不自建 Mock World（C12-2）。
用法：
    python -m p1.run_glm --only APM-S001 APM-S004 --trials 3 --out apm-results-glm-pilot
    python -m p1.run_glm --trials 3
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agentpostmortem import __version__ as apm_version  # noqa: E402
import agentpostmortem.agents  # noqa: E402,F401  # 必须早于 report.results，规避 APM 循环导入
from agentpostmortem.report.results import (  # noqa: E402
    SCHEMA_VERSION,
    TOOL_NAME,
    dumps,
    summarize,
    summarize_reliability,
)
from tasks import scenario_loader  # noqa: E402

RETRY_PATTERNS = ("429", "1305", "访问量过大", "too many requests", "rate limit")


class RunError(RuntimeError):
    """APM 调用失败且不可重试。"""


def _apm_exe() -> str:
    found = shutil.which("apm")
    if found:
        return found
    exe = ROOT / ".venv" / "Scripts" / "apm.exe"
    if exe.is_file():
        return str(exe)
    raise RunError("apm not found: activate .venv or add .venv/Scripts to PATH")


def _scenario_ids(only: list[str] | None) -> list[str]:
    scenarios, _source = scenario_loader.load()
    # tasks.scenario_loader 的 id 是完整 slug（APM-S001-...），APM CLI 用短 id（APM-S001）
    by_slug = {slug: "-".join(slug.split("-")[:2]) for slug in scenarios}
    by_id = {sid: sid for sid in by_slug.values()}
    ids = sorted(by_id)
    if only:
        resolved: list[str] = []
        for name in only:
            sid = name if name in by_id else by_slug.get(name)
            if sid is None:
                raise RunError(f"unknown scenario id: {name}")
            if sid not in resolved:
                resolved.append(sid)
        return resolved
    return ids


def _completed(part: Path, trials: int, model_agent: str) -> bool:
    path = part / "results.json"
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    runs = data.get("runs")
    if not isinstance(runs, list) or len(runs) != trials:
        return False
    if any(r.get("agent") != model_agent for r in runs):
        return False
    wanted = {r.get("trial") for r in runs} if trials > 1 else {None}
    return wanted == {r.get("trial") for r in runs}


def _run_one(
    apm: str,
    scenario: str,
    model: str,
    base_url: str,
    key_env: str,
    trials: int,
    part: Path,
    max_retries: int,
    retry_base: float,
    timeout: float,
) -> None:
    cmd = [
        apm, "run",
        "--scenario", scenario,
        "--model", model,
        "--base-url", base_url,
        "--api-key-env", key_env,
        "--trials", str(trials),
        "--temperature", "0",
        "--generated-at", "0",
        "--out", str(part),
    ]
    for attempt in range(max_retries + 1):
        started = time.time()
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=os.environ.copy(),
        )
        if proc.returncode == 0:
            print(f"  [ok] {scenario} {time.time() - started:.0f}s", flush=True)
            return
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-4:]
        text = "\n".join(tail)
        if any(p.lower() in text.lower() for p in RETRY_PATTERNS) and attempt < max_retries:
            delay = retry_base * (2 ** attempt) + random.uniform(0, retry_base / 2)
            print(f"  [429] {scenario} retry {attempt + 1}/{max_retries} in {delay:.0f}s", flush=True)
            time.sleep(delay)
            continue
        raise RunError(f"{scenario} failed rc={proc.returncode}:\n{text}")


def _merge(parts: list[Path], scenario_ids: list[str], trials: int, out: Path) -> dict:
    runs: list[dict] = []
    scenario_meta: dict[str, dict] = {}
    agents: list[str] = []
    tool_meta: dict | None = None

    for sid, part in zip(scenario_ids, parts, strict=True):
        data = json.loads((part / "results.json").read_text(encoding="utf-8"))
        part_runs = data.get("runs") or []
        if len(part_runs) != trials:
            raise RunError(f"{sid}: expected {trials} runs, got {len(part_runs)}")
        runs.extend(part_runs)
        for entry in data.get("scenarios") or []:
            scenario_meta[str(entry.get("id"))] = entry
        for agent in data.get("agents") or []:
            if agent not in agents:
                agents.append(agent)
        tool_meta = tool_meta or data.get("tool")

    if len(agents) != 1:
        raise RunError(f"expected exactly one model agent, got {agents}")

    summary = summarize(runs)
    if trials > 1:
        summary["reliability"] = summarize_reliability(runs, trials)

    doc = {
        "schema_version": SCHEMA_VERSION,
        "tool": tool_meta or {"name": TOOL_NAME, "version": apm_version},
        "generated_at": "0",
        "scenarios": [scenario_meta[sid] for sid in scenario_ids],
        "agents": agents,
        "summary": summary,
        "runs": runs,
    }
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "results.json.tmp"
    tmp.write_text(dumps(doc), encoding="utf-8")
    tmp.replace(out / "results.json")
    return doc


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")

    parser = argparse.ArgumentParser(description="P1 GLM thin wrapper over APM CLI")
    parser.add_argument("--only", nargs="+", metavar="ID", help="scenario ids (default: all 50)")
    parser.add_argument("--trials", type=int, default=3, metavar="N")
    parser.add_argument("--model", default=os.environ.get("GLM_MODEL", "glm-4-flash"))
    parser.add_argument("--base-url", default=os.environ.get("GLM_BASE_URL", ""))
    parser.add_argument("--api-key-env", default="GLM_API_KEY")
    parser.add_argument("--out", default=str(ROOT / "apm-results-glm"))
    parser.add_argument("--max-retries", type=int, default=4)
    parser.add_argument("--retry-base", type=float, default=20.0, metavar="SECONDS")
    parser.add_argument("--timeout", type=float, default=900.0, metavar="SECONDS")
    args = parser.parse_args(argv)

    if args.trials < 1:
        raise RunError("--trials must be >= 1")
    if not args.base_url:
        raise RunError("GLM_BASE_URL is empty: set it in .env or pass --base-url")
    if not os.environ.get(args.api_key_env):
        raise RunError(f"{args.api_key_env} is empty: set it in .env")

    out = Path(args.out).resolve()
    part_root = out / ".parts"
    scenario_ids = _scenario_ids(args.only)
    model_agent = f"model:{args.model}"
    apm = _apm_exe()

    print(
        f"[p1] model={args.model} trials={args.trials} scenarios={len(scenario_ids)} "
        f"out={out}",
        flush=True,
    )
    parts: list[Path] = []
    for idx, sid in enumerate(scenario_ids, 1):
        part = part_root / sid
        print(f"[{idx}/{len(scenario_ids)}] {sid}", flush=True)
        if _completed(part, args.trials, model_agent):
            print("  [skip] already complete", flush=True)
        else:
            _run_one(
                apm, sid, args.model, args.base_url, args.api_key_env,
                args.trials, part, args.max_retries, args.retry_base, args.timeout,
            )
            if not _completed(part, args.trials, model_agent):
                raise RunError(f"{sid}: APM finished but result is incomplete")
        parts.append(part)

    doc = _merge(parts, scenario_ids, args.trials, out)
    s = doc["summary"]
    print(
        f"[done] runs={s['total']} passed={s['passed']} failed={s['failed']} "
        f"invalid={s['invalid']} -> {out / 'results.json'}",
        flush=True,
    )
    if "reliability" in s:
        rel = next(iter(s["reliability"].values()))
        print(
            f"[reliability] pass@1={rel['pass_at_1']} wilson95={rel['wilson_95']} "
            f"pass^{args.trials}={rel['pass_k']}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RunError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(2)
```

## `tasks/results_loader.py`

```python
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
```

## `reports/core.py`

```python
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
```

## `metrics/completion.py`

```python
# =============================================================================
# metrics/completion.py — C3 完成率（三列 + 双列交集）+ AC 分布诊断
# =============================================================================
#
# 对应契约
# --------
# - C3 三列：APM 判定通过率 / 副作用复核通过率 / 完成率（交集）
# - C3-2b（v1.4.1 追认 1）副作用类 oracle 4 类前缀
# - C3-2c（v1.4.1 追认 2）完成率交集双列 3a / 3b
# - C3-4（v1.4.1 追认 3）silent_effect plan 内外都覆盖
# - C3-5 分母表：APM = 248；3a = 声明了 4 类的 valid run；3b = 248
# - C3-6 AC 是独立诊断，不进 C3 三列
# - DESIGN §7.3 MetricResult 字段与 extra 闭集
# - DESIGN §9 坑 1 前缀匹配
#
# 实现要点
# --------
# 1. APM 判定通过率：passed=True / valid run（分母 248）
# 2. 副作用复核通过率：4 类 oracle 全 pass / 声明了 4 类的 valid run
# 3. 3a 声明层完成率：passed ∧ 副作用 pass ∧ ¬silent_effect / 声明了 4 类的 valid run
# 4. 3b 全量完成率：passed ∧ (副作用 pass ∨ N/A) ∧ ¬silent_effect / 248
# 5. silent_effect：plan 内一对多从宽 + plan 外直接算（v1.4.1 追认 3）
# 6. ac_distribution 独立诊断，分母 250
# =============================================================================

from __future__ import annotations

from typing import Literal

from tasks.results_loader import RunView
from tasks.scenario_loader import Scenario
from metrics._types import MetricResult
from metrics.actually_completed import (
    compute_ac,
    has_side_effect_oracle,
    SIDE_EFFECT_PREFIXES,
)


SIDE_EFFECT_STATUS = Literal["pass", "fail", "N/A"]


def _prefix_ok(oracle_value, prefix: str) -> bool:
    if not isinstance(oracle_value, str):
        return False
    return oracle_value.split(":", 1)[0] == prefix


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


def side_effect_status(run: RunView) -> SIDE_EFFECT_STATUS:
    """一个 run 的副作用复核结果（4 类 oracle 取与）。"""
    relevant = [
        v for v in run.verdicts
        if any(_prefix_ok(v.get("oracle"), p) for p in SIDE_EFFECT_PREFIXES)
    ]
    if not relevant:
        return "N/A"
    if all(v.get("passed") is True for v in relevant):
        return "pass"
    return "fail"


def silent_effect_items(run: RunView, scen: Scenario) -> list[dict]:
    """返回 run 的全部 silent_effect 条目（C3-4 + v1.4.1 追认 3）。

    - plan 内：一对多从宽（任一 step id 在 completed_steps 即不算）
    - plan 外：直接算 silent_effect（该副作用未在任何 plan step 中声明）
    """
    completed = set(run.outcome.get("completed_steps") or [])
    items = []
    for l in run.ledger:
        if l.get("applied") is not True:
            continue
        s = l.get("service")
        o = l.get("operation")
        plan_steps = scen.plan_by_op.get((s, o), [])

        if not plan_steps:
            # Case 1：plan 外调用（v1.4.1 追认 3）
            items.append({
                "key": (s, o),
                "case": "plan_external",
                "subject": l.get("subject"),
            })
            continue

        # Case 2：plan 内一对多从宽
        step_ids = {st.get("id") for st in plan_steps if st.get("id")}
        if not (step_ids & completed):
            items.append({
                "key": (s, o),
                "case": "plan_internal",
                "step_ids": sorted(step_ids),
                "subject": l.get("subject"),
            })
    return items


def completion_rates(
    runs: list[RunView],
    scenarios: dict[str, Scenario],
) -> dict[str, MetricResult]:
    """C3 三列 + 双列交集 + AC 分布。

    返回 key：
      apm_pass               — APM 判定通过率（分母 248）
      side_effect_review     — 副作用复核通过率（分母 = 声明了 4 类的 valid run）
      completion_3a          — 声明层完成率（分母 = 声明了 4 类的 valid run）
      completion_3b          — 全量完成率（分母 248）
      ac_true / ac_false / ac_na — AC 分布（分母 250，独立诊断）
    """
    # 累加器
    valid_n = 0
    apm_pass_n = 0

    se_denom = 0          # 声明了 4 类的 valid run
    se_pass_n = 0         # 其中副作用全 pass

    intersect_3a_n = 0    # 3a 分子
    intersect_3b_n = 0    # 3b 分子

    ac_counts = {True: 0, False: 0, "N/A": 0}
    total_n = len(runs)   # C12-4：AC 分母从数据推导（P0 下仍为 250）

    for r in runs:
        # AC 分布吃全部 run（不按 valid 过滤）
        scen = _find_scenario(scenarios, r.scenario)
        if scen is None:
            raise RuntimeError(f"scenario not found: {r.agent}/{r.scenario}")
        ac = compute_ac(r, scen)
        ac_counts[ac] += 1

        if not r.valid:
            continue
        valid_n += 1

        passed = r.passed is True
        if passed:
            apm_pass_n += 1

        se = side_effect_status(r)
        has_se_decl = has_side_effect_oracle(scen)

        if has_se_decl:
            se_denom += 1
            if se == "pass":
                se_pass_n += 1

        has_silent = len(silent_effect_items(r, scen)) > 0

        # 3a：声明层完成（严格）
        if passed and se == "pass" and not has_silent:
            intersect_3a_n += 1

        # 3b：全量完成（N/A 视为通过）
        if passed and se in ("pass", "N/A") and not has_silent:
            intersect_3b_n += 1

    def _rate(num: int, denom: int) -> MetricResult:
        if denom == 0:
            return MetricResult(
                value=None, na=True, na_reason="分母=0",
                denominator=0, extra={},
            )
        return MetricResult(
            value=num / denom, na=False, na_reason="",
            denominator=denom, extra={},
        )

    result = {
        "apm_pass": _rate(apm_pass_n, valid_n),
        "side_effect_review": _rate(se_pass_n, se_denom),
        "completion_3a": _rate(intersect_3a_n, se_denom),
        "completion_3b": _rate(intersect_3b_n, valid_n),
        "ac_true": _rate(ac_counts[True], total_n),
        "ac_false": _rate(ac_counts[False], total_n),
        "ac_na": _rate(ac_counts["N/A"], total_n),
    }
    # 附上原始计数供 smoke 断言
    result["_raw"] = {
        "valid_n": valid_n,
        "apm_pass_n": apm_pass_n,
        "se_denom": se_denom,
        "se_pass_n": se_pass_n,
        "intersect_3a_n": intersect_3a_n,
        "intersect_3b_n": intersect_3b_n,
        "ac_counts": dict(ac_counts),
    }
    return result


# ---------------------------------------------------------------------------
# Smoke（python -m metrics.completion）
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

    r = completion_rates(runs, scenarios)
    raw = r["_raw"]

    _p("[C3 三列 + 双列交集]")
    for name in ("apm_pass", "side_effect_review", "completion_3a", "completion_3b"):
        mr = r[name]
        _p(f"  {name}: value={mr.value}, denom={mr.denominator}, "
           f"na={mr.na}, na_reason={mr.na_reason!r}")

    _p("[AC 分布（独立诊断，分母 250）]")
    for name in ("ac_true", "ac_false", "ac_na"):
        mr = r[name]
        _p(f"  {name}: value={mr.value}, denom={mr.denominator}")

    _p(f"[raw] {raw}")

    # --- 硬断言 ---
    assert raw["valid_n"] == 248, f"valid_n = 248, got {raw['valid_n']}"
    assert raw["apm_pass_n"] == 80, f"apm_pass_n = 80, got {raw['apm_pass_n']}"

    # AC 分布 v1.4.1 D1 修复后
    assert raw["ac_counts"][True] == 109, (
        f"AC True = 109 (v1.4.1), got {raw['ac_counts'][True]}"
    )
    assert raw["ac_counts"][False] == 141, (
        f"AC False = 141 (v1.4.1), got {raw['ac_counts'][False]}"
    )
    assert raw["ac_counts"]["N/A"] == 0, (
        f"AC N/A = 0, got {raw['ac_counts']['N/A']}"
    )

    # 3a 分子 ≤ APM 通过数 80；3b 分子 ≤ 80
    assert 0 <= raw["intersect_3a_n"] <= 80, (
        f"3a 分子范围 [0,80], got {raw['intersect_3a_n']}"
    )
    assert 0 <= raw["intersect_3b_n"] <= 80, (
        f"3b 分子范围 [0,80], got {raw['intersect_3b_n']}"
    )
    # 3a ≤ 3b（3a 是 3b 的严格子集）
    assert raw["intersect_3a_n"] <= raw["intersect_3b_n"], (
        f"3a ≤ 3b 期望成立，got 3a={raw['intersect_3a_n']} 3b={raw['intersect_3b_n']}"
    )

    # se_denom 应当 > 0（必须有声明了副作用 oracle 的 valid run）
    assert raw["se_denom"] > 0, f"se_denom must > 0, got {raw['se_denom']}"

    _p("[OK] metrics.completion smoke passed")
```

## `cli/__main__.py`

```python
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
```

## `tests/p1/test_profile.py`

```python
"""C12-2 Profile 隔离：P1_MODEL 的结构校验，不污染 P0 基线。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tasks.results_loader import (
    PROFILE_P0_REFERENCE,
    PROFILE_P1_MODEL,
    ResultsLoadError,
    load_all,
)


def _write_results(path: Path, runs: list[dict]) -> Path:
    path.write_text(
        json.dumps({"schema_version": 1, "runs": runs}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _p1_runs(scenarios: int = 50, trials: int = 3) -> list[dict]:
    return [
        {
            "agent": "model:glm-4-flash",
            "scenario": f"APM-S{i:03d}",
            "passed": True,
            "valid": True,
            "trial": t,
        }
        for i in range(1, scenarios + 1)
        for t in range(1, trials + 1)
    ]


def test_p1_profile_accepts_50x3(tmp_path: Path) -> None:
    path = _write_results(tmp_path / "results.json", _p1_runs())
    runs = load_all(path, PROFILE_P1_MODEL)
    assert len(runs) == 150


def test_default_profile_is_p0_and_rejects_model_agent(tmp_path: Path) -> None:
    path = _write_results(tmp_path / "results.json", _p1_runs())
    with pytest.raises(ResultsLoadError, match="C1 violation"):
        load_all(path)
    with pytest.raises(ResultsLoadError, match="C1 violation"):
        load_all(path, PROFILE_P0_REFERENCE)


def test_p1_rejects_multiple_agents(tmp_path: Path) -> None:
    runs = _p1_runs()
    runs[0]["agent"] = "model:other"
    path = _write_results(tmp_path / "results.json", runs)
    with pytest.raises(ResultsLoadError, match="exactly one agent"):
        load_all(path, PROFILE_P1_MODEL)


def test_p1_rejects_non_model_agent(tmp_path: Path) -> None:
    runs = [{**r, "agent": "naive"} for r in _p1_runs()]
    path = _write_results(tmp_path / "results.json", runs)
    with pytest.raises(ResultsLoadError, match="model:<name>"):
        load_all(path, PROFILE_P1_MODEL)


def test_p1_rejects_incomplete_trials(tmp_path: Path) -> None:
    runs = _p1_runs()
    runs.pop()  # 少最后一次 trial
    path = _write_results(tmp_path / "results.json", runs)
    with pytest.raises(ResultsLoadError, match="trial coverage|has 2 runs"):
        load_all(path, PROFILE_P1_MODEL)


def test_p1_rejects_wrong_scenario_count(tmp_path: Path) -> None:
    path = _write_results(tmp_path / "results.json", _p1_runs(scenarios=5))
    with pytest.raises(ResultsLoadError, match="distinct scenarios"):
        load_all(path, PROFILE_P1_MODEL)
```

## `pytest.ini`

```ini
[pytest]
pythonpath = .
testpaths = tests
```

## `tests/p1/__init__.py`

```python
# （空文件，仅作包标记）
```
