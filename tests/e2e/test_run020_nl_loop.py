"""RUN-020 WP6：自然语言 → 编译（真实回放 ×2）→ Oracle 绑定 → 稳定回放 ×3 → 审批 → 正式 Run。

全程真实浏览器与真实数据库，不使用 Mock：
- 编译候选必须先通过 2 次沙箱回放才进入审核队列；
- Oracle 必须显式审批后绑定；
- 审批前必须有 STABLE_PASS 稳定性回放；
- 正式 Run 的 verdict 由 Oracle 判定，不由测试代码断言"看起来对"。
"""

from __future__ import annotations

import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient
from traceguard_core.config import reset_settings_cache
from traceguard_persistence import Database, set_database


@pytest.fixture()
def loop(teamflow_server, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TG_AUTH_ENABLED", "false")
    monkeypatch.setenv("TG_LLM_PROVIDER", "")
    monkeypatch.setenv("TG_TEAMFLOW_BASE_URL", teamflow_server)
    monkeypatch.setenv("TG_DATABASE_URL", f"sqlite:///{tmp_path / 'loop.db'}")
    monkeypatch.setenv("TG_INLINE_WORKER", "false")
    monkeypatch.setenv("TG_BROWSER_HEADLESS", "true")
    reset_settings_cache()
    from traceguard_api.main import create_app
    from traceguard_api.runtime import reset_runtime
    from traceguard_api.services import get_services, reset_services

    reset_runtime()
    reset_services()
    db = Database(f"sqlite:///{tmp_path / 'loop.db'}")
    set_database(db)
    app = create_app()
    with TestClient(app) as client:
        yield client, get_services()
    reset_runtime()
    reset_services()
    reset_settings_cache()


def _in_thread(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """浏览器执行必须离开主线程。

    Playwright sync API 在主线程会以 greenlet 挂起一个 event loop，
    之后同进程若调用 ``asyncio.run``（TeamFlow 测试就是这么做的）会直接报
    "cannot be called from a running event loop"。生产路径里执行发生在
    API 线程池 / Worker 线程；测试必须模拟同样的线程边界。
    """
    box: dict[str, Any] = {}

    def runner() -> None:
        try:
            box["result"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - 原样抛回主线程
            box["error"] = exc
        finally:
            # 浏览器在线程本地：线程结束前必须关闭，否则 Chromium 子进程泄漏会拖垮后续测试。
            try:
                from traceguard_execution.browser.manager import close_current_thread_browser

                close_current_thread_browser()
            except Exception:  # noqa: BLE001
                pass

    thread = threading.Thread(target=runner, name="run020-e2e-executor")
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["result"]


def test_natural_language_to_promotion(loop) -> None:  # type: ignore[no-untyped-def]
    client, services = loop
    rt = services.rt

    # 1) 需求
    r = client.post(
        "/api/v1/intents",
        json={
            "title": "登录成功",
            "description": "用户登录成功。",
            "owner": "qa-team",
        },
    )
    assert r.status_code == 201, r.text
    intent_id = r.json()["intent_id"]

    # 2) 自然语言编译（真实浏览器回放 ×2）
    r = client.post(f"/api/v1/intents/{intent_id}/compile", json={"verify": True})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "COMPILED"
    assert body["executable"] == "true", body
    assert body["testcase"]["review_status"] == "PENDING"
    testcase_id = body["testcase"]["testcase_id"]
    version = int(body["testcase"]["version"])
    assert len(body["execution"]["runs"]) == 2
    assert all(run["execution_status"] == "COMPLETED" for run in body["execution"]["runs"])

    version_doc = client.get(f"/api/v1/testcases/{testcase_id}/versions/{version}").json()
    assertions = version_doc["assertions"]
    assert assertions, "必须有断言"
    assert all(a["oracle_id"] is None for a in assertions)

    # 3) Oracle 显式创建 + 审批 + 绑定
    bindings: dict[str, dict[str, str]] = {}
    for assertion in assertions:
        oracle = client.post(
            "/api/v1/oracles",
            json={
                "assertion_id": assertion["assertion_id"],
                "expected_behavior": assertion["description"],
                "requirement_ref": intent_id,
                "evaluation_rule": {"kind": assertion["kind"], "expected": assertion["expected"]},
                "approved": True,
                "approved_by": "human:qa",
                "approval_note": "RUN-020 E2E 人工审批",
            },
        )
        assert oracle.status_code == 201, oracle.text
        bindings[assertion["assertion_id"]] = {"oracle_id": oracle.json()["oracle_id"]}
    r = client.post(
        f"/api/v1/testcases/{testcase_id}/versions/{version}/oracle-bindings",
        json={"bindings": bindings, "actor": "human:qa"},
    )
    assert r.status_code == 200, r.text

    # 4) 稳定性回放 ×3（真实浏览器）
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

    # 5) 人工审批（Agent 不能自批）
    approved = rt.catalog.review_testcase(
        testcase_id, version, "APPROVED", "human:qa", note="RUN-020 E2E 审批"
    )
    assert approved["review_status"] == "APPROVED"

    # 6) 正式 Run（由 Oracle 判定 verdict）
    task = rt.tasks.create_task(
        testcase_id,
        "run020-e2e-formal",
        testcase_version_id=f"{testcase_id}@{version}",
        mode="playwright",
        workspace_id=version_doc.get("workspace_id", "default"),
    )
    run = rt.tasks.create_run(task["task_id"], f"{testcase_id}@{version}")
    outcome = _in_thread(rt.execute_run, run["run_id"])
    assert outcome["execution_status"] == "COMPLETED", outcome
    assert outcome["test_verdict"] == "PASSED", outcome
    evidence = rt.evidence.list(run_id=run["run_id"], limit=200)
    assert evidence, "正式 Run 必须产生证据"

    # 7) 编译来源可追溯
    assert version_doc["source_origin"] == "compiler_flow"
    assert version_doc["source_ref"].startswith("nlcompile:")
    preflight = version_doc.get("preflight") or {}
    assert preflight.get("executable") == "true"
