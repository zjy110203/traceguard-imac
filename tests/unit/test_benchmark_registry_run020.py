"""RUN-020 WP5：数据集 manifest 守卫、实验规格与指标手算对照。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from traceguard_benchmark.metrics import (
    compiler_metrics,
    diagnosis_metrics,
    jaccard,
    lcs_length,
    repair_metrics,
    safe_div,
    sequence_similarity,
)
from traceguard_benchmark.registry import (
    DatasetIntegrityError,
    ExperimentSpec,
    ExperimentSpecError,
    load_dataset,
    write_dataset,
)

CASES = [
    {
        "case_id": "c1",
        "scenario_type": "login",
        "input": {"requirement": "用户登录成功"},
        "expected": {"scenario": "login_success", "actions": ["navigate", "fill"]},
    },
    {
        "case_id": "c2",
        "scenario_type": "login",
        "input": {"requirement": "错误密码"},
        "expected": {"scenario": "login_failure", "actions": ["navigate", "fill"]},
    },
]


@pytest.fixture()
def dataset_dir(tmp_path) -> Path:  # type: ignore[no-untyped-def]
    path = tmp_path / "ds"
    write_dataset(
        path,
        dataset_id="unit-ds",
        version="v1",
        suite="compiler",
        cases=CASES,
        evaluation_policy={"x": "y"},
    )
    return path


def test_load_dataset_ok(dataset_dir: Path) -> None:
    ds = load_dataset(dataset_dir)
    assert ds.ref.case_count == 2
    assert ds.ref.holdout is True
    assert ds.case_ids() == ["c1", "c2"]


def test_tampered_case_is_rejected(dataset_dir: Path) -> None:
    cases_path = dataset_dir / "cases.jsonl"
    lines = cases_path.read_text(encoding="utf-8").splitlines()
    payload = json.loads(lines[0])
    payload["expected"]["scenario"] = "tampered"
    lines[0] = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    cases_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(DatasetIntegrityError) as exc:
        load_dataset(dataset_dir)
    assert exc.value.message == "DATASET_TAMPERED"


def test_removed_case_is_rejected(dataset_dir: Path) -> None:
    cases_path = dataset_dir / "cases.jsonl"
    lines = cases_path.read_text(encoding="utf-8").splitlines()
    cases_path.write_text(lines[0] + "\n", encoding="utf-8")
    with pytest.raises(DatasetIntegrityError) as exc:
        load_dataset(dataset_dir)
    assert exc.value.message == "DATASET_CASE_SET_MISMATCH"


def test_manifest_digest_is_checked(dataset_dir: Path) -> None:
    manifest_path = dataset_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["manifest_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DatasetIntegrityError) as exc:
        load_dataset(dataset_dir)
    assert exc.value.message == "MANIFEST_DIGEST_MISMATCH"


def test_experiment_requires_rule_arm(dataset_dir: Path) -> None:
    ds = load_dataset(dataset_dir)
    spec = ExperimentSpec(experiment_id="e1", suite="compiler", dataset=ds.ref, arms=("real",))
    with pytest.raises(ExperimentSpecError) as exc:
        spec.validate()
    assert "RULE_ARM_REQUIRED" in str(exc.value)


def test_experiment_rejects_unknown_suite(dataset_dir: Path) -> None:
    ds = load_dataset(dataset_dir)
    spec = ExperimentSpec(experiment_id="e1", suite="unknown", dataset=ds.ref, arms=("rule",))
    with pytest.raises(ExperimentSpecError):
        spec.validate()


def test_safe_div_returns_none_on_zero() -> None:
    assert safe_div(1, 0) is None
    assert safe_div(1, 2) == 0.5


def test_lcs_and_similarity() -> None:
    assert lcs_length(["a", "b", "c"], ["a", "c"]) == 2
    assert sequence_similarity(["a", "b"], ["a", "b"]) == 1.0
    assert sequence_similarity([], []) == 1.0
    assert sequence_similarity(["a"], []) == 0.0
    assert sequence_similarity(["a", "b", "c", "d"], ["a", "x", "y", "d"]) == 0.5


def test_jaccard() -> None:
    assert jaccard(["ui"], ["ui"]) == 1.0
    assert jaccard(["ui", "business_state"], ["ui"]) == 0.5
    assert jaccard([], []) == 1.0


def test_compiler_metrics_hand_computed() -> None:
    results = [
        {
            "case_id": "a",
            "expected": {
                "scenario": "login",
                "page_id": "login",
                "actions": ["navigate", "fill"],
                "assertion_kinds": ["ui"],
                "blocking": False,
            },
            "predicted": {
                "scenario": "login",
                "page_id": "login",
                "actions": ["navigate", "fill"],
                "assertion_kinds": ["ui"],
                "blocking": False,
                "oracle_valid": True,
            },
            "difficulty": "easy",
        },
        {
            "case_id": "b",
            "expected": {
                "scenario": "create",
                "page_id": "new",
                "actions": ["navigate", "click"],
                "assertion_kinds": ["ui"],
                "blocking": False,
            },
            "predicted": {
                "scenario": "login",
                "page_id": "new",
                "actions": ["navigate"],
                "assertion_kinds": ["ui", "api"],
                "blocking": False,
                "oracle_valid": False,
            },
            "difficulty": "hard",
        },
    ]
    m = compiler_metrics(results)
    assert m["cases"] == 2
    assert m["step_accuracy"] == round((1.0 + 0.5) / 2, 4)
    assert m["requirement_coverage"] == round((1.0 + 0.5) / 2, 4)
    assert m["assertion_accuracy"] == round((1.0 + 0.5) / 2, 4)
    assert m["oracle_validity"] == 0.5
    assert m["executability_rate"] is None
    assert m["human_edit_rate"] is None


def test_diagnosis_metrics_hand_computed() -> None:
    results = [
        {
            "case_id": "1",
            "expected": {"root_causes": ["API"], "primary": "API"},
            "predicted": {"root_causes": ["API"], "primary": "API"},
        },
        {
            "case_id": "2",
            "expected": {"root_causes": ["LOCATOR"], "primary": "LOCATOR"},
            "predicted": {"root_causes": [], "primary": None, "abstained": True},
        },
        {
            "case_id": "3",
            "expected": {"root_causes": [], "primary": None},
            "predicted": {"root_causes": ["API"], "primary": "API"},
        },
    ]
    m = diagnosis_metrics(results, labels=["API", "LOCATOR"])
    assert m["per_label"]["API"]["tp"] == 1
    assert m["per_label"]["API"]["fp"] == 1
    assert m["per_label"]["API"]["precision"] == 0.5
    assert m["per_label"]["LOCATOR"]["fn"] == 1
    assert m["per_label"]["LOCATOR"]["recall"] == 0.0
    assert m["primary_accuracy"] == 0.5
    assert m["false_alarm_rate"] == round(1 / 3, 4)
    assert m["abstention_rate"] == 0.5


def test_repair_metrics_hand_computed() -> None:
    results = [
        {
            "case_id": "1",
            "expected": {"accepted": True, "value": "v2"},
            "predicted": {"accepted": True, "chosen": "v2"},
        },
        {
            "case_id": "2",
            "expected": {"accepted": True, "value": "v3"},
            "predicted": {"accepted": False, "chosen": None},
        },
        {
            "case_id": "3",
            "expected": {"accepted": False, "value": None},
            "predicted": {"accepted": True, "chosen": "guess"},
        },
    ]
    m = repair_metrics(results)
    assert m["repair_success_rate"] == 0.5
    assert m["false_repair_rate"] == 0.5
    assert m["regression_pass_rate"] is None
