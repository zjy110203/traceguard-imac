"""RUN-020 WP6：创建项目链路（会话 + 业务状态断言）的完整闭环。

与登录链路互补：这条链路包含
- 表单填写与提交后的页面跳转（banner 在新页面渲染）；
- 业务状态断言（独立查询 /api/state/projects，count >= 1）；
- 组合断言下的稳定性回放与审批。
"""

from __future__ import annotations

import threading
from typing import Any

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

    thread = threading.Thread(target=runner, name="run020-create-executor")
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["result"]


@pytest.fixture()
def loop(teamflow_server, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TG_AUTH_ENABLED", "false")
    monkeypatch.setenv("TG_LLM_PROVIDER", "")
    monkeypatch.setenv("TG_TEAMFLOW_BASE_URL", teamflow_server)
    monkeypatch.setenv("TG_DATABASE_URL", f"sqlite:///{tmp_path / 'create.db'}")
    monkeypatch.setenv("TG_INLINE_WORKER", "false")
    reset_settings_cache()
    from traceguard_api.main import create_app
    from traceguard_api.runtime import reset_runtime
    from traceguard_api.services import get_services, reset_services

    reset_runtime()
    reset_services()
    set_database(Database(f"sqlite:///{tmp_path / 'create.db'}"))
    app = create_app()
    with TestClient(app) as client:
        yield client, get_services()
    reset_runtime()
    reset_services()
    reset_settings_cache()


def test_create_project_business_assertion_loop(loop) -> None:  # type: ignore[no-untyped-def]
    client, services = loop
    rt = services.rt

    r = client.post(
        "/api/v1/intents",
        json={"title": "创建项目", "description": "用户可以创建项目。", "owner": "qa-team"},
    )
    assert r.status_code == 201, r.text
    intent_id = r.json()["intent_id"]

    r = client.post(f"/api/v1/intents/{intent_id}/compile", json={"verify": True})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["executable"] == "true", body
    assert body["testcase"]["review_status"] == "PENDING"
    assert any(a["evaluation_rule"]["kind"] == "business_state" for a in body["oracle_candidates"])

    testcase_id = body["testcase"]["testcase_id"]
    version = int(body["testcase"]["version"])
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
                "approval_note": "RUN-020 创建链路审批",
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
        execute_fn=rt.execute_run,
        requested_by="human:qa",
    )
    assert replay["conclusion"] == "STABLE_PASS", replay
    assert all(rec["test_verdict"] == "PASSED" for rec in replay["records"]), replay["records"]

    approved = rt.catalog.review_testcase(
        testcase_id, version, "APPROVED", "human:qa", note="RUN-020 创建链路"
    )
    assert approved["review_status"] == "APPROVED"

    task = rt.tasks.create_task(
        testcase_id,
        "run020-e2e-create",
        testcase_version_id=f"{testcase_id}@{version}",
        mode="playwright",
        workspace_id=version_doc.get("workspace_id", "default"),
    )
    run = rt.tasks.create_run(task["task_id"], f"{testcase_id}@{version}")
    outcome = _in_thread(rt.execute_run, run["run_id"])
    assert outcome["execution_status"] == "COMPLETED", outcome
    assert outcome["test_verdict"] == "PASSED", outcome
    # 业务状态断言必须有独立状态查询证据
    evidence = rt.evidence.list(run_id=run["run_id"], limit=200)
    assert any("state_query" in str(e.source_ref) for e in evidence), "缺少独立状态查询证据"
