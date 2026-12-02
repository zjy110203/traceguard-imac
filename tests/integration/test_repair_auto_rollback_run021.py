"""RUN-021 WP4：晋升后验证失败的确定性自动回滚闭环。

验证：
- 只有真实 FAILED 终态 Run 才能触发自动回滚；
- CAS + 幂等回执保证重复事件不重复回滚；
- 回滚后验证正式资产恢复到修复前快照（步骤/断言/数据绑定）；
- 回滚自身失败 / CAS 冲突 → 明确进入 NEEDS_MANUAL_ROLLBACK，不伪装成功；
- 人工回滚仍要求具名人类主体（AI 不得借自动回滚扩大权限）。
"""

from __future__ import annotations

import uuid

import pytest
from traceguard_api.runtime import Runtime
from traceguard_api.services.repair_service import RepairService
from traceguard_core.errors import AppError, ErrorCode
from traceguard_persistence import Database


def _payload() -> dict:
    return {
        "testcase_id": "tcase_ar",
        "version": 1,
        "steps": [
            {"step_id": "s1", "action": "navigate", "value": "/projects"},
            {
                "step_id": "s2",
                "action": "click",
                "target": {"strategy": "test_id", "value": "nav-old"},
            },
        ],
        "assertions": [
            {
                "assertion_id": "a1",
                "description": "标题存在",
                "kind": "ui",
                "required": True,
                "expected": {"test_id": "page-title"},
                "oracle_id": "oracle_ar_a1",
            }
        ],
        "run_config": {"base_url": "http://127.0.0.1:8011"},
        "compile_source": "human",
        "created_at": "2026-01-01T00:00:00Z",
    }


@pytest.fixture()
def rt(work_tmp, monkeypatch):  # type: ignore[no-untyped-def]
    base = work_tmp / f"ar-{uuid.uuid4().hex[:8]}"
    base.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TG_ARTIFACT_DIR", str(base / "artifacts"))
    from traceguard_core.config import reset_settings_cache

    reset_settings_cache()
    db = Database(f"sqlite:///{base / 'ar.db'}")
    runtime = Runtime(db)
    runtime.catalog.create_oracle(
        {
            "oracle_id": "oracle_ar_a1",
            "assertion_id": "a1",
            "expected_behavior": "标题必须存在",
            "requirement_ref": "REQ-AR-1",
            "version": 1,
        },
        approved=True,
        approved_by="role:qa-lead",
    )
    runtime.catalog.create_testcase(_payload(), title="ar", review_status="PENDING")
    runtime.catalog.review_testcase("tcase_ar", 1, "APPROVED", reviewer="role:qa-lead")
    yield runtime
    db.dispose()


def _promoted_proposal(rt: Runtime) -> str:
    svc = RepairService(rt)
    prop = svc.propose(
        testcase_id="tcase_ar",
        base_version=1,
        changes=[
            {
                "path": "steps[].target",
                "step_index": 1,
                "value": {"strategy": "test_id", "value": "nav-new"},
            }
        ],
        reason="locator 失效修复",
    )
    pid = prop["proposal_id"]
    doc = svc.get(pid)
    doc["status"] = "APPROVED"
    doc["sandbox_status"] = "PASSED"
    doc["approved_by"] = "role:qa-lead"
    rt.docs.put(
        doc_id=pid,
        kind="repair",
        doc=doc,
        workspace_id=doc["workspace_id"],
        ref_id="tcase_ar",
        status="APPROVED",
    )
    svc.promote(pid, idempotency_key="promote-ar-1")
    return pid


def _stub_run(rt: Runtime, monkeypatch, *, verdict: str, exec_status: str) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(
        rt.tasks,
        "get_run",
        lambda _rid: {
            "run_id": _rid,
            "test_verdict": verdict,
            "execution_status": exec_status,
        },
    )


def test_auto_rollback_success_with_restored_verification(rt: Runtime, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """真实 FAILED 触发 → CAS 回滚 → 版本恢复 → 状态 ROLLED_BACK + 证据链。"""
    pid = _promoted_proposal(rt)
    svc = RepairService(rt)
    promoted = svc.get(pid)["promoted_version"]
    _stub_run(rt, monkeypatch, verdict="FAILED", exec_status="COMPLETED")

    result = svc.auto_rollback(
        pid,
        trigger_run_id="run-failed-1",
        failure_reason="REGRESSION_ASSERTION_FAILED",
        evidence_ids=["evd-1", "evd-2"],
    )
    assert result["status"] == "ROLLED_BACK"
    assert result["auto_rollback_record"]["verified"] is True
    assert result["auto_rollback_record"]["trigger_run_id"] == "run-failed-1"
    assert result["auto_rollback_record"]["actor"] == "system:auto-rollback"
    assert result["rollback_record"]["system_triggered"] is True
    # 正式资产恢复到 base 快照（v1 的 locator）
    restored = rt.catalog.get_version("tcase_ar", result["rollback_record"]["restored_version"])
    assert restored is not None
    assert restored["steps"][1]["target"]["value"] == "nav-old"
    assert rt.catalog.approved_version_number("tcase_ar") > promoted


def test_auto_rollback_idempotent_duplicate_trigger(rt: Runtime, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """重复回滚事件只产生一个回滚版本（幂等回执命中）。"""
    pid = _promoted_proposal(rt)
    svc = RepairService(rt)
    _stub_run(rt, monkeypatch, verdict="FAILED", exec_status="COMPLETED")
    result = svc.auto_rollback(pid, trigger_run_id="run-failed-1", failure_reason="reason-1")
    assert result["status"] == "ROLLED_BACK"
    versions_before = len(rt.catalog.list_versions("tcase_ar"))
    second = svc.auto_rollback(pid, trigger_run_id="run-failed-1", failure_reason="reason-1")
    assert second["status"] == "ROLLED_BACK"
    assert second["auto_rollback_record"]["trigger_run_id"] == "run-failed-1"
    assert len(rt.catalog.list_versions("tcase_ar")) == versions_before


def test_auto_rollback_rejects_non_failed_trigger(rt: Runtime, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """PASSED / 在途 Run 不得触发回滚（防误回滚正式资产）。"""
    pid = _promoted_proposal(rt)
    svc = RepairService(rt)
    for verdict, exec_status in [("PASSED", "COMPLETED"), ("FAILED", "RUNNING")]:
        _stub_run(rt, monkeypatch, verdict=verdict, exec_status=exec_status)
        with pytest.raises(AppError) as exc:
            svc.auto_rollback(pid, trigger_run_id="run-x", failure_reason="not failed")
        assert exc.value.code is ErrorCode.PRECONDITION_FAILED
    assert svc.get(pid)["status"] == "PROMOTED"


def test_auto_rollback_cas_conflict_enters_manual_state(rt: Runtime, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """正式版本已被他人推进：CAS 冲突 → 人工处理状态，不覆盖他人成果。"""
    pid = _promoted_proposal(rt)
    svc = RepairService(rt)
    _stub_run(rt, monkeypatch, verdict="FAILED", exec_status="COMPLETED")
    # 模拟并发推进正式版本：CAS 必然冲突
    monkeypatch.setattr(
        rt.catalog,
        "rollback_version_cas",
        lambda *a, **k: (_ for _ in ()).throw(AppError(ErrorCode.CONFLICT, "CAS conflict")),
    )
    result = svc.auto_rollback(pid, trigger_run_id="run-failed-1", failure_reason="CAS conflict")
    assert result["auto_rollback_manual"]["status"] == "NEEDS_MANUAL_ROLLBACK"
    assert "CAS_CONFLICT" in result["auto_rollback_manual"]["reason"]
    assert result["status"] == "PROMOTED"  # 资产未被本次自动回滚改变


def test_manual_rollback_still_requires_human(rt: Runtime) -> None:  # type: ignore[no-untyped-def]
    """AI / 系统主体不得走人工回滚接口（不扩大 Repair 权限）。"""
    pid = _promoted_proposal(rt)
    svc = RepairService(rt)
    with pytest.raises(AppError) as exc:
        svc.rollback(pid, "agent:gpt-4", "AI 自作主张")
    assert exc.value.code is ErrorCode.AUTHORIZATION_ERROR
