"""RUN-020 WP1-T1/T2：三态 Provider 契约与隔离。"""

from __future__ import annotations

import pytest
from traceguard_agents.ai.provenance import Provenance, normalize_provenance
from traceguard_agents.ai.providers import (
    CallContext,
    DeepSeekAdapter,
    FakeProviderAdapter,
    ProviderRegistry,
    RuleProviderAdapter,
    build_provider,
)
from traceguard_agents.gateway.llm_gateway import LLMError


class _Settings:
    def __init__(self, **kw: object) -> None:
        self.llm_provider = ""
        self.deepseek_api_key = ""
        self.llm_base_url = "https://api.deepseek.com"
        self.llm_timeout_s = 5.0
        self.llm_max_retries = 2
        self.llm_daily_budget_usd = 1.0
        self.__dict__.update(kw)


def test_three_provenance_values_are_exclusive() -> None:
    assert Provenance.RULE.value == "RULE_PROVIDER"
    assert Provenance.FAKE.value == "FAKE_PROVIDER"
    assert Provenance.REAL.value == "REAL_PROVIDER"
    assert Provenance.RULE.release_eligible is False
    assert Provenance.FAKE.release_eligible is False
    assert Provenance.REAL.release_eligible is True
    assert Provenance.FAKE.is_ai is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("rule", Provenance.RULE),
        ("llm", Provenance.REAL),
        ("deepseek", Provenance.REAL),
        ("REAL_PROVIDER", Provenance.REAL),
        ("", Provenance.RULE),
        ("garbage", Provenance.RULE),
    ],
)
def test_normalize_provenance(raw: str, expected: Provenance) -> None:
    assert normalize_provenance(raw) is expected


def test_fake_provider_requires_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TG_LLM_FAKE", raising=False)
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    with pytest.raises(LLMError) as exc:
        FakeProviderAdapter({})
    assert exc.value.kind == "rejected"


def test_fake_provider_forbidden_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "production")
    with pytest.raises(LLMError) as exc:
        FakeProviderAdapter({})
    assert "FORBIDDEN_IN_ENVIRONMENT" in str(exc.value)


def test_fake_provider_is_deterministic_and_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    adapter = FakeProviderAdapter({"compile_advice": {"steps": [], "assertions": []}})
    ctx = CallContext(task_kind="compile_advice", agent="compiler")
    first = adapter.chat([{"role": "user", "content": "x"}], model="m", ctx=ctx)
    second = adapter.chat([{"role": "user", "content": "x"}], model="m", ctx=ctx)
    assert first.content == second.content
    assert first.provenance is Provenance.FAKE
    assert adapter.capabilities()["release_eligible"] is False


def test_rule_provider_without_handler_fails_explicitly() -> None:
    adapter = RuleProviderAdapter()
    with pytest.raises(LLMError) as exc:
        adapter.chat([{"role": "user", "content": "x"}], model="rule", ctx=CallContext("compile"))
    assert exc.value.kind == "not_available"


def test_rule_provider_with_handler_is_rule_provenance() -> None:
    adapter = RuleProviderAdapter({"compile_advice": lambda messages, ctx: {"steps": []}})
    res = adapter.chat(
        [{"role": "user", "content": "x"}],
        model="rule",
        ctx=CallContext(task_kind="compile_advice"),
    )
    assert res.provenance is Provenance.RULE
    assert "steps" in res.content


def test_build_provider_returns_none_when_unconfigured() -> None:
    assert build_provider(_Settings(llm_provider="")) is None
    assert build_provider(_Settings(llm_provider="deepseek", deepseek_api_key="")) is None


def test_build_provider_deepseek_without_key_never_instantiates() -> None:
    with pytest.raises(LLMError) as exc:
        DeepSeekAdapter("")
    assert exc.value.kind == "not_configured"


def test_registry_health_reports_unregistered() -> None:
    registry = ProviderRegistry()
    assert registry.has("deepseek") is False
    health = registry.health("deepseek")
    assert health["ok"] is False
    assert health["error_kind"] == "not_configured"
