"""重试策略（WP1-T3）：错误分类可复现，重试不放大故障。

规则表（与 ``docs/RUN-020-DESIGN.md`` §5.2.2 对齐）：

| kind                        | 可重试 | 上限       | 退避            |
|-----------------------------|--------|------------|-----------------|
| rate_limit                  | 是     | max_attempts | Retry-After 优先 |
| server（5xx）                | 是     | max_attempts | 全抖动 2^n       |
| network                     | 是     | max_attempts | 全抖动 2^n       |
| timeout                     | 是     | 1 次        | 立即            |
| rejected（401/403）          | 否     | -           | -               |
| invalid_json / schema        | 否     | -           | -（回问由上层控制）|
| budget_exhausted/not_configured/audit_failed | 否 | - | - |

禁止无限重试：任何情况下 attempt 不超过 ``max_attempts``。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

RETRYABLE_KINDS = frozenset({"rate_limit", "server", "network"})
SINGLE_RETRY_KINDS = frozenset({"timeout"})
TERMINAL_KINDS = frozenset(
    {
        "rejected",
        "invalid_json",
        "invalid_structured_output",
        "budget_exhausted",
        "not_configured",
        "audit_failed",
        "not_available",
        "policy_denied",
    }
)

_HTTP_DATE_MAX_LEN = 80


def classify_error(error: Any) -> str:
    """从任意异常/字典提取稳定的 error kind（未知 → network 之外一律 unknown）。"""
    kind = getattr(error, "kind", "")
    if kind:
        return str(kind)
    if isinstance(error, dict):
        return str(error.get("kind") or "unknown")
    return "unknown"


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """解析 ``Retry-After``：支持秒数与 HTTP-date；非法值返回 None（不阻断主流程）。"""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        if len(raw) > _HTTP_DATE_MAX_LEN:
            return None
        if not re.match(r"^[A-Za-z]{3},", raw):
            return None
        try:
            target = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if target is None:
            return None
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        base = now or datetime.now(UTC)
        return max(0.0, (target - base).total_seconds())
    if seconds < 0:
        return None
    return min(seconds, 120.0)


@dataclass(frozen=True)
class RetryDecision:
    retry: bool
    delay_s: float
    reason: str
    attempt: int
    next_attempt: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "retry": self.retry,
            "delay_s": round(self.delay_s, 3),
            "reason": self.reason,
            "attempt": self.attempt,
            "next_attempt": self.next_attempt,
        }


class RetryPolicy:
    """有界重试。``rng`` 可注入以便测试得到确定性退避。"""

    def __init__(
        self,
        *,
        max_attempts: int = 3,
        base_delay_s: float = 0.5,
        cap_delay_s: float = 8.0,
        timeout_retries: int = 1,
        rng: random.Random | None = None,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.base_delay_s = max(0.0, float(base_delay_s))
        self.cap_delay_s = max(self.base_delay_s, float(cap_delay_s))
        self.timeout_retries = max(0, int(timeout_retries))
        self._rng = rng or random.Random()

    def decide(
        self,
        kind: str,
        *,
        attempt: int,
        retry_after: str | None = None,
    ) -> RetryDecision:
        """attempt 从 1 开始计数；返回是否继续以及等待时长。"""
        attempt = max(1, int(attempt))
        if kind in TERMINAL_KINDS:
            return RetryDecision(False, 0.0, f"terminal:{kind}", attempt, attempt)
        if kind in SINGLE_RETRY_KINDS:
            allowed = attempt <= self.timeout_retries
            return RetryDecision(
                allowed,
                0.0 if allowed else 0.0,
                f"timeout:{'retry' if allowed else 'exhausted'}",
                attempt,
                attempt + 1 if allowed else attempt,
            )
        if kind not in RETRYABLE_KINDS:
            return RetryDecision(False, 0.0, f"unknown_kind:{kind}", attempt, attempt)
        if attempt >= self.max_attempts:
            return RetryDecision(False, 0.0, f"exhausted:{kind}", attempt, attempt)
        hinted = parse_retry_after(retry_after)
        if hinted is not None:
            return RetryDecision(
                True, min(hinted, self.cap_delay_s), f"retry_after:{kind}", attempt, attempt + 1
            )
        # 全抖动（full jitter）：delay ∈ [0, min(cap, base * 2^(attempt-1))]，
        # 避免大量 Worker 在同一时刻齐步重试放大故障。
        ceiling = min(self.cap_delay_s, self.base_delay_s * (2 ** (attempt - 1)))
        return RetryDecision(
            True, self._rng.uniform(0.0, ceiling), f"jitter:{kind}", attempt, attempt + 1
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_attempts": self.max_attempts,
            "base_delay_s": self.base_delay_s,
            "cap_delay_s": self.cap_delay_s,
            "timeout_retries": self.timeout_retries,
            "retryable": sorted(RETRYABLE_KINDS),
            "single_retry": sorted(SINGLE_RETRY_KINDS),
            "terminal": sorted(TERMINAL_KINDS),
        }
