"""RUN-021 WP2：Plan-then-Act 编译质量与生成安全边界。

核心不变量：
- 模型只输出语义规划标签（scenario/page/intent），不产出 locator / URL / expected；
- 规划出的标签经画像白名单校验后才生效，否则回落确定性规则并如实标记 provenance；
- needs_context / conflicts 时不得强行生成，必须显式标记不确定；
- 可执行步骤始终由确定性规则绑定真实页面对象（不会被 LLM 的 wait / 多余断言污染）。
"""

from __future__ import annotations

import pytest
from traceguard_agents.ai.audit import CallAudit, MemoryAuditSink
from traceguard_agents.ai.budget import BudgetLedger
from traceguard_agents.ai.provenance import Provenance
from traceguard_agents.ai.providers import FakeProviderAdapter, ProviderRegistry
from traceguard_agents.ai.retry import RetryPolicy
from traceguard_agents.ai.runtime import AIRuntime
from traceguard_agents.compiler.nl.pipeline import NLCompiler
from traceguard_agents.gateway.llm_gateway import LLMError


def _runtime(monkeypatch, *, payload=None, error=None):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    provider = (
        FakeProviderAdapter(error=error)
        if error is not None
        else FakeProviderAdapter({"compile_plan": payload})
    )
    registry = ProviderRegistry()
    registry.register(provider.name, provider)
    return AIRuntime(
        registry=registry,
        provider_name="fake",
        retry=RetryPolicy(max_attempts=1, base_delay_s=0.0, cap_delay_s=0.0),
        budget=BudgetLedger(),
        audit=CallAudit(sinks=[MemoryAuditSink()]),
    )


def _plan(**overrides):  # type: ignore[no-untyped-def]
    plan = {
        "goal": "使用正确凭证登录",
        "scenario": "login_success",
        "page": "login",
        "steps": [
            {"intent": "navigate", "semantic_object": "登录页", "note": ""},
            {"intent": "fill", "semantic_object": "用户名", "note": ""},
            {"intent": "fill", "semantic_object": "密码", "note": ""},
            {"intent": "submit", "semantic_object": "登录按钮", "note": ""},
        ],
        "expected_kinds": ["ui"],
        "needs_context": [],
        "conflicts": [],
        "confidence": 0.9,
    }
    plan.update(overrides)
    return plan


def test_plan_fixes_paraphrased_scenario_misclassification(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """改写措辞被规则误判为 generic；规划层识别真实意图后由规则生成正确步骤。"""
    compiler = NLCompiler(ai_runtime=_runtime(monkeypatch, payload=_plan()), mode="plan_then_act")
    draft = compiler.draft("凭证有效即可完成身份认证。", intent_ref="hard-02")
    assert draft.provenance is Provenance.FAKE
    assert draft.scenario == "login_success"
    assert draft.requirement.page_id == "login"
    # 可执行步骤来自确定性规则：navigate/fill/fill/click + assert 观测，无 wait 噪声
    actions = [s.action for s in draft.steps]
    assert "wait" not in actions
    assert actions.count("fill") == 2
    assert actions.count("click") >= 1
    assert draft.candidate is not None
    assert draft.llm_meta["strategy"] == "plan_then_act"
    assert draft.llm_meta["plan"]["scenario"] == "login_success"


def test_plan_steps_never_become_executable_directly(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """模型规划里出现 wait / 多余步骤也不得直接变成可执行步骤。"""
    payload = _plan(
        steps=[
            {"intent": "wait", "semantic_object": "2秒", "note": ""},
            {"intent": "assert", "semantic_object": "虚构元素", "note": ""},
        ]
    )
    compiler = NLCompiler(ai_runtime=_runtime(monkeypatch, payload=payload), mode="plan_then_act")
    draft = compiler.draft("用户登录成功。")
    assert all(s.action != "wait" for s in draft.steps)
    assert all(
        s.target is None or s.target.strategy in {"test_id", "role", "label", "placeholder"}
        for s in draft.steps
    )


def test_plan_needs_context_does_not_force_generation(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """needs_context 非空 → 规则兜底 + 显式警告，不把不确定信息当事实。"""
    payload = _plan(needs_context=["需求未说明期望的是成功提示还是业务状态"])
    compiler = NLCompiler(ai_runtime=_runtime(monkeypatch, payload=payload), mode="plan_then_act")
    draft = compiler.draft("凭证有效即可完成身份认证。")
    assert draft.provenance is Provenance.RULE
    assert draft.llm_meta["fallback_reason"] == "LLM_PLAN_NEEDS_CONTEXT"
    assert any("LLM_PLAN_NEEDS_CONTEXT" in w for w in draft.warnings)
    assert draft.scenario == "generic"  # 回落规则解析


def test_plan_conflict_does_not_force_generation(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """conflicts 非空 → 不采信规划，回落规则。"""
    payload = _plan(conflicts=["目标应用未启用鉴权"])
    compiler = NLCompiler(ai_runtime=_runtime(monkeypatch, payload=payload), mode="plan_then_act")
    draft = compiler.draft("用户登录成功。")
    assert draft.provenance is Provenance.RULE
    assert draft.llm_meta["fallback_reason"] == "LLM_PLAN_NEEDS_CONTEXT"
    assert any("LLM_PLAN_CONFLICT" in w for w in draft.warnings)


@pytest.mark.parametrize(
    "bad,reason",
    [
        ({"scenario": "unsupported"}, "LLM_PLAN_UNSUPPORTED_SCENARIO"),
        ({"confidence": 0.1}, "LLM_PLAN_LOW_CONFIDENCE"),
    ],
)
def test_plan_out_of_whitelist_falls_back(monkeypatch, bad, reason) -> None:  # type: ignore[no-untyped-def]
    """越界标签 / 低置信度一律不采信，回落规则并标记原因。"""
    compiler = NLCompiler(
        ai_runtime=_runtime(monkeypatch, payload=_plan(**bad)), mode="plan_then_act"
    )
    draft = compiler.draft("用户登录成功。")
    assert draft.provenance is Provenance.RULE
    assert draft.llm_meta["fallback_reason"] == reason
    assert draft.candidate is not None


@pytest.mark.parametrize("bad", [{"scenario": "delete_everything"}, {"page": "admin"}])
def test_plan_schema_rejects_out_of_enum(monkeypatch, bad) -> None:  # type: ignore[no-untyped-def]
    """Schema 层直接拒绝枚举外标签（extra/枚举硬约束），回落规则且审计原因明确。"""
    compiler = NLCompiler(
        ai_runtime=_runtime(monkeypatch, payload=_plan(**bad)), mode="plan_then_act"
    )
    draft = compiler.draft("用户登录成功。")
    assert draft.provenance is Provenance.RULE
    assert draft.llm_meta["fallback_reason"] in {
        "invalid_structured_output",
        "LLM_PLAN_INVALID_PAGE",
    }
    assert draft.candidate is not None


def test_plan_failure_falls_back_to_rule(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """模型调用失败 → 规则兜底，provenance 如实标记。"""
    compiler = NLCompiler(
        ai_runtime=_runtime(monkeypatch, error=LLMError("timeout", "slow")),
        mode="plan_then_act",
    )
    draft = compiler.draft("用户登录成功。")
    assert draft.provenance is Provenance.RULE
    assert any("LLM_PLAN_FALLBACK" in w for w in draft.warnings)
    assert draft.candidate is not None


def test_plan_cannot_invent_locator_or_expected(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Schema 严格拒绝模型夹带的 locator / expected 字段（extra=forbid）。"""
    from pydantic import ValidationError
    from traceguard_agents.ai.schemas import CompilePlan

    payload = _plan()
    payload["steps"][0]["target"] = {"strategy": "css", "value": "#ghost"}
    with pytest.raises(ValidationError):
        CompilePlan.model_validate(payload)
    payload2 = _plan()
    payload2["expected"] = {"test_id": "ghost"}
    with pytest.raises(ValidationError):
        CompilePlan.model_validate(payload2)


def test_plan_does_not_auto_approve_or_bind_oracle(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """规划通过也不自动审批 / 绑定 Oracle（安全边界不变量）。"""
    compiler = NLCompiler(ai_runtime=_runtime(monkeypatch, payload=_plan()), mode="plan_then_act")
    draft = compiler.draft("用户登录成功。")
    assert draft.candidate is not None
    assert draft.candidate.review_status == "DRAFT"
    assert all(c.get("approved_by_agent") is False for c in draft.oracle_candidates)
