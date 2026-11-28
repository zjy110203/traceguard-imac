"""RUN-020 WP2-T1/T3/T4/T5：画像、页面对象、步骤生成与歧义阻断。"""

from __future__ import annotations

import json

import pytest
from traceguard_agents.compiler.nl.ambiguity import AmbiguityDetector
from traceguard_agents.compiler.nl.app_profile import (
    AppProfile,
    AppProfileError,
    default_profile,
    load_profile,
)
from traceguard_agents.compiler.nl.page_objects import PageObjectResolver, ResolutionError
from traceguard_agents.compiler.nl.pipeline import NLCompiler
from traceguard_agents.compiler.nl.requirements import RequirementParser
from traceguard_agents.compiler.nl.step_generator import StepGenerator


def test_default_profile_loads_and_is_versioned() -> None:
    profile = default_profile()
    assert profile.profile_id == "teamflow"
    assert profile.ref == "teamflow@v1"
    assert profile.page("login") is not None
    assert profile.element("login", "login.username").value == "username"


def test_profile_rejects_element_with_unknown_page(tmp_path) -> None:  # type: ignore[no-untyped-def]
    payload = json.loads(default_profile().model_dump_json())
    payload["elements"]["login.username"]["page_id"] = "ghost"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(AppProfileError) as exc:
        load_profile(str(path))
    assert exc.value.code == "PROFILE_INVALID"


def test_profile_rejects_empty_locator(tmp_path) -> None:  # type: ignore[no-untyped-def]
    payload = json.loads(default_profile().model_dump_json())
    payload["elements"]["login.username"]["value"] = "   "
    path = tmp_path / "bad2.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(AppProfileError):
        load_profile(str(path))


def test_profile_rejects_unknown_strategy(tmp_path) -> None:  # type: ignore[no-untyped-def]
    payload = json.loads(default_profile().model_dump_json())
    payload["elements"]["login.username"]["strategy"] = "magic"
    path = tmp_path / "bad3.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(AppProfileError):
        load_profile(str(path))


def test_profile_rejects_duplicate_page_id() -> None:
    payload = json.loads(default_profile().model_dump_json())
    payload["routes"].append(dict(payload["routes"][0], path="/dup"))
    with pytest.raises(Exception):  # noqa: B017 - pydantic ValidationError
        AppProfile.model_validate(payload)


def test_resolver_hit_and_miss() -> None:
    resolver = PageObjectResolver(default_profile())
    hit = resolver.resolve("login", "用户名")
    assert hit.key == "login.username"
    assert hit.locator.strategy == "test_id"
    with pytest.raises(ResolutionError) as exc:
        resolver.resolve("login", "验证码")
    assert exc.value.code == "MISSING_LOCATOR"


def test_resolver_rejects_css_generation(tmp_path) -> None:  # type: ignore[no-untyped-def]
    payload = json.loads(default_profile().model_dump_json())
    payload["elements"]["login.username"]["strategy"] = "css"
    payload["elements"]["login.username"]["value"] = "#username"
    profile = AppProfile.model_validate(payload)
    resolver = PageObjectResolver(profile)
    with pytest.raises(ResolutionError) as exc:
        resolver.element("login", "login.username")
        resolver.locator(profile.element("login", "login.username"))
    assert exc.value.code == "UNSUPPORTED_LOCATOR_STRATEGY"


def test_resolver_verify_locator_only_accepts_profile_values() -> None:
    resolver = PageObjectResolver(default_profile())
    assert resolver.verify_locator({"strategy": "test_id", "value": "username"}) is True
    assert resolver.verify_locator({"strategy": "test_id", "value": "invented"}) is False
    assert resolver.verify_locator({"strategy": "css", "value": "#username"}) is False


def test_step_generator_login_success_has_strong_ui_assertion() -> None:
    profile = default_profile()
    graph = RequirementParser().parse("用户登录成功。")
    out = StepGenerator(profile).generate(graph, intent_ref="intent_1")
    actions = [s.action for s in out.steps]
    assert actions[:4] == ["navigate", "fill", "fill", "click"]
    assert "assert" in actions
    assert out.assertions[0].expected["text_contains"] == "登录成功"
    assert out.oracle_candidates[0]["approved_by_agent"] is False


def test_step_generator_create_has_business_state_assertion() -> None:
    profile = default_profile()
    graph = RequirementParser().parse("用户可以创建项目。")
    out = StepGenerator(profile).generate(graph, intent_ref="intent_2", suffix="abc")
    kinds = {a.kind for a in out.assertions}
    assert "ui" in kinds
    assert "business_state" in kinds
    assert any(a.expected.get("api") == "/api/state/projects" for a in out.assertions)


def test_step_ids_are_deterministic() -> None:
    profile = default_profile()
    graph = RequirementParser().parse("用户可以创建项目。")
    gen = StepGenerator(profile)
    first = gen.generate(graph, suffix="x1")
    second = gen.generate(graph, suffix="x1")
    assert [s.step_id for s in first.steps] == [s.step_id for s in second.steps]


def test_ambiguity_detector_blocks_unknown_locator() -> None:
    err = ResolutionError("MISSING_LOCATOR", "缺少元素", page_id="login")
    report = AmbiguityDetector().detect(unknown_codes=[], resolution_errors=[err])
    assert report.blocking is True
    assert report.blocking_codes == ["MISSING_LOCATOR"]


def test_ambiguity_detector_weak_assertion_is_non_blocking() -> None:
    report = AmbiguityDetector().detect(unknown_codes=[], warnings=["WEAK_ASSERTION: only title"])
    assert report.blocking is False
    assert report.questions[0].blocking is False


def test_ambiguity_report_is_serializable() -> None:
    report = AmbiguityDetector().detect(
        unknown_codes=["MISSING_EXPECTED_RESULT"], scenario="authorization", auth_conflict=True
    )
    payload = report.to_dict()
    assert payload["blocking"] is True
    assert {q["code"] for q in payload["questions"]} >= {
        "MISSING_EXPECTED_RESULT",
        "REQUIREMENT_CONFLICTS_WITH_APP",
    }


# ------------------------------------------------------------------ pipeline


def test_pipeline_login_success_produces_candidate() -> None:
    draft = NLCompiler().draft("用户登录成功。", intent_ref="intent_1")
    assert draft.blocking is False
    assert draft.candidate is not None
    assert draft.candidate.review_status == "DRAFT"
    assert draft.candidate.compile_source == "compiler"
    assert draft.candidate.intent_ref == "intent_1"
    assert draft.provenance.value == "RULE_PROVIDER"
    assert all(a.oracle_id is None for a in draft.candidate.assertions)


def test_pipeline_authorization_is_blocked() -> None:
    draft = NLCompiler().draft("未登录用户不能访问管理页面。")
    assert draft.blocking is True
    assert draft.candidate is None
    assert "REQUIREMENT_CONFLICTS_WITH_APP" in draft.questions.blocking_codes


def test_pipeline_search_is_blocked() -> None:
    draft = NLCompiler().draft("搜索结果应该与关键词匹配。")
    assert draft.blocking is True
    assert draft.candidate is None


def test_pipeline_create_with_foreign_object_is_blocked_not_faked() -> None:
    """订单在画像中不存在：必须阻断并给出问题，不得静默替换成项目继续生成。"""
    draft = NLCompiler().draft("用户可以创建订单。", intent_ref="intent_3")
    assert draft.blocking is True
    assert draft.candidate is None
    assert "UNSUPPORTED_SCENARIO" in draft.questions.blocking_codes
    assert any("OBJECT_SUBSTITUTED" in w for w in draft.warnings)


def test_pipeline_analyze_returns_questions() -> None:
    result = NLCompiler().analyze("打开项目列表")
    assert result["requirement"]["scenario"] == "list_detail"
    assert result["blocking"] is True  # 缺预期结果


def test_pipeline_llm_rejects_invented_locator(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from traceguard_agents.ai.audit import CallAudit, MemoryAuditSink
    from traceguard_agents.ai.budget import BudgetLedger
    from traceguard_agents.ai.provenance import Provenance
    from traceguard_agents.ai.providers import FakeProviderAdapter, ProviderRegistry
    from traceguard_agents.ai.retry import RetryPolicy
    from traceguard_agents.ai.runtime import AIRuntime

    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    payload = {
        "requirement_summary": "登录成功",
        "steps": [
            {
                "action": "navigate",
                "value": "/login",
                "description": "打开登录页",
            },
            {
                "action": "fill",
                "target": {"strategy": "test_id", "value": "username"},
                "value": "tester",
            },
            {
                "action": "fill",
                "target": {"strategy": "css", "value": "#password"},
                "value": "x",
            },
        ],
        "assertions": [
            {
                "description": "提示登录成功",
                "kind": "ui",
                "expected": {"test_id": "login-message", "text_contains": "登录成功"},
            },
            {
                "description": "编造元素",
                "kind": "ui",
                "expected": {"test_id": "ghost-element"},
            },
        ],
        "unknowns": [],
    }
    provider = FakeProviderAdapter({"compile_advice": payload})
    registry = ProviderRegistry()
    registry.register(provider.name, provider)
    runtime = AIRuntime(
        registry=registry,
        provider_name="fake",
        retry=RetryPolicy(max_attempts=2, base_delay_s=0.0, cap_delay_s=0.0),
        budget=BudgetLedger(),
        audit=CallAudit(sinks=[MemoryAuditSink()]),
    )
    compiler = NLCompiler(ai_runtime=runtime, mode="llm_only")
    draft = compiler.draft("用户登录成功。", intent_ref="intent_4")
    assert draft.provenance is Provenance.FAKE
    assert any("LLM_LOCATOR_REJECTED" in w for w in draft.warnings)
    assert any("LLM_ASSERTION_DROPPED" in w for w in draft.warnings)
    assert draft.candidate is not None
    assert all(s.target is None or s.target.strategy != "css" for s in draft.candidate.steps)


def test_pipeline_llm_failure_falls_back_to_rule(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from traceguard_agents.ai.audit import CallAudit, MemoryAuditSink
    from traceguard_agents.ai.budget import BudgetLedger
    from traceguard_agents.ai.provenance import Provenance
    from traceguard_agents.ai.providers import FakeProviderAdapter, ProviderRegistry
    from traceguard_agents.ai.retry import RetryPolicy
    from traceguard_agents.ai.runtime import AIRuntime
    from traceguard_agents.gateway.llm_gateway import LLMError

    monkeypatch.setenv("TG_LLM_FAKE", "1")
    monkeypatch.setenv("TG_ENVIRONMENT", "test")
    provider = FakeProviderAdapter(error=LLMError("timeout", "slow"))
    registry = ProviderRegistry()
    registry.register(provider.name, provider)
    runtime = AIRuntime(
        registry=registry,
        provider_name="fake",
        retry=RetryPolicy(max_attempts=1, base_delay_s=0.0, cap_delay_s=0.0),
        budget=BudgetLedger(),
        audit=CallAudit(sinks=[MemoryAuditSink()]),
    )
    draft = NLCompiler(ai_runtime=runtime, mode="llm_only").draft("用户登录成功。")
    assert draft.provenance is Provenance.RULE
    assert draft.llm_meta["fallback"] is True
    assert any("LLM_COMPILER_FALLBACK" in w for w in draft.warnings)
    assert draft.candidate is not None  # 规则兜底仍可产候选，但 provenance 如实标记
