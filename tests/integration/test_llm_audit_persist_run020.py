"""RUN-020 WP1-T5：LLM 调用审计落库（v15）+ 迁移幂等 + 查询聚合。"""

from __future__ import annotations

import pytest
from sqlalchemy import inspect, text
from traceguard_agents.ai.audit import CallAudit, CallAuditRecord
from traceguard_agents.ai.provenance import Provenance
from traceguard_persistence import Database
from traceguard_persistence.db import MIGRATIONS


@pytest.fixture()
def database(tmp_path):  # type: ignore[no-untyped-def]
    db = Database(f"sqlite:///{tmp_path / 'llm-audit.db'}")
    db.create_schema()
    return db


def _record(call_id: str, *, status: str = "ok", provenance: str = "REAL_PROVIDER"):
    return CallAuditRecord(
        call_id=call_id,
        ts="2026-11-28T00:00:00+00:00",
        trace_id="t1",
        workspace_id="default",
        provider="deepseek",
        provenance=provenance,
        model="deepseek-flash",
        agent="compiler",
        task_kind="compile_advice",
        task_id="task_1",
        run_id="run_1",
        prompt_version="compile@v1",
        schema_id="compile_advice",
        input_tokens=100,
        output_tokens=50,
        latency_ms=120,
        request_status=status,
        error_kind="" if status == "ok" else status.split(":", 1)[-1],
        retry_count=0,
        estimated_cost_usd=0.0001,
        cost_is_estimated=True,
        request_fingerprint="f" * 32,
        validation_status="ok",
        output_sha256="a" * 32,
        output_chars=42,
    )


def test_migration_v15_and_v16_are_registered() -> None:
    versions = {v for v, _n, _m in MIGRATIONS}
    assert 15 in versions
    assert 16 in versions


def test_v15_table_shape_and_idempotent_migration(database: Database) -> None:
    tables = set(inspect(database.engine).get_table_names())
    assert "tg_llm_call" in tables
    assert "tg_bench_sample" in tables
    columns = {c["name"] for c in inspect(database.engine).get_columns("tg_llm_call")}
    for required in (
        "call_id",
        "provenance",
        "request_fingerprint",
        "validation_status",
        "estimated_cost_usd",
        "fallback_reason",
    ):
        assert required in columns
    # 重复启动：不重复应用迁移
    with database.session() as s:
        before = s.execute(text("SELECT COUNT(*) FROM tg_schema_migration")).scalar()
    database.create_schema()
    with database.session() as s:
        after = s.execute(text("SELECT COUNT(*) FROM tg_schema_migration")).scalar()
    assert before == after


def test_db_audit_writes_three_calls(database: Database) -> None:
    from traceguard_agents.ai.audit import DbAuditSink

    audit = CallAudit(sinks=[DbAuditSink(database)], required_sinks=("db",))
    for i in range(3):
        audit.record(_record(f"call_{i}"))
    with database.session() as s:
        rows = s.execute(
            text("SELECT call_id, provenance, input_tokens FROM tg_llm_call ORDER BY call_id")
        ).all()
    assert len(rows) == 3
    assert rows[0][0] == "call_0"
    assert rows[0][1] == "REAL_PROVIDER"
    assert rows[0][2] == 100


def test_db_audit_failure_is_visible(database: Database) -> None:
    from traceguard_agents.gateway.llm_gateway import LLMError

    class Broken:
        name = "db"

        class _Engine:
            def begin(self):
                raise RuntimeError("db down")

        engine = _Engine()

    from traceguard_agents.ai.audit import DbAuditSink

    sink = DbAuditSink(Broken())
    audit = CallAudit(sinks=[sink], required_sinks=("db",))
    with pytest.raises(LLMError) as exc:
        audit.record(_record("call_x"))
    assert exc.value.kind == "audit_failed"


def test_summary_separates_provenance_and_reports_rates() -> None:
    sink_records = [
        _record("a"),
        _record("b", status="error:timeout"),
        _record("c", provenance=Provenance.FAKE.value),
    ]
    summary = CallAudit().summarize(sink_records)
    assert summary["calls"] == 3
    assert summary["errors"] == 1
    assert summary["provenance_breakdown"]["REAL_PROVIDER"] == 2
    assert summary["provenance_breakdown"]["FAKE_PROVIDER"] == 1
    assert summary["release_eligible_calls"] == 2
    assert summary["error_rate"] == 0.3333


def test_bench_sample_unique_key_blocks_duplicate(database: Database) -> None:
    sql = (
        "INSERT INTO tg_bench_sample (sample_id, experiment_id, suite, case_id, "
        "repeat_index, arm) VALUES (:sid, 'exp1', 'compiler', 'case1', 0, 'rule')"
    )
    with database.session() as s:
        s.execute(text(sql), {"sid": "s1"})
    with pytest.raises(Exception):  # noqa: B017 - 唯一约束冲突，方言不同异常类型不同
        with database.session() as s:
            s.execute(text(sql), {"sid": "s2"})
