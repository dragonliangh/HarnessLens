# metrics/_types.py
"""MetricResult 定义（DESIGN §7.3）。"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MetricResult:
    """单指标结果容器（DESIGN §7.3）。

    字段严格按契约；extra 是闭集，报告层不得新增 key。
    """
    value: float | int | None
    na: bool = False
    na_reason: str = ""
    denominator: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def applicable(self) -> bool:
        return not self.na and self.value is not None