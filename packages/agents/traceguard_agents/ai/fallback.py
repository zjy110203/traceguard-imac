"""统一降级策略（WP1-T7）：LLM 失败 → 规则兜底，且"兜底"在产物里可见。

约定：
- 降级结果 provenance 恒为 ``RULE_PROVIDER``，并写 ``fallback_reason``；
- 0 处"把 fallback 写成 LLM 成功"；
- 同一 Run 的降级次数由 ``CallAudit`` 计数，``/system/ai/summary`` 可核对。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .provenance import Provenance

#: 错误 → 可读的降级原因（固定文案，便于统计与告警）。
FALLBACK_REASONS: dict[str, str] = {
    "not_configured": "LLM_NOT_CONFIGURED",
    "budget_exhausted": "BUDGET_EXHAUSTED",
    "rate_limit": "LLM_RATE_LIMITED",
    "timeout": "LLM_TIMEOUT",
    "server": "LLM_SERVER_ERROR",
    "network": "LLM_NETWORK_ERROR",
    "rejected": "LLM_AUTH_REJECTED",
    "invalid_json": "LLM_INVALID_JSON",
    "invalid_structured_output": "LLM_STRUCTURED_OUTPUT_INVALID",
    "audit_failed": "AUDIT_WRITE_FAILED",
    "policy_denied": "AI_POLICY_DENIED",
    "not_available": "PROVIDER_NOT_AVAILABLE",
    "unknown": "LLM_UNKNOWN_ERROR",
}


@dataclass(frozen=True)
class FallbackDecision:
    use_rule: bool
    reason: str
    provenance: Provenance = Provenance.RULE

    def to_dict(self) -> dict[str, Any]:
        return {
            "use_rule": self.use_rule,
            "reason": self.reason,
            "provenance": self.provenance.value,
        }


class FallbackPolicy:
    """确定性降级判定：没有"有时降级有时不降级"的隐藏分支。"""

    def __init__(self, *, allow_rule_fallback: bool = True) -> None:
        self.allow_rule_fallback = allow_rule_fallback

    def decide(self, error_kind: str) -> FallbackDecision:
        reason = FALLBACK_REASONS.get(error_kind or "unknown", FALLBACK_REASONS["unknown"])
        if not self.allow_rule_fallback:
            return FallbackDecision(False, f"{reason}:RULE_FALLBACK_DISABLED")
        return FallbackDecision(True, reason)

    def meta(self, error_kind: str, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        decision = self.decide(error_kind)
        out: dict[str, Any] = {
            "called": True,
            "fallback": decision.use_rule,
            "provenance": decision.provenance.value,
            "fallback_reason": decision.reason,
            "error_kind": error_kind or "",
        }
        if extra:
            out.update(extra)
        return out
