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
