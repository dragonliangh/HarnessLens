# =============================================================================
# tests/test_c11_hash.py — C11-5 哈希一致性验证
# =============================================================================
#
# C11-5 原文：
#   哈希一致性：`--generated-at 0` 跑两遍，calls/ledger/verdicts 语义哈希一致
#   （排除 generated_at 及顶层时间戳；tick 纳入）。
#   - 最小字段集：calls[].{seq,step,service,operation,attempt,result,tick}；
#     ledger[].{seq,service,operation,subject,payload,idempotency_key,applied,tick}；
#     verdicts[].{oracle,passed,message,evidence}
#   - 规范化四步：
#     ①dict 按 sort_keys
#     ②calls/ledger 按 seq 升序、verdicts 按原序（不稳定则 (oracle,message) 升序）
#     ③浮点定点化（Decimal(str(x))→normalize()→-0归零→format(d,'f')）
#     ④json.dumps(sort_keys=True, separators=(',',':'))
#   - seq 缺失：该 run 记 valid=false，不进哈希对比
#
# 前置条件：
#   - apm CLI 可用（shutil.which("apm") 非 None）
#   - 约 1-3 分钟（跑两遍 apm run --scenario all --agent all）
#
# 跳过策略：
#   - apm 不可用 → module 级 skip
#   - 用户可 `pytest -m "not slow"` 跳过本文件
#
# 设计要点（对应 DESIGN 「每个选择说明原因」）：
# - 只哈希 calls/ledger/verdicts 三个数组，不含 agent/scenario/passed/valid
#   外层字段——严格按 C11-5 最小字段集；外层字段通过 (agent, scenario) key
#   保证身份，不污染哈希输入
# - seq 缺失的 run 主动跳过，符合契约「不进哈希对比」
# - 先按原序比，不一致再按 (oracle, message) 升序兜底，与契约逐字对齐
# - 不擅自加第三层排序 key（如 evidence）——若兜底后仍不一致，明确 fail 让
#   用户决定是否开 v1.5.0 追认，不静默糊过去
# =============================================================================

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest


# ----- apm 可用性检查（module 级） -----
APM = shutil.which("apm")
if APM is None:
    pytest.skip(
        "apm CLI 不可用（PATH 中找不到 apm），跳过 C11-5 哈希验证",
        allow_module_level=True,
    )


pytestmark = pytest.mark.slow


# C11-5 最小字段集
CALL_FIELDS = ("seq", "step", "service", "operation", "attempt", "result", "tick")
LEDGER_FIELDS = (
    "seq", "service", "operation", "subject",
    "payload", "idempotency_key", "applied", "tick",
)
VERDICT_FIELDS = ("oracle", "passed", "message", "evidence")


# ---------------------------------------------------------------------------
# 浮点定点化 + 深归一（C11-5 ③）
# ---------------------------------------------------------------------------

def _normalize_float(x: float) -> str:
    """Decimal(str(x)) → normalize() → -0 归零 → format(d, 'f')。"""
    d = Decimal(str(x)).normalize()
    if d == 0:
        d = Decimal("0")  # -0 归零
    return format(d, "f")


def _deep_normalize(obj):
    """递归归一：float 定点化，dict/list 递归。

    注意：bool 是 int 子类但 isinstance(True, float) 是 False，
    不会进入 float 分支，无类型混淆。
    """
    if isinstance(obj, dict):
        return {k: _deep_normalize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deep_normalize(v) for v in obj]
    if isinstance(obj, float):
        return _normalize_float(obj)
    return obj


# ---------------------------------------------------------------------------
# 单 run 规范化哈希
# ---------------------------------------------------------------------------

def _project_min_fields(items: list, fields: tuple) -> list[dict]:
    """只保留最小字段集（C11-5）。"""
    return [{k: item.get(k) for k in fields if k in item} for item in items]


def _has_seq_missing(run: dict) -> bool:
    """C11-5：calls[].seq 缺失 → 该 run 不进哈希对比。"""
    calls = run.get("calls") or []
    return any("seq" not in c or c.get("seq") is None for c in calls)


def _sort_by_seq(items: list[dict]) -> list[dict]:
    """C11-5 ②：calls/ledger 按 seq 升序。"""
    return sorted(items, key=lambda x: x.get("seq") or 0)


def _verdicts_original(verdicts: list[dict]) -> list[dict]:
    """原序，不排序。"""
    return list(verdicts)


def _verdicts_sorted_fallback(verdicts: list[dict]) -> list[dict]:
    """C11-5 ②：verdicts 不稳定时按 (oracle, message) 升序。"""
    return sorted(
        verdicts,
        key=lambda v: (v.get("oracle") or "", v.get("message") or ""),
    )


def _canonical_run(run: dict, verdicts_ordering: str) -> str:
    """返回该 run 的规范化 JSON 字符串。

    verdicts_ordering: "original" | "sorted"
    只包含 calls/ledger/verdicts 三个数组（严格按 C11-5 最小字段集）。
    """
    calls = _sort_by_seq(_project_min_fields(run.get("calls") or [], CALL_FIELDS))
    ledger = _sort_by_seq(_project_min_fields(run.get("ledger") or [], LEDGER_FIELDS))
    raw_verdicts = _project_min_fields(run.get("verdicts") or [], VERDICT_FIELDS)
    if verdicts_ordering == "original":
        verdicts = _verdicts_original(raw_verdicts)
    else:
        verdicts = _verdicts_sorted_fallback(raw_verdicts)

    canonical = {"calls": calls, "ledger": ledger, "verdicts": verdicts}
    canonical = _deep_normalize(canonical)
    return json.dumps(
        canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _hash_all_runs(
    results: dict, verdicts_ordering: str
) -> dict[tuple[str, str], str]:
    """返回 {(agent, scenario): sha256}。seq 缺失的 run 跳过。"""
    out: dict[tuple[str, str], str] = {}
    for run in results.get("runs") or []:
        if _has_seq_missing(run):
            continue
        key = (run.get("agent"), run.get("scenario"))
        out[key] = _sha256(_canonical_run(run, verdicts_ordering))
    return out


# ---------------------------------------------------------------------------
# Session fixture：跑两遍 apm run
# ---------------------------------------------------------------------------

def _run_apm(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        APM, "run",
        "--scenario", "all",
        "--agent", "all",
        "--json",
        "--out", str(out_dir),
        "--generated-at", "0",
    ]
    print(f"\n[apm] $ {' '.join(cmd)}", flush=True)
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=600,  # 10 分钟保险
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"apm run 失败，退出码 {result.returncode}\n"
            f"stdout 尾部: {result.stdout[-2000:]}\n"
            f"stderr 尾部: {result.stderr[-2000:]}"
        )
    if not (out_dir / "results.json").is_file():
        raise RuntimeError(f"apm run 完成但 {out_dir}/results.json 不存在")


@pytest.fixture(scope="session")
def two_runs(tmp_path_factory):
    """跑两遍 apm run，返回 (run1_results, run2_results)。

    使用 pytest 的 session 级临时目录（pytest 保留最近几次，用户可手动清）。
    """
    base = tmp_path_factory.mktemp("c11_hash")
    run1_dir = base / "run1"
    run2_dir = base / "run2"
    _run_apm(run1_dir)
    _run_apm(run2_dir)

    r1 = json.loads((run1_dir / "results.json").read_text(encoding="utf-8"))
    r2 = json.loads((run2_dir / "results.json").read_text(encoding="utf-8"))
    return r1, r2


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

def test_c11_5_runs_count_stable(two_runs):
    """两遍结果的 runs 总数一致（250）。"""
    r1, r2 = two_runs
    n1 = len(r1.get("runs") or [])
    n2 = len(r2.get("runs") or [])
    assert n1 == n2 == 250, f"两遍 runs 数不同：{n1} vs {n2}"


def test_c11_5_per_run_hash_original_order(two_runs):
    """C11-5 主路径：verdicts 按原序，逐 run 语义哈希一致。"""
    r1, r2 = two_runs
    h1 = _hash_all_runs(r1, "original")
    h2 = _hash_all_runs(r2, "original")

    assert set(h1.keys()) == set(h2.keys()), (
        f"两遍 run 集合不同："
        f"仅 run1: {set(h1) - set(h2)}；仅 run2: {set(h2) - set(h1)}"
    )

    mismatched = sorted(k for k in h1 if h1[k] != h2[k])
    if mismatched:
        sample = mismatched[:5]
        raise AssertionError(
            f"原序哈希不一致：{len(mismatched)} 个 run 不同。\n"
            f"样本：{sample}\n"
            f"（若 verdicts 顺序不稳定，由下一测试的 fallback 路径验证）"
        )


def test_c11_5_fallback_sorted_verdicts(two_runs):
    """C11-5 兜底：verdicts 按 (oracle, message) 升序后，逐 run 语义哈希一致。"""
    r1, r2 = two_runs
    h1 = _hash_all_runs(r1, "sorted")
    h2 = _hash_all_runs(r2, "sorted")

    assert set(h1.keys()) == set(h2.keys())

    mismatched = sorted(k for k in h1 if h1[k] != h2[k])
    assert not mismatched, (
        f"排序兜底后仍不一致：{len(mismatched)} 个 run。\n"
        f"样本：{mismatched[:5]}\n"
        f"→ (oracle, message) 排序 key 不够，需开 v1.5.0 追认排序口径"
    )


def test_c11_5_seq_missing_excluded(two_runs):
    """C11-5：calls[].seq 缺失的 run 不进哈希对比（当前数据 0 缺失，纯防御）。"""
    r1, _ = two_runs
    runs = r1.get("runs") or []
    n_missing = sum(1 for r in runs if _has_seq_missing(r))
    assert n_missing == 0, (
        f"当前数据应无 seq 缺失 run，got {n_missing}。"
        f"若出现，说明数据异常，需 C10 登记。"
    )

    # 若未来有缺失，验证这些 run 不出现在哈希 keys 中
    if n_missing > 0:
        h1 = _hash_all_runs(r1, "original")
        for r in runs:
            if _has_seq_missing(r):
                key = (r.get("agent"), r.get("scenario"))
                assert key not in h1