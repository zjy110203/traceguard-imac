"""调用审计（WP1-T5）：每次真实/模拟调用都有权威记录，且 fail-closed。

双写：
- JSONL 镜像（``.traceguard/llm_calls.jsonl``，便于离线取证与导出）；
- DB 表 ``tg_llm_call``（迁移 v15，可按 Run/Agent 查询）。

安全约束：
- 只存 ``request_fingerprint``（SHA-256 前缀），不存 Prompt 原文；
- 不存密钥、不存页面内容、不存模型完整输出（只存长度与摘要哈希）；
- 任一 sink 写失败 → ``LLMError("audit_failed")``（宁可失败也不留无审计的调用）。
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from traceguard_agents.gateway.llm_gateway import LLMError

from .provenance import Provenance


@dataclass
class CallAuditRecord:
    call_id: str
    ts: str
    trace_id: str
    workspace_id: str
    provider: str
    provenance: str
    model: str
    agent: str
    task_kind: str
    task_id: str
    run_id: str
    prompt_version: str
    schema_id: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    request_status: str  # ok / error:<kind>
    error_kind: str
    retry_count: int
    estimated_cost_usd: float | None
    cost_is_estimated: bool
    request_fingerprint: str
    validation_status: str  # ok / invalid / not_run
    output_sha256: str = ""
    output_chars: int = 0
    fallback_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AuditSink(Protocol):
    name: str

    def write(self, record: CallAuditRecord) -> None: ...


class MemoryAuditSink:
    """测试与进程内查询用；不落盘。"""

    name = "memory"

    def __init__(self) -> None:
        self._records: list[CallAuditRecord] = []
        self._lock = threading.RLock()

    def write(self, record: CallAuditRecord) -> None:
        with self._lock:
            self._records.append(record)

    def records(self) -> list[CallAuditRecord]:
        with self._lock:
            return list(self._records)


class JsonlAuditSink:
    name = "jsonl"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def write(self, record: CallAuditRecord) -> None:
        line = json.dumps(record.to_dict(), ensure_ascii=False)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")


class DbAuditSink:
    """写入 ``tg_llm_call``（迁移 v15）。表缺失 → 抛错（由 CallAudit 转 audit_failed）。"""

    name = "db"

    def __init__(self, database: Any) -> None:
        self.database = database

    def write(self, record: CallAuditRecord) -> None:
        from sqlalchemy import text

        payload = record.to_dict()
        cols = ", ".join(payload)
        binds = ", ".join(f":{k}" for k in payload)
        with self.database.engine.begin() as conn:
            conn.execute(text(f"INSERT INTO tg_llm_call ({cols}) VALUES ({binds})"), payload)


@dataclass
class CallAudit:
    """聚合多 sink；任一 sink 失败即 fail-closed。"""

    sinks: list[AuditSink] = field(default_factory=list)
    required_sinks: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self._lock = threading.RLock()
        self._fallback_count = 0
        self._denied_count = 0

    def record(self, record: CallAuditRecord) -> None:
        failures: list[str] = []
        for sink in self.sinks:
            try:
                sink.write(record)
            except Exception as exc:  # noqa: BLE001 - 任一 sink 失败都不可忽略
                failures.append(f"{sink.name}: {type(exc).__name__}")
        if failures and (
            not self.required_sinks
            or any(f.split(":", 1)[0] in self.required_sinks for f in failures)
        ):
            raise LLMError("audit_failed", "AUDIT_WRITE_FAILED: " + ", ".join(failures))

    def note_fallback(self) -> None:
        with self._lock:
            self._fallback_count += 1

    def note_denied(self) -> None:
        with self._lock:
            self._denied_count += 1

    @property
    def fallback_count(self) -> int:
        with self._lock:
            return self._fallback_count

    @property
    def denied_count(self) -> int:
        with self._lock:
            return self._denied_count

    # ------------------------------------------------------------------ summary
    @staticmethod
    def _percentile(values: list[int], pct: float) -> int:
        if not values:
            return 0
        ordered = sorted(values)
        idx = max(0, min(len(ordered) - 1, int(len(ordered) * pct) - 1))
        return ordered[idx]

    def summarize(self, records: list[CallAuditRecord]) -> dict[str, Any]:
        """聚合指标：成本/延迟/错误率/三态分布；FAKE 单独分列，不混入真实能力。"""
        calls = len(records)
        errors = [r for r in records if r.request_status != "ok"]
        invalids = [r for r in records if r.validation_status == "invalid"]
        latencies = [r.latency_ms for r in records if r.latency_ms > 0]
        cost = 0.0
        cost_known = True
        by_provenance: dict[str, int] = defaultdict(int)
        by_agent: dict[str, int] = defaultdict(int)
        by_model: dict[str, int] = defaultdict(int)
        by_error: dict[str, int] = defaultdict(int)
        tokens_in = tokens_out = retries = 0
        for r in records:
            by_provenance[r.provenance] += 1
            by_agent[r.agent or "unknown"] += 1
            by_model[r.model or "unknown"] += 1
            tokens_in += r.input_tokens
            tokens_out += r.output_tokens
            retries += r.retry_count
            if r.error_kind:
                by_error[r.error_kind] += 1
            if r.estimated_cost_usd is None:
                cost_known = False
            else:
                cost += float(r.estimated_cost_usd)
        release_calls = sum(1 for r in records if r.provenance == Provenance.REAL.value)
        return {
            "calls": calls,
            "errors": len(errors),
            "error_rate": round(len(errors) / calls, 4) if calls else None,
            "invalid_outputs": len(invalids),
            "invalid_rate": round(len(invalids) / calls, 4) if calls else None,
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "retries": retries,
            "retry_rate": round(retries / calls, 4) if calls else None,
            "estimated_cost_usd": round(cost, 6) if cost_known else None,
            "cost_is_estimated": True,
            "latency_p50_ms": self._percentile(latencies, 0.5),
            "latency_p95_ms": self._percentile(latencies, 0.95),
            "latency_sample": len(latencies),
            "provenance_breakdown": dict(sorted(by_provenance.items())),
            "by_agent": dict(sorted(by_agent.items())),
            "by_model": dict(sorted(by_model.items())),
            "error_breakdown": dict(sorted(by_error.items())),
            "fallback_count": self._fallback_count,
            "policy_denied": self._denied_count,
            "release_eligible_calls": release_calls,
            "release_note": "只有 REAL_PROVIDER 调用可进入发布证据；FAKE 仅工程验证。",
        }


def fingerprint_of(messages: list[dict[str, str]], model: str) -> str:
    h = hashlib.sha256()
    h.update(str(model).encode())
    for m in messages:
        h.update(str(m.get("role", "")).encode())
        h.update(str(m.get("content", "")).encode())
    return h.hexdigest()[:32]


def output_digest(text: str) -> tuple[str, int]:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:32], len(text)


def utc_now() -> str:
    return datetime.now(UTC).isoformat()
