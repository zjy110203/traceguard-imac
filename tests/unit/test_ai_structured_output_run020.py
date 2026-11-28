"""RUN-020 WP1-T4：结构化输出校验（缺字段 / 多字段 / 类型错 / 嵌套错）。"""

from __future__ import annotations

import pytest
from traceguard_agents.ai.schemas import (
    SCHEMAS,
    CompileAdvice,
    DiagnosisHypotheses,
    RepairPatchSet,
    schema_for,
)
from traceguard_agents.ai.validation import StructuredOutputError, validate_payload


def _valid_advice() -> dict:
    return {
        "requirement_summary": "登录成功",
        "steps": [
            {"action": "navigate", "value": "/login"},
            {
                "action": "fill",
                "target": {"strategy": "test_id", "value": "username"},
                "value": "t",
            },
        ],
        "assertions": [
            {
                "description": "提示登录成功",
                "kind": "ui",
                "expected": {"test_id": "login-message", "text_contains": "登录成功"},
            }
        ],
        "unknowns": [],
    }


def test_valid_advice_passes() -> None:
    model = validate_payload(CompileAdvice, _valid_advice(), schema_id="compile_advice")
    assert model.steps[1].target.value == "username"


def test_missing_required_field_is_rejected() -> None:
    payload = _valid_advice()
    payload["assertions"][0].pop("kind")
    with pytest.raises(StructuredOutputError) as exc:
        validate_payload(CompileAdvice, payload, schema_id="compile_advice")
    assert "kind" in exc.value.detail
    assert exc.value.errors


def test_extra_field_is_rejected() -> None:
    payload = _valid_advice()
    payload["drop_tables"] = True
    with pytest.raises(StructuredOutputError) as exc:
        validate_payload(CompileAdvice, payload, schema_id="compile_advice")
    assert "extra_forbidden" in str(exc.value.summary()) or "Extra inputs" in str(exc.value)


def test_wrong_type_is_rejected() -> None:
    payload = _valid_advice()
    payload["steps"] = "not-a-list"
    with pytest.raises(StructuredOutputError):
        validate_payload(CompileAdvice, payload, schema_id="compile_advice")


def test_nested_enum_violation_is_rejected() -> None:
    payload = _valid_advice()
    payload["assertions"][0]["kind"] = "vibes"
    with pytest.raises(StructuredOutputError):
        validate_payload(CompileAdvice, payload, schema_id="compile_advice")


def test_non_object_payload_is_rejected() -> None:
    with pytest.raises(StructuredOutputError):
        validate_payload(CompileAdvice, ["x"], schema_id="compile_advice")  # type: ignore[arg-type]


def test_diagnosis_schema_confidence_bounds() -> None:
    payload = {
        "hypotheses": [
            {
                "description": "接口 500",
                "failure_domain": "API",
                "supporting_evidence_ids": ["evd_1"],
                "confidence": 1.4,
            }
        ]
    }
    with pytest.raises(StructuredOutputError):
        validate_payload(DiagnosisHypotheses, payload, schema_id="diagnosis_hypotheses")


def test_repair_patch_set_limits_changes() -> None:
    payload = {"changes": [{"path": f"steps[{i}].target", "value": "x"} for i in range(9)]}
    with pytest.raises(StructuredOutputError):
        validate_payload(RepairPatchSet, payload, schema_id="repair_patch_set")


def test_schema_for_unknown_id_fails() -> None:
    with pytest.raises(KeyError):
        schema_for("no_such_schema")


def test_all_registered_schemas_are_strict() -> None:
    for schema_id, model in SCHEMAS.items():
        assert model.model_config.get("extra") == "forbid", schema_id
