"""RUN-020 WP4：修复计划服务（证据必填 / 画像候选 / 契约校验）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from traceguard_api.services.repair_service import RepairService
from traceguard_core.errors import AppError
from traceguard_persistence import Database
from traceguard_persistence.catalog import CatalogService


class _EvidenceStub:
    def __init__(self, ids: list[str]) -> None:
        self._ids = ids

    def list(self, **kwargs):  # noqa: ANN003
        return [SimpleNamespace(evidence_id=i) for i in self._ids]

    def get(self, evidence_id: str):  # noqa: ANN201
        return SimpleNamespace(evidence_id=evidence_id) if evidence_id in self._ids else None


class _RuntimeStub:
    def __init__(self, catalog: CatalogService, evidence_ids: list[str]) -> None:
        self.catalog = catalog
        self.evidence = _EvidenceStub(evidence_ids)
        self.settings = SimpleNamespace(llm_repair_planner_enabled=False)
        self.docs = SimpleNamespace(get=lambda _id: None)

    def ai_runtime(self):  # noqa: ANN201
        return None


@pytest.fixture()
def catalog_and_tc():  # type: ignore[no-untyped-def]
    db = Database("sqlite:///:memory:")
    db.create_schema()
    catalog = CatalogService(db)
    payload = {
        "testcase_id": "tcase_plan",
        "version": 1,
        "steps": [
            {"step_id": "s1", "action": "navigate", "value": "/projects/new"},
            {
                "step_id": "s2",
                "action": "click",
                "target": {
                    "strategy": "test_id",
                    "value": "create-submit-v2",
                    "source": "compiler",
                    "stability_score": 0.85,
                },
            },
        ],
        "assertions": [
            {
                "assertion_id": "a1",
                "description": "创建成功",
                "kind": "ui",
                "expected": {"test_id": "banner-success", "text_contains": "项目创建成功"},
            }
        ],
        "compile_source": "compiler",
        "created_at": "2026-11-28T00:00:00+00:00",
    }
    created = catalog.create_testcase(payload, review_status="PENDING")
    return catalog, created


def test_patch_plan_requires_evidence(catalog_and_tc) -> None:  # type: ignore[no-untyped-def]
    catalog, _tc = catalog_and_tc
    service = RepairService(_RuntimeStub(catalog, []))  # type: ignore[arg-type]
    with pytest.raises(AppError) as exc:
        service.patch_plan(testcase_id="tcase_plan", base_version=1, step_id="s2")
    assert "EVIDENCE_REQUIRED" in exc.value.message


def test_patch_plan_uses_observed_candidates(catalog_and_tc) -> None:  # type: ignore[no-untyped-def]
    catalog, _tc = catalog_and_tc
    service = RepairService(_RuntimeStub(catalog, ["evd_1", "evd_2"]))  # type: ignore[arg-type]
    out = service.patch_plan(
        testcase_id="tcase_plan",
        base_version=1,
        step_id="s2",
        run_id="run_1",
        observed_elements=[{"strategy": "test_id", "value": "create-submit-v3"}],
    )
    assert out["candidate_source"] == "observed"
    assert out["plan"]["accepted"] is True
    assert out["plan"]["chosen"]["value"] == "create-submit-v3"
    assert out["evidence_refs"] == ["evd_1", "evd_2"]
    assert out["proposal"] is None


def test_patch_plan_falls_back_to_profile(catalog_and_tc) -> None:  # type: ignore[no-untyped-def]
    """没有外部观测时，只能从画像取同语义备选；找不到就如实拒绝。"""
    catalog, _tc = catalog_and_tc
    service = RepairService(_RuntimeStub(catalog, ["evd_1"]))  # type: ignore[arg-type]
    out = service.patch_plan(testcase_id="tcase_plan", base_version=1, step_id="s2", run_id="run_1")
    assert out["candidate_source"] == "app_profile"
    # 画像里 create-submit-v2 不存在 → 没有候选，必须如实拒绝
    assert out["plan"]["accepted"] is False


def test_patch_plan_rejects_unknown_evidence(catalog_and_tc) -> None:  # type: ignore[no-untyped-def]
    catalog, _tc = catalog_and_tc
    service = RepairService(_RuntimeStub(catalog, ["evd_real"]))  # type: ignore[arg-type]
    out = service.patch_plan(
        testcase_id="tcase_plan",
        base_version=1,
        step_id="s2",
        evidence_refs=["evd_ghost"],
        observed_elements=[{"strategy": "test_id", "value": "create-submit-v3"}],
    )
    assert out["plan"]["accepted"] is False
