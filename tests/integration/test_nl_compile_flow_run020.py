"""RUN-020 WP2-T7：自然语言编译 API（draft / compile / questions）与人工门禁。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from traceguard_core.config import reset_settings_cache
from traceguard_persistence import Database, set_database


@pytest.fixture()
def client(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TG_AUTH_ENABLED", "false")
    monkeypatch.setenv("TG_LLM_PROVIDER", "")
    monkeypatch.setenv("TG_DATABASE_URL", f"sqlite:///{tmp_path / 'nl.db'}")
    monkeypatch.setenv("TG_INLINE_WORKER", "false")
    reset_settings_cache()
    from traceguard_api.main import create_app
    from traceguard_api.runtime import reset_runtime
    from traceguard_api.services import reset_services

    reset_runtime()
    reset_services()
    db = Database(f"sqlite:///{tmp_path / 'nl.db'}")
    set_database(db)
    app = create_app()
    with TestClient(app) as c:
        yield c
    reset_runtime()
    reset_services()
    reset_settings_cache()


def _intent(client: TestClient, description: str, title: str = "自然语言需求") -> str:
    r = client.post(
        "/api/v1/intents",
        json={"title": title, "description": description, "owner": "qa-team"},
    )
    assert r.status_code == 201, r.text
    return r.json()["intent_id"]


def test_compile_draft_returns_analysis_without_creating_testcase(client: TestClient) -> None:
    intent_id = _intent(client, "用户登录成功。")
    r = client.post(f"/api/v1/intents/{intent_id}/compile-draft", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["requirement"]["scenario"] == "login_success"
    assert body["blocking"] is False
    assert body["provenance"] == "RULE_PROVIDER"
    assert body["steps"], "必须有可执行步骤"
    assert body["assertions"], "必须有断言"
    assert body["candidate"] is not None
    assert body["candidate"]["review_status"] == "DRAFT"
    assert all(a["oracle_id"] is None for a in body["assertions"])
    # draft 不落用例
    listing = client.get("/api/v1/testcases").json()
    assert all(item["intent_ref"] != intent_id for item in listing)


def test_compile_without_verify_keeps_candidate_in_draft(client: TestClient) -> None:
    intent_id = _intent(client, "用户登录成功。")
    r = client.post(f"/api/v1/intents/{intent_id}/compile", json={"verify": False})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "COMPILED_UNVERIFIED"
    assert body["executable"] == "NOT_RUN"
    assert body["testcase"]["review_status"] == "DRAFT"
    tc = client.get(f"/api/v1/testcases/{body['testcase']['testcase_id']}").json()
    assert tc["review_status"] == "DRAFT"
    version = client.get(
        f"/api/v1/testcases/{body['testcase']['testcase_id']}"
        f"/versions/{body['testcase']['version']}"
    ).json()
    assert version["source_origin"] == "compiler_flow"
    assert version["source_ref"].startswith("nlcompile:")
    assert any("PREFLIGHT_SKIPPED" == w.split(":")[0] for w in body["warnings"])


def test_compile_blocked_by_ambiguity_returns_409_with_questions(client: TestClient) -> None:
    intent_id = _intent(client, "未登录用户不能访问管理页面。")
    r = client.post(f"/api/v1/intents/{intent_id}/compile", json={"verify": False})
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "COMPILE_BLOCKED_BY_AMBIGUITY"
    codes = {q["code"] for q in detail["questions"]["questions"]}
    assert "REQUIREMENT_CONFLICTS_WITH_APP" in codes
    assert detail["questions"]["blocking"] is True
    # 阻断时不创建用例
    listing = client.get("/api/v1/testcases").json()
    assert all(item["intent_ref"] != intent_id for item in listing)


def test_compile_questions_endpoint_exposes_latest_state(client: TestClient) -> None:
    intent_id = _intent(client, "搜索结果应该与关键词匹配。")
    client.post(f"/api/v1/intents/{intent_id}/compile-draft", json={})
    r = client.get(f"/api/v1/intents/{intent_id}/compile-questions")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["blocking"] is True
    assert body["questions"]["blocking_codes"]


def test_answers_can_resolve_missing_expected_result(client: TestClient) -> None:
    intent_id = _intent(client, "打开项目列表")
    blocked = client.post(f"/api/v1/intents/{intent_id}/compile", json={"verify": False})
    assert blocked.status_code == 409
    r = client.post(
        f"/api/v1/intents/{intent_id}/compile",
        json={
            "verify": False,
            "answers": {"MISSING_EXPECTED_RESULT": "项目列表"},
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "COMPILED_UNVERIFIED"


def test_mark_candidate_pending_rejects_unverified() -> None:
    from traceguard_core.errors import AppError
    from traceguard_persistence import Database
    from traceguard_persistence.catalog import CatalogService

    db = Database("sqlite:///:memory:")
    db.create_schema()
    catalog = CatalogService(db)
    payload = {
        "testcase_id": "tcase_nl_preflight",
        "version": 1,
        "steps": [{"step_id": "s1", "action": "navigate", "value": "/login"}],
        "assertions": [
            {
                "assertion_id": "a1",
                "description": "x",
                "kind": "ui",
                "expected": {"test_id": "login-message"},
            }
        ],
        "compile_source": "compiler",
        "created_at": "2026-11-28T00:00:00+00:00",
    }
    created = catalog.create_trusted_candidate(
        payload, source="compiler", source_ref="nlcompile:intent_x", review_status="DRAFT"
    )
    with pytest.raises(AppError) as exc:
        catalog.mark_candidate_pending(
            created["testcase_id"], created["version"], verification={"executable": "false"}
        )
    assert exc.value.message.startswith("CANDIDATE_NOT_EXECUTABLE")
    ok = catalog.mark_candidate_pending(
        created["testcase_id"],
        created["version"],
        verification={"executable": "true", "runs": [{"run_id": "run_1"}]},
    )
    assert ok["review_status"] == "PENDING"
    again = catalog.mark_candidate_pending(
        created["testcase_id"], created["version"], verification={"executable": "true"}
    )
    assert again.get("idempotent") is True
