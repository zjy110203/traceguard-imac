"""预算账本（WP1-T3/T5）：单次、单 Run、当日三层约束，超限显式失败。

原则：
- 预算是**准入**，不是事后记账：先检查再调用，避免"先烧钱后报错"；
- 超限抛 ``LLMError("budget_exhausted")``，调用方必须回落规则并标记 provenance；
- 账本只记数字，不记 Prompt / 页面内容；
- 日成本来自 ``TokenUsageTracker`` 的聚合（应用侧估算，非平台账单）。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from traceguard_agents.gateway.llm_gateway import LLMError


@dataclass(frozen=True)
class BudgetPolicy:
    per_call_max_tokens: int = 4000
    run_max_tokens: int = 60_000
    run_max_calls: int = 24
    daily_cost_usd: float = 1.0
    max_concurrent_calls: int = 2

    def to_dict(self) -> dict[str, Any]:
        return {
            "per_call_max_tokens": self.per_call_max_tokens,
            "run_max_tokens": self.run_max_tokens,
            "run_max_calls": self.run_max_calls,
            "daily_cost_usd": self.daily_cost_usd,
            "max_concurrent_calls": self.max_concurrent_calls,
        }


@dataclass
class _RunUsage:
    calls: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    denials: int = 0


@dataclass
class BudgetLedger:
    policy: BudgetPolicy = field(default_factory=BudgetPolicy)
    daily_cost_fn: Callable[[], float | None] | None = None

    def __post_init__(self) -> None:
        self._lock = threading.RLock()
        self._runs: dict[str, _RunUsage] = {}

    # ------------------------------------------------------------------ checks
    def check(self, run_id: str, *, requested_tokens: int) -> dict[str, Any]:
        """准入检查；失败抛 ``LLMError("budget_exhausted")`` 并计数。"""
        requested = max(0, int(requested_tokens))
        with self._lock:
            usage = self._runs.setdefault(run_id or "__global__", _RunUsage())
            reasons: list[str] = []
            if requested > self.policy.per_call_max_tokens:
                reasons.append(f"PER_CALL_TOKENS: {requested} > {self.policy.per_call_max_tokens}")
            if usage.calls >= self.policy.run_max_calls:
                reasons.append(f"RUN_CALLS: {usage.calls} >= {self.policy.run_max_calls}")
            if usage.tokens + requested > self.policy.run_max_tokens:
                reasons.append(
                    f"RUN_TOKENS: {usage.tokens}+{requested} > {self.policy.run_max_tokens}"
                )
            if reasons:
                usage.denials += 1
                raise LLMError("budget_exhausted", "; ".join(reasons))
            daily = self.daily_cost_fn() if self.daily_cost_fn else None
            if daily is not None and daily >= self.policy.daily_cost_usd:
                usage.denials += 1
                raise LLMError(
                    "budget_exhausted",
                    f"DAILY_COST: {daily:.6f} >= {self.policy.daily_cost_usd}",
                )
            return {
                "run_calls_used": usage.calls,
                "run_calls_limit": self.policy.run_max_calls,
                "run_tokens_used": usage.tokens,
                "run_tokens_limit": self.policy.run_max_tokens,
                "daily_cost_usd": daily,
                "daily_cost_limit_usd": self.policy.daily_cost_usd,
            }

    def commit(
        self,
        run_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float | None,
    ) -> None:
        with self._lock:
            usage = self._runs.setdefault(run_id or "__global__", _RunUsage())
            usage.calls += 1
            usage.tokens += max(0, int(input_tokens)) + max(0, int(output_tokens))
            if cost_usd:
                usage.cost_usd += float(cost_usd)

    def snapshot(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            usage = self._runs.get(run_id or "__global__", _RunUsage())
            return {
                "run_id": run_id,
                "calls": usage.calls,
                "tokens": usage.tokens,
                "estimated_cost_usd": round(usage.cost_usd, 6),
                "denials": usage.denials,
            }

    def reset_run(self, run_id: str) -> None:
        with self._lock:
            self._runs.pop(run_id or "__global__", None)
