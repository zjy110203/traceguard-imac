"""RUN-020 WP4：PatchContract / Locator 修复 / 断言修复（含反例）。"""

from __future__ import annotations

import pytest
from traceguard_agents.healing.assertion_repair import (
    REJECT_KEY_SET_CHANGED,
    REJECT_NOT_FOUND,
    REJECT_ORACLE_INCOMPATIBLE,
    REJECT_TYPE_MISMATCH,
    plan_assertion_repair,
)
from traceguard_agents.healing.locator_repair import (
    LocatorCandidate,
    candidates_from_observed,
    plan_locator_repair,
)
from traceguard_agents.healing.patch_contract import (
    PatchContract,
    detect_weakening,
)
from traceguard_contracts.models import AssertionSpec, LocatorSpec, TestCaseVersion, TestStep


def _tc(**overrides) -> TestCaseVersion:  # type: ignore[no-untyped-def]
    base = TestCaseVersion(
        testcase_id="tcase_wp4",
        version=3,
        steps=[
            TestStep(
                step_id="s1",
                action="navigate",
                value="/projects/new",
            ),
            TestStep(
                step_id="s2",
                action="fill",
                target=LocatorSpec(
                    strategy="test_id",
                    value="project-name",
                    source="compiler",
                    stability_score=0.85,
                ),
                value="RUN020-1",
            ),
            TestStep(
                step_id="s3",
                action="click",
                target=LocatorSpec(
                    strategy="test_id",
                    value="create-submit",
                    source="compiler",
                    stability_score=0.85,
                ),
            ),
        ],
        assertions=[
            AssertionSpec(
                assertion_id="a_ui",
                description="创建成功",
                kind="ui",
                expected={"test_id": "banner-success", "text_contains": "项目创建成功"},
                oracle_id="oracle_ui",
                oracle_version=1,
            ),
            AssertionSpec(
                assertion_id="a_state",
                description="业务状态",
                kind="business_state",
                expected={"api": "/api/state/projects", "field": "count", "op": "gte", "value": 1},
                oracle_id="oracle_state",
                oracle_version=2,
            ),
        ],
        run_config={"base_url": "http://127.0.0.1:8001", "timeout_ms": 5000},
        compile_source="compiler",
        created_at="2026-11-28T00:00:00+00:00",
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


# ------------------------------------------------------------------ contract


def test_allowed_locator_patch_applies() -> None:
    base = _tc()
    contract = PatchContract()
    changes = [{"path": "steps[2].target.value", "value": "create-submit-v2"}]
    result = contract.validate(base, changes, evidence_refs=["evd_1"])
    assert result.ok is True
    candidate = contract.apply(base, changes)
    assert candidate.steps[2].target.value == "create-submit-v2"
    assert candidate.steps[2].target.strategy == "test_id"


def test_forbidden_assertion_path_is_rejected() -> None:
    base = _tc()
    result = PatchContract().validate(
        base, [{"path": "assertions[0].expected.text_contains", "value": "x"}], evidence_refs=["e"]
    )
    assert result.ok is False
    assert any(v.code == "PATCH_CONTRACT_VIOLATED" for v in result.violations)


@pytest.mark.parametrize(
    "path",
    [
        "oracle_id",
        "testcase_id",
        "version",
        "compile_source",
        "review_status",
        "cleanup_policy",
        "run_config.base_url",
        "source_ref",
    ],
)
def test_forbidden_identity_paths_are_rejected(path: str) -> None:
    base = _tc()
    result = PatchContract().validate(base, [{"path": path, "value": "x"}], evidence_refs=["e"])
    assert result.ok is False


def test_change_count_is_capped() -> None:
    base = _tc()
    changes = [{"path": f"steps[{i}].value", "value": "x"} for i in range(6)]
    result = PatchContract().validate(base, changes, evidence_refs=["e"])
    assert result.ok is False
    assert any("超过上限" in v.message for v in result.violations)


def test_evidence_refs_are_required() -> None:
    base = _tc()
    result = PatchContract().validate(base, [{"path": "steps[1].value", "value": "x"}])
    assert result.ok is False
    assert any(v.path == "evidence_refs" for v in result.violations)


def test_unknown_evidence_is_rejected() -> None:
    base = _tc()
    result = PatchContract().validate(
        base,
        [{"path": "steps[1].value", "value": "x"}],
        evidence_refs=["evd_ghost"],
        available_evidence_ids={"evd_real"},
    )
    assert result.ok is False


def test_timeout_can_only_be_tightened() -> None:
    base = _tc()
    contract = PatchContract()
    tightened = contract.validate(
        base, [{"path": "run_config.timeout_ms", "value": 3000}], evidence_refs=["e"]
    )
    assert tightened.ok is True
    widened = contract.validate(
        base, [{"path": "run_config.timeout_ms", "value": 30000}], evidence_refs=["e"]
    )
    assert widened.ok is False


def test_css_strategy_via_patch_is_rejected() -> None:
    base = _tc()
    result = PatchContract().validate(
        base, [{"path": "steps[2].target.strategy", "value": "css"}], evidence_refs=["e"]
    )
    assert result.ok is False


def test_step_index_out_of_range_is_rejected() -> None:
    base = _tc()
    result = PatchContract().validate(
        base, [{"path": "steps[9].target.value", "value": "x"}], evidence_refs=["e"]
    )
    assert result.ok is False


def test_coarse_target_patch_is_supported() -> None:
    """与既有 Repair 应用器同构：steps[N].target 整对象替换。"""
    base = _tc()
    contract = PatchContract()
    changes = [
        {
            "path": "steps[2].target",
            "value": {"strategy": "test_id", "value": "create-submit-v2", "stability_score": 0.85},
        }
    ]
    result = contract.validate(base, changes, evidence_refs=["evd_1"])
    assert result.ok is True, result.to_dict()
    candidate = contract.apply(base, changes)
    assert candidate.steps[2].target.value == "create-submit-v2"
    assert candidate.steps[2].target.source == "healed"


def test_coarse_target_rejects_extra_fields_and_bad_strategy() -> None:
    base = _tc()
    contract = PatchContract()
    extra = contract.validate(
        base,
        [{"path": "steps[2].target", "value": {"strategy": "test_id", "value": "x", "css": "#x"}}],
        evidence_refs=["e"],
    )
    assert extra.ok is False
    bad = contract.validate(
        base,
        [{"path": "steps[2].target", "value": {"strategy": "xpath", "value": "//b"}}],
        evidence_refs=["e"],
    )
    assert bad.ok is False


def test_validate_after_detects_assertion_deletion() -> None:
    base = _tc()
    candidate = base.model_copy(deep=True)
    candidate.assertions = [a for a in candidate.assertions if a.assertion_id != "a_ui"]
    result = PatchContract().validate_after(base, candidate)
    assert result.ok is False
    assert any("必需断言被删除" in v.message for v in result.violations)


def test_validate_after_detects_oracle_change() -> None:
    base = _tc()
    candidate = base.model_copy(deep=True)
    candidate.assertions[0].oracle_id = "oracle_other"
    result = PatchContract().validate_after(base, candidate)
    assert result.ok is False
    assert any(v.code == "ORACLE_INCOMPATIBLE" for v in result.violations)


def test_detect_weakening_flags_threshold_and_type() -> None:
    base = _tc()
    candidate = base.model_copy(deep=True)
    candidate.assertions[1].expected["value"] = 0
    assert any("阈值被下调" in r for r in detect_weakening(base, candidate))

    candidate2 = base.model_copy(deep=True)
    candidate2.assertions[1].expected["value"] = "1"
    assert any("类型被改变" in r for r in detect_weakening(base, candidate2))


# ------------------------------------------------------------ locator repair


def test_candidates_filter_disallowed_strategies() -> None:
    observed = [
        {"strategy": "css", "value": "#submit"},
        {"strategy": "test_id", "value": "create-submit-v2"},
        {"strategy": "xpath", "value": "//button"},
    ]
    out = candidates_from_observed(observed)
    assert [c.value for c in out] == ["create-submit-v2"]


def test_locator_repair_picks_best_candidate() -> None:
    base = _tc()
    plan = plan_locator_repair(
        base,
        "s3",
        [
            LocatorCandidate("placeholder", "创建", 0.68),
            LocatorCandidate("test_id", "create-submit-v2", 0.85),
        ],
        evidence_refs=["evd_dom"],
    )
    assert plan.accepted is True
    assert plan.chosen.value == "create-submit-v2"
    assert plan.patch_set["changes"][0]["path"] == "steps[2].target"
    assert plan.patch_set["changes"][0]["value"]["value"] == "create-submit-v2"


def test_locator_repair_rejects_stability_decrease() -> None:
    base = _tc()
    plan = plan_locator_repair(
        base,
        "s3",
        [LocatorCandidate("placeholder", "创建", 0.5)],
        evidence_refs=["evd_dom"],
    )
    assert plan.accepted is False
    assert plan.rejected[0]["reason"] == "STABILITY_DECREASE"


def test_locator_repair_requires_evidence() -> None:
    base = _tc()
    plan = plan_locator_repair(
        base, "s3", [LocatorCandidate("test_id", "create-submit-v2", 0.85)], evidence_refs=[]
    )
    assert plan.accepted is False


def test_locator_repair_unknown_step() -> None:
    base = _tc()
    plan = plan_locator_repair(
        base, "s99", [LocatorCandidate("test_id", "x", 0.9)], evidence_refs=["e"]
    )
    assert plan.accepted is False
    assert plan.reason == "STEP_NOT_FOUND"


def test_locator_repair_preserves_assertions_and_oracles() -> None:
    base = _tc()
    plan = plan_locator_repair(
        base,
        "s2",
        [LocatorCandidate("test_id", "project-name-v2", 0.85)],
        evidence_refs=["evd_dom"],
    )
    assert plan.accepted is True
    assert plan.candidate_version is not None
    assert plan.candidate_version.assertions == base.assertions
    assert plan.candidate_version.steps[2] == base.steps[2]


# ---------------------------------------------------------- assertion repair


def test_assertion_repair_accepts_same_type_value_update() -> None:
    base = _tc()
    plan = plan_assertion_repair(
        base, "a_ui", {"test_id": "banner-success", "text_contains": "项目已创建"}
    )
    assert plan.accepted is True
    assert plan.candidate_version is not None
    assert plan.candidate_version.version == base.version + 1
    assert plan.candidate_version.compile_source == "healed"
    assert plan.candidate_version.assertions[0].oracle_id == "oracle_ui"


def test_assertion_repair_rejects_type_mismatch() -> None:
    base = _tc()
    plan = plan_assertion_repair(base, "a_ui", {"test_id": "banner-success", "text_contains": 123})
    assert plan.accepted is False
    assert plan.reason == REJECT_TYPE_MISMATCH


def test_assertion_repair_rejects_key_set_change() -> None:
    base = _tc()
    plan = plan_assertion_repair(base, "a_ui", {"test_id": "banner-success"})
    assert plan.accepted is False
    assert plan.reason == REJECT_KEY_SET_CHANGED


def test_assertion_repair_rejects_unknown_assertion() -> None:
    base = _tc()
    plan = plan_assertion_repair(base, "nope", {"test_id": "x"})
    assert plan.accepted is False
    assert plan.reason == REJECT_NOT_FOUND


def test_assertion_repair_rejects_oracle_incompatible_business_state() -> None:
    base = _tc()
    plan = plan_assertion_repair(
        base,
        "a_state",
        {"field": "count", "op": "gte", "value": 1},
    )
    assert plan.accepted is False
    assert plan.reason == REJECT_KEY_SET_CHANGED or plan.reason == REJECT_ORACLE_INCOMPATIBLE


def test_assertion_repair_rejects_weakening() -> None:
    base = _tc()
    plan = plan_assertion_repair(
        base,
        "a_state",
        {"api": "/api/state/projects", "field": "count", "op": "gte", "value": 0},
    )
    assert plan.accepted is False
    assert plan.reason in {"ASSERTION_WEAKENED", REJECT_ORACLE_INCOMPATIBLE}
