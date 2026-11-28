"""RUN-020 WP3-T4：真实故障 Run 上的多根因裁决。

两级验证：
1. **真实故障注入**（TF-API-001 + TF-UI-001）→ 诊断文档必须带 `multifault`
   （真实证据成簇、主因可排序、不弃权）；
2. **真实证据 + 双假设**：把两个独立根因（API 5xx / LOCATOR）都指向该 Run 的
   **真实 evidence_id**，裁决层必须同时保留两条并选出产品侧主因 —— 这不是合成证据，
   证据来自刚才那次真实执行。
"""

from __future__ import annotations

import threading
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from traceguard_core.config import reset_settings_cache
from traceguard_core.ids import new_id
from traceguard_evidence.diagnosis.engine import (
    EvidenceRef,
    FailureDomain,
    FailureMechanism,
    Hypothesis,
)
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

    thread = threading.Thread(target=runner, name="run020-diagnosis-executor")
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["result"]


def _fault(base: str, fault_id: str, *, clear: bool = False) -> None:
    path = "clear" if clear else "activate"
    resp = httpx.post(
        f"{base}/api/faults/{fault_id}/{path}",
        json=None if clear else {"sticky": True},
        timeout=10,
    )
    assert resp.status_code == 200, resp.text


@pytest.fixture()
def loop(teamflow_server, tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TG_AUTH_ENABLED", "false")
    monkeypatch.setenv("TG_LLM_PROVIDER", "")
    monkeypatch.setenv("TG_TEAMFLOW_BASE_URL", teamflow_server)
    monkeypatch.setenv("TG_DATABASE_URL", f"sqlite:///{tmp_path / 'multi.db'}")
    monkeypatch.setenv("TG_INLINE_WORKER", "false")
    reset_settings_cache()
    from traceguard_api.main import create_app
    from traceguard_api.runtime import reset_runtime
    from traceguard_api.services import get_services, reset_services

    reset_runtime()
    reset_services()
    set_database(Database(f"sqlite:///{tmp_path / 'multi.db'}"))
    app = create_app()
    with TestClient(app) as client:
        yield client, get_services(), teamflow_server
    for fault_id in ("TF-API-001", "TF-UI-001"):
        _fault(teamflow_server, fault_id, clear=True)
    reset_runtime()
    reset_services()
    reset_settings_cache()


def test_real_fault_run_produces_multifault_analysis(loop) -> None:  # type: ignore[no-untyped-def]
    client, services, teamflow = loop
    rt = services.rt

    r = client.post(
        "/api/v1/intents",
        json={"title": "创建项目", "description": "用户可以创建项目。", "owner": "qa-team"},
    )
    assert r.status_code == 201, r.text
    intent_id = r.json()["intent_id"]
    r = client.post(f"/api/v1/intents/{intent_id}/compile", json={"verify": False})
    assert r.status_code == 201, r.text
    testcase_id = r.json()["testcase"]["testcase_id"]
    version = int(r.json()["testcase"]["version"])
    version_doc = client.get(f"/api/v1/testcases/{testcase_id}/versions/{version}").json()
    workspace_id = version_doc.get("workspace_id", "default")

    # Oracle 绑定（沙箱执行允许 PENDING/DRAFT compiler_flow 候选）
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
                "approval_note": "RUN-020 多根因场景",
            },
        )
        assert oracle.status_code == 201, oracle.text
        bindings[assertion["assertion_id"]] = {"oracle_id": oracle.json()["oracle_id"]}
    r = client.post(
        f"/api/v1/testcases/{testcase_id}/versions/{version}/oracle-bindings",
        json={"bindings": bindings, "actor": "human:qa"},
    )
    assert r.status_code == 200, r.text

    # 双故障：接口 5xx + UI 反馈缺失
    _fault(teamflow, "TF-API-001")
    _fault(teamflow, "TF-UI-001")

    task = rt.tasks.create_task(
        testcase_id,
        "run020-multifault",
        testcase_version_id=f"{testcase_id}@{version}",
        mode="sandbox",
        workspace_id=workspace_id,
    )
    run = rt.tasks.create_run(task["task_id"], f"{testcase_id}@{version}")
    outcome = _in_thread(rt.execute_run, run["run_id"])
    assert outcome["execution_status"] == "COMPLETED", outcome
    assert outcome["test_verdict"] == "FAILED", outcome

    diagnosis = services.diagnosis.diagnose(run["run_id"])
    multifault = diagnosis["multifault"]
    assert multifault["clusters"], "真实证据必须成簇"
    mechanisms = {c["mechanism"] for c in multifault["causes"]}
    assert "API" in mechanisms, multifault["causes"]
    assert multifault["abstained"] is False, multifault
    assert multifault["abstain_reason"] == "", multifault
    assert diagnosis["abstain_reason"] == multifault["abstain_reason"]

    # ---- 真实证据 + 双假设：多根因并存、主因可排序
    evidence = rt.evidence.list(run_id=run["run_id"], limit=500)
    network_ids = [
        e.evidence_id
        for e in evidence
        if e.source_type == "network"
        and any(
            int(entry.get("status") or 0) >= 500
            for entry in ((e.content or {}).get("signals") or {}).get("http_errors") or []
        )
    ]
    browser_ids = [e.evidence_id for e in evidence if e.source_type == "browser"]
    assert network_ids, "必须捕获到真实 5xx 证据"
    assert browser_ids, "必须捕获到真实 DOM 证据"

    api_hyp = Hypothesis(
        hypothesis_id=new_id("hyp"),
        description="创建接口返回 5xx",
        failure_domain=FailureDomain.PRODUCT,
        failure_mechanism=FailureMechanism.API,
        supporting=[EvidenceRef(network_ids[0], "TRUSTED", True)],
    )
    locator_hyp = Hypothesis(
        hypothesis_id=new_id("hyp"),
        description="提交按钮定位器失效",
        failure_domain=FailureDomain.TEST_ASSET,
        failure_mechanism=FailureMechanism.LOCATOR,
        supporting=[EvidenceRef(browser_ids[0], "TRUSTED", True)],
    )
    report = services.diagnosis._multifault_block([api_hyp, locator_hyp], evidence)
    assert len(report["causes"]) == 2, report["causes"]
    assert report["primary_cause"] == api_hyp.hypothesis_id, report
    assert report["secondary_causes"] == [locator_hyp.hypothesis_id], report
    assert not report["conflicts"], report["conflicts"]
    for cause in report["causes"]:
        assert cause["independent_support"] == 1, cause
