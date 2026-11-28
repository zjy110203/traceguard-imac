"""RUN-020 WP3/WP4：故障 → 诊断 → 受控修复 → 沙箱 → 审批 → 晋升 → 回归 → 回滚。

全程真实：TeamFlow 真实故障注入、真实 Chromium 执行、真实 SQLite、真实队列 Worker。

链路：
1. 自然语言编译 + 审批 v1（无故障）；
2. 注入 TF-LOC-001（提交按钮 test_id 变更）→ 正式 Run FAILED；
3. AI 诊断（真实证据）→ 修复计划（候选从**真实 DOM 产物**提取，不是猜）；
4. PatchContract 校验 → 沙箱真实回放 PASSED → 人工审批 → 晋升 v2；
5. 回归验证 PASSED → 回滚 v1。
"""

from __future__ import annotations

import threading
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from traceguard_core.config import reset_settings_cache
from traceguard_persistence import Database, set_database


def _in_thread(fn: Any, *args: Any, **kwargs: Any) -> Any:
    box: dict[str, Any] = {}

    def runner() -> None:
        try:
            box["result"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc
        finally:
            # 浏览器在线程本地：线程结束前必须关闭，否则 Chromium 子进程泄漏会拖垮后续测试。
            try:
                from traceguard_execution.browser.manager import close_current_thread_browser

                close_current_thread_browser()
            except Exception:  # noqa: BLE001
                pass

    thread = threading.Thread(target=runner, name="run020-repair-executor")
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["result"]


def _fault(base: str, fault_id: str, *, clear: bool = False) -> None:
    path = "clear" if clear else "activate"
    payload = None if clear else {"sticky": True}
    resp = httpx.post(f"{base}/api/faults/{fault_id}/{path}", json=payload, timeout=10)
    assert resp.status_code == 200, resp.text


@pytest.fixture()
def loop(teamflow_server, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TG_AUTH_ENABLED", "false")
    monkeypatch.setenv("TG_LLM_PROVIDER", "")
    monkeypatch.setenv("TG_TEAMFLOW_BASE_URL", teamflow_server)
    monkeypatch.setenv("TG_DATABASE_URL", f"sqlite:///{tmp_path / 'repair.db'}")
    monkeypatch.setenv("TG_INLINE_WORKER", "false")
    reset_settings_cache()
    from traceguard_api.main import create_app
    from traceguard_api.runtime import reset_runtime
    from traceguard_api.services import get_services, reset_services

    reset_runtime()
    reset_services()
    set_database(Database(f"sqlite:///{tmp_path / 'repair.db'}"))
    app = create_app()
    with TestClient(app) as client:
        yield client, get_services(), teamflow_server
    _fault(teamflow_server, "TF-LOC-001", clear=True)
    reset_runtime()
    reset_services()
    reset_settings_cache()


def _approve_case(
    client: TestClient,
    services: Any,
    intent_id: str,
    testcase_id: str,
    version: int,
    workspace_id: str,
) -> dict[str, Any]:
    version_doc = client.get(f"/api/v1/testcases/{testcase_id}/versions/{version}").json()
    bindings: dict[str, dict[str, str]] = {}
    for assertion in version_doc["assertions"]:
        oracle = client.post(
            "/api/v1/oracles",
            json={
                "assertion_id": assertion["assertion_id"],
                "expected_behavior": assertion["description"],
                "requirement_ref": intent_id,
                "evaluation_rule": {"kind": assertion["kind"], "expected": assertion["expected"]},
                "approved": True,
                "approved_by": "human:qa",
                "approval_note": "RUN-020 修复链路",
            },
        )
        assert oracle.status_code == 201, oracle.text
        bindings[assertion["assertion_id"]] = {"oracle_id": oracle.json()["oracle_id"]}
    r = client.post(
        f"/api/v1/testcases/{testcase_id}/versions/{version}/oracle-bindings",
        json={"bindings": bindings, "actor": "human:qa"},
    )
    assert r.status_code == 200, r.text
    replay = _in_thread(
        services.stability.start,
        testcase_id,
        version,
        repeats=3,
        sync=True,
        execute_fn=services.rt.execute_run,
        requested_by="human:qa",
    )
    assert replay["conclusion"] == "STABLE_PASS", replay
    approved = services.rt.catalog.review_testcase(
        testcase_id, version, "APPROVED", "human:qa", note="RUN-020 repair loop"
    )
    assert approved["review_status"] == "APPROVED"
    return version_doc


def test_fault_diagnose_repair_promote_regress_rollback(loop) -> None:  # type: ignore[no-untyped-def]
    client, services, teamflow = loop
    rt = services.rt

    # 1) 无故障编译 + 审批 v1
    r = client.post(
        "/api/v1/intents",
        json={"title": "创建项目", "description": "用户可以创建项目。", "owner": "qa-team"},
    )
    assert r.status_code == 201, r.text
    intent_id = r.json()["intent_id"]
    r = client.post(f"/api/v1/intents/{intent_id}/compile", json={"verify": True})
    assert r.status_code == 201, r.text
    testcase_id = r.json()["testcase"]["testcase_id"]
    version = int(r.json()["testcase"]["version"])
    version_doc = _approve_case(
        client,
        services,
        intent_id,
        testcase_id,
        version,
        r.json()["testcase"].get("workspace_id", "default"),
    )
    workspace_id = version_doc.get("workspace_id", "default")
    click_step = next(s for s in version_doc["steps"] if s["action"] == "click")
    assert click_step["target"]["value"] == "create-submit"

    # 2) 注入定位器故障 → 正式 Run 必须 FAILED
    _fault(teamflow, "TF-LOC-001")
    task = rt.tasks.create_task(
        testcase_id,
        "run020-repair-failing",
        testcase_version_id=f"{testcase_id}@{version}",
        mode="playwright",
        workspace_id=workspace_id,
    )
    run = rt.tasks.create_run(task["task_id"], f"{testcase_id}@{version}")
    outcome = _in_thread(rt.execute_run, run["run_id"])
    # 定位器超时会让执行器中止该 Run（execution=FAILED），verdict 未评估；
    # 这正是修复来源允许的失败类型。
    assert outcome["execution_status"] == "FAILED", outcome
    assert "Locator" in str(outcome["report"].get("error") or ""), outcome["report"].get("error")
    assert outcome["test_verdict"] == "NOT_EVALUATED", outcome

    # 3) 真实证据诊断（多根因裁决层必须产出簇与主因）
    diagnosis = services.diagnosis.diagnose(run["run_id"])
    multifault = diagnosis["multifault"]
    assert multifault["clusters"], "必须基于真实证据成簇"
    assert multifault["primary_cause"], "有证据时必须给出主因或显式弃权"
    assert {"API", "LOCATOR"} & {c["mechanism"] for c in multifault["causes"]}, multifault["causes"]

    # 4) 修复计划：候选来自真实 DOM 产物
    plan = services.repair.patch_plan(
        testcase_id=testcase_id,
        base_version=version,
        step_id=click_step["step_id"],
        run_id=run["run_id"],
        diagnosis_id=diagnosis["diagnosis_id"],
        create_proposal=True,
    )
    assert plan["plan"]["accepted"] is True, plan
    assert plan["candidate_source"] == "run_dom", plan
    assert plan["plan"]["chosen"]["value"] == "create-submit-v2", plan["plan"]
    proposal = plan["proposal"]
    assert proposal and proposal["status"] == "VALIDATED", proposal
    proposal_id = proposal["proposal_id"]

    # 5) 契约校验 → 沙箱真实回放 → 审批 → 晋升
    validated = services.repair.validate(proposal_id)
    assert validated["status"] == "VALIDATED", validated
    rt.start_inline_worker()
    try:
        sandbox = services.repair.sandbox_run(proposal_id)
    finally:
        rt.stop_inline_worker()
    assert sandbox["sandbox_status"] == "PASSED", sandbox
    assert sandbox["sandbox_verdict"] == "PASSED", sandbox

    services.repair.submit_for_approval(proposal_id)
    approved = services.repair.approve(proposal_id, "human:qa", "RUN-020 修复审批")
    assert approved["status"] == "APPROVED", approved
    promoted = services.repair.promote(proposal_id, idempotency_key=f"run020-promote:{proposal_id}")
    assert promoted["status"] == "PROMOTED", promoted
    promoted_version = int(promoted["promoted_version"])
    assert promoted_version == version + 1

    new_doc = client.get(f"/api/v1/testcases/{testcase_id}/versions/{promoted_version}").json()
    new_click = next(s for s in new_doc["steps"] if s["action"] == "click")
    assert new_click["target"]["value"] == "create-submit-v2"
    assert new_doc["review_status"] == "APPROVED"

    # 6) 回归验证（真实 Run，故障仍激活也应为 PASSED）
    rt.start_inline_worker()
    try:
        regression = services.repair.regression_run(proposal_id, timeout_s=120.0)
    finally:
        rt.stop_inline_worker()
    assert regression["regression_status"] == "PASSED", regression

    # 7) 回滚：保留历史、不删除新版本
    rolled = services.repair.rollback(
        proposal_id,
        "human:qa",
        "RUN-020 验证回滚",
        idempotency_key=f"run020-rollback:{proposal_id}",
    )
    assert rolled["status"] == "ROLLED_BACK", rolled
    restored = rt.catalog.get_version(testcase_id, version)
    assert restored is not None
    restored_click = next(s for s in restored["steps"] if s["action"] == "click")
    assert restored_click["target"]["value"] == "create-submit"
    assert rt.catalog.get_version(testcase_id, promoted_version) is not None
