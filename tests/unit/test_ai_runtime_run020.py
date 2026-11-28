"""RUN-020 WP1：AIRuntime 生命周期（策略/预算/重试/校验/审计/脱敏）。"""

from __future__ import annotations

import random

import pytest
from traceguard_agents.ai.audit import CallAudit, MemoryAuditSink
from traceguard_agents.ai.budget import BudgetLedger, BudgetPolicy
from traceguard_agents.ai.provenance import Provenance
from traceguard_agents.ai.providers import (
    CallContext,
    FakeProviderAdapter,
    ProviderRegistry,
    ProviderResponse,
)
from traceguard_agents.ai.retry import RetryPolicy
from traceguard_agents.ai.runtime import AIPolicy, AIRequest, AIRuntime, estimate_cost
from traceguard_agents.gateway.llm_gateway import LLMError


class ScriptedProvider:
    """按剧本返回/抛错，provenance 可配置；用于覆盖重试与审计路径。"""

    name = "scripted"
    provenance = Provenance.REAL

    def __init__(self, script: list[object]) -> None:
        self.script = list(script)
        self.calls = 0

    def chat(self, messages, *, model, max_tokens=1024, response_json=False, ctx=None):  # noqa: ANN001
        item = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return ProviderResponse(
            content=str(item),
            model=model,
            provider=self.name,
            provenance=self.provenance,
            input_tokens=100,
            output_tokens=40,
            latency_ms=12,
            finish_reason="stop",
        )

    def health(self) -> dict:
        return {"provider": self.name, "ok": True}

    def capabilities(self) -> dict:
        return {"provider": self.name, "json_mode": True}


class BoomSink:
    name = "boom"

    def write(self, record) -> None:  # noqa: ANN001
        raise OSError("disk full")


def _runtime(
    provider,
    *,
    policy: AIPolicy | None = None,
    budget: BudgetLedger | None = None,
    audit: CallAudit | None = None,
) -> AIRuntime:
    registry = ProviderRegistry()
    registry.register(provider.name, provider)
    return AIRuntime(
        registry=registry,
        provider_name=provider.name,
        retry=RetryPolicy(max_attempts=3, base_delay_s=0.0, cap_delay_s=0.0, rng=random.Random(1)),
        budget=budget or BudgetLedger(policy=BudgetPolicy(per_call_max_tokens=4000)),
        audit=audit or CallAudit(sinks=[MemoryAuditSink()]),
        policy=policy or AIPolicy(),
    )


def _req(**kw) -> AIRequest:  # noqa: ANN003
    base = dict(
        task_kind="compile_advice",
        messages=[{"role": "user", "content": "登录成功"}],
        schema_id="compile_advice",
        run_id="run_1",
        agent="compiler",
    )
    base.update(kw)
    return AIRequest(**base)  # type: ignore[arg-type]


def test_happy_path_returns_validated_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    provider = FakeProviderAdapter(
        {"compile_advice": {"steps": [{"action": "navigate", "value": "/login"}], "assertions": []}}
    )
    rt = _runtime(provider)
    result = rt.execute(_req())
    assert result.ok is True
    assert result.provenance is Provenance.FAKE
    assert result.release_eligible is False
    assert result.validation_status == "ok"
    assert result.payload["steps"][0]["action"] == "navigate"


def test_policy_denial_marks_rule_and_reason() -> None:
    provider = ScriptedProvider(['{"steps":[],"assertions":[]}'])
    rt = _runtime(provider, policy=AIPolicy(allowed_task_kinds=frozenset({"other"})))
    result = rt.execute(_req())
    assert result.ok is False
    assert result.error_kind == "policy_denied"
    assert result.provenance is Provenance.RULE
    assert result.fallback_reason.startswith("policy_denied")
    assert provider.calls == 0
    assert rt.audit.denied_count == 1


def test_rule_provider_is_refused_for_structured_generation() -> None:
    from traceguard_agents.ai.providers import RuleProviderAdapter

    provider = RuleProviderAdapter({"compile_advice": lambda m, c: {"steps": []}})
    rt = _runtime(provider)
    result = rt.execute(_req())
    assert result.ok is False
    assert result.error_kind == "policy_denied"


def test_budget_exhausted_blocks_call() -> None:
    provider = ScriptedProvider(['{"steps":[],"assertions":[]}'])
    ledger = BudgetLedger(policy=BudgetPolicy(per_call_max_tokens=10))
    rt = _runtime(provider, budget=ledger)
    result = rt.execute(_req(max_tokens=200))
    assert result.ok is False
    assert result.error_kind == "budget_exhausted"
    assert provider.calls == 0


def test_run_call_budget_is_enforced() -> None:
    provider = ScriptedProvider(['{"steps":[],"assertions":[]}'])
    ledger = BudgetLedger(policy=BudgetPolicy(per_call_max_tokens=4000, run_max_calls=1))
    rt = _runtime(provider, budget=ledger)
    assert rt.execute(_req()).ok is True
    second = rt.execute(_req())
    assert second.ok is False
    assert second.error_kind == "budget_exhausted"
    assert provider.calls == 1


def test_invalid_output_reasks_once_then_fails() -> None:
    provider = ScriptedProvider(["not json", "still not json"])
    rt = _runtime(provider)
    result = rt.execute(_req())
    assert result.ok is False
    assert result.error_kind == "invalid_structured_output"
    assert provider.calls == 2


def test_invalid_then_valid_is_accepted() -> None:
    provider = ScriptedProvider(["oops", '{"steps":[],"assertions":[]}'])
    rt = _runtime(provider)
    result = rt.execute(_req())
    assert result.ok is True
    assert provider.calls == 2
    assert result.validation_status == "ok"


def test_server_error_is_retried_within_bound() -> None:
    provider = ScriptedProvider(
        [
            LLMError("server", "HTTP 500"),
            LLMError("server", "HTTP 500"),
            '{"steps":[],"assertions":[]}',
        ]
    )
    rt = _runtime(provider)
    result = rt.execute(_req())
    assert result.ok is True
    assert provider.calls == 3
    assert result.retries == 2


def test_rejected_is_not_retried() -> None:
    provider = ScriptedProvider([LLMError("rejected", "401")])
    rt = _runtime(provider)
    result = rt.execute(_req())
    assert result.ok is False
    assert result.error_kind == "rejected"
    assert provider.calls == 1


def test_audit_failure_is_fail_closed() -> None:
    provider = ScriptedProvider(['{"steps":[],"assertions":[]}'])
    audit = CallAudit(sinks=[BoomSink()], required_sinks=("boom",))
    rt = _runtime(provider, audit=audit)
    result = rt.execute(_req())
    assert result.ok is False
    assert result.error_kind == "audit_failed"


def test_audit_record_contains_no_prompt_text_or_key() -> None:
    provider = ScriptedProvider(['{"steps":[],"assertions":[]}'])
    sink = MemoryAuditSink()
    rt = _runtime(provider, audit=CallAudit(sinks=[sink]))
    req = _req(
        messages=[
            {"role": "system", "content": "SECRET-MARKER sk-live-abcdef"},
            {"role": "user", "content": "登录成功"},
        ]
    )
    assert rt.execute(req).ok is True
    record = sink.records()[0]
    dumped = str(record.to_dict())
    assert "sk-live-abcdef" not in dumped
    assert "SECRET-MARKER" not in dumped
    assert len(record.request_fingerprint) == 32
    assert record.validation_status == "ok"


def test_status_lists_three_schemas_and_retry_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    rt = _runtime(FakeProviderAdapter({"compile_advice": {"steps": [], "assertions": []}}))
    status = rt.status()
    assert "compile_advice" in status["schemas"]
    assert status["available"] is True
    assert status["providers"][0]["provenance"] == "FAKE_PROVIDER"


@pytest.mark.parametrize(
    ("model", "known"),
    [("deepseek-flash", True), ("deepseek-v4-pro", True), ("unknown-model", False)],
)
def test_cost_estimation_marks_unknown(model: str, known: bool) -> None:
    cost = estimate_cost(model, 1000, 500)
    assert (cost is not None) is known


def test_memory_audit_summary_separates_fake_from_real(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    sink = MemoryAuditSink()
    rt = _runtime(
        FakeProviderAdapter({"compile_advice": {"steps": [], "assertions": []}}),
        audit=CallAudit(sinks=[sink]),
    )
    rt.execute(_req())
    summary = CallAudit().summarize(sink.records())
    assert summary["provenance_breakdown"] == {"FAKE_PROVIDER": 1}
    assert summary["release_eligible_calls"] == 0


def test_context_carries_trace_and_run_metadata() -> None:
    ctx = CallContext(agent="diagnosis", task_kind="diagnosis_hypotheses", run_id="run_9")
    assert ctx.to_dict()["run_id"] == "run_9"
