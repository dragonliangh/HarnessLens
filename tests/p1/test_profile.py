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
