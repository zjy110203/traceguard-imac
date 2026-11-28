"""统一 AI Runtime（WP1-T3/T4/T5/T7）：一次调用的完整生命周期。

```
Request → Policy Check → Provider Selection → Budget Check → LLM Execution
        → Structured Validation → Audit → Result
```

不变量：
- 模型输出是**不可信数据**：必须过 Schema 才是候选；
- 任何失败都返回显式 ``error_kind``，调用方必须回落规则并标记 provenance；
- 降级不伪装：``provenance=RULE_PROVIDER`` + ``fallback_reason``；
- FAKE 永远不是 REAL：``release_eligible=False``；
- 审计 fail-closed：写不进审计就不返回成功。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from traceguard_agents.gateway.llm_gateway import LLMError, ModelRouter, TokenUsageTracker

from .audit import (
    CallAudit,
    CallAuditRecord,
    DbAuditSink,
    JsonlAuditSink,
    MemoryAuditSink,
    fingerprint_of,
    output_digest,
    utc_now,
)
from .budget import BudgetLedger, BudgetPolicy
from .provenance import Provenance
from .providers import (
    CallContext,
    ProviderRegistry,
    build_provider,
    default_registry,
)
from .retry import RetryPolicy
from .schemas import SCHEMAS, schema_for
from .validation import StructuredOutputError, validate_payload

#: 应用侧成本估算（与 TokenUsageTracker 共用同一份牌价；未知模型 → None）。
PRICE_TABLE = TokenUsageTracker.PRICE_TABLE


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    price = PRICE_TABLE.get(model) or PRICE_TABLE.get(model.split(":")[-1])
    if not price or price.get("input") is None:
        return None
    return (input_tokens / 1e6) * float(price["input"]) + (output_tokens / 1e6) * float(
        price["output"]
    )


@dataclass(frozen=True)
class AIPolicy:
    """准入策略：哪些任务允许调用模型、哪些必须真实 Provider。"""

    enabled: bool = True
    allowed_task_kinds: frozenset[str] | None = None
    deny_rule_provider: bool = True  # 结构化生成不允许 RULE Provider 冒充

    def check(self, task_kind: str) -> str:
        if not self.enabled:
            return "AI_DISABLED"
        if self.allowed_task_kinds is not None and task_kind not in self.allowed_task_kinds:
            return f"TASK_KIND_NOT_ALLOWED:{task_kind}"
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "allowed_task_kinds": (
                sorted(self.allowed_task_kinds) if self.allowed_task_kinds else "all"
            ),
            "deny_rule_provider": self.deny_rule_provider,
        }


@dataclass
class AIRequest:
    task_kind: str
    messages: list[dict[str, str]]
    schema_id: str = ""
    model: str = ""
    max_tokens: int = 900
    complexity: str = "normal"
    upgrade_reason: str = ""
    provider_name: str = ""
    agent: str = ""
    task_id: str = ""
    run_id: str = ""
    workspace_id: str = ""
    prompt_version: str = ""
    trace_id: str = ""
    ask_again_on_invalid: bool = True

    def context(self) -> CallContext:
        return CallContext(
            agent=self.agent,
            task_kind=self.task_kind,
            task_id=self.task_id,
            run_id=self.run_id,
            workspace_id=self.workspace_id,
            prompt_version=self.prompt_version,
            trace_id=self.trace_id,
        )


@dataclass
class AIResult:
    ok: bool
    provenance: Provenance
    provider_provenance: Provenance = Provenance.RULE
    payload: dict[str, Any] | None = None
    text: str = ""
    model: str = ""
    provider: str = ""
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float | None = None
    retries: int = 0
    validation_status: str = "not_run"
    error_kind: str = ""
    error_detail: dict[str, Any] = field(default_factory=dict)
    trace_id: str = ""
    call_id: str = ""
    schema_id: str = ""
    fallback_reason: str = ""

    @property
    def release_eligible(self) -> bool:
        return self.ok and self.provenance.release_eligible

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "provenance": self.provenance.value,
            "provider_provenance": self.provider_provenance.value,
            "payload": self.payload,
            "text_chars": len(self.text),
            "model": self.model,
            "provider": self.provider,
            "latency_ms": self.latency_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "retries": self.retries,
            "validation_status": self.validation_status,
            "error_kind": self.error_kind,
            "error_detail": self.error_detail,
            "trace_id": self.trace_id,
            "call_id": self.call_id,
            "schema_id": self.schema_id,
            "fallback_reason": self.fallback_reason,
            "release_eligible": self.release_eligible,
        }


class AIRuntime:
    def __init__(
        self,
        *,
        registry: ProviderRegistry | None = None,
        provider_name: str = "",
        router: ModelRouter | None = None,
        retry: RetryPolicy | None = None,
        budget: BudgetLedger | None = None,
        audit: CallAudit | None = None,
        policy: AIPolicy | None = None,
        prompts: Any | None = None,
    ) -> None:
        self.registry = registry or default_registry()
        self.provider_name = provider_name
        self.router = router or ModelRouter("deepseek-flash", "deepseek-v4-pro")
        self.retry = retry or RetryPolicy()
        self.budget = budget or BudgetLedger()
        self.audit = audit or CallAudit(sinks=[MemoryAuditSink()])
        self.policy = policy or AIPolicy()
        self.prompts = prompts
        self._semaphore = threading.BoundedSemaphore(
            max(1, int(self.budget.policy.max_concurrent_calls))
        )

    # ------------------------------------------------------------------ status
    def available(self) -> bool:
        try:
            self.registry.get(self.provider_name)
            return self.policy.enabled
        except LLMError:
            return False

    def status(self) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for name in self.registry.names():
            items.append(self.registry.health(name))
        return {
            "policy": self.policy.to_dict(),
            "default_provider": self.provider_name or "none",
            "available": self.available(),
            "providers": items,
            "retry": self.retry.to_dict(),
            "budget": self.budget.policy.to_dict(),
            "schemas": sorted(SCHEMAS),
            "note": "FAKE_PROVIDER 仅工程测试；只有 REAL_PROVIDER 可进入发布证据。",
        }

    # ----------------------------------------------------------------- execute
    def execute(self, req: AIRequest) -> AIResult:
        trace_id = req.trace_id or _new_trace_id()
        call_id = f"llmcall_{trace_id}"
        started = time.monotonic()

        def fail(
            kind: str, detail: dict[str, Any] | None = None, *, provider: Any = None
        ) -> AIResult:
            self.audit.note_fallback()
            provenance = getattr(provider, "provenance", Provenance.RULE)
            record = CallAuditRecord(
                call_id=call_id,
                ts=utc_now(),
                trace_id=trace_id,
                workspace_id=req.workspace_id,
                provider=getattr(provider, "name", req.provider_name or "none"),
                provenance=provenance.value,
                model=req.model,
                agent=req.agent,
                task_kind=req.task_kind,
                task_id=req.task_id,
                run_id=req.run_id,
                prompt_version=req.prompt_version,
                schema_id=req.schema_id,
                input_tokens=0,
                output_tokens=0,
                latency_ms=int((time.monotonic() - started) * 1000),
                request_status=f"error:{kind}",
                error_kind=kind,
                retry_count=0,
                estimated_cost_usd=0.0,
                cost_is_estimated=True,
                request_fingerprint=fingerprint_of(req.messages, req.model),
                validation_status="not_run",
            )
            try:
                self.audit.record(record)
            except LLMError:
                pass  # 失败路径已无可再降级；不让审计异常掩盖原始错误
            return AIResult(
                ok=False,
                provenance=Provenance.RULE,
                provider_provenance=provenance,
                model=req.model,
                provider=getattr(provider, "name", ""),
                latency_ms=record.latency_ms,
                error_kind=kind,
                error_detail=detail or {},
                trace_id=trace_id,
                call_id=call_id,
                schema_id=req.schema_id,
                fallback_reason=f"{kind}: {detail.get('message', '') if detail else ''}".strip(),
            )

        # 1) Policy Check
        denied = self.policy.check(req.task_kind)
        if denied:
            self.audit.note_denied()
            return fail("policy_denied", {"message": denied})

        # 2) Provider Selection
        name = req.provider_name or self.provider_name
        try:
            provider = self.registry.get(name)
        except LLMError as exc:
            return fail(exc.kind, {"message": str(exc)})
        if self.policy.deny_rule_provider and provider.provenance is Provenance.RULE:
            return fail(
                "policy_denied",
                {"message": "RULE_PROVIDER 不能用于结构化生成（避免规则冒充 AI）"},
                provider=provider,
            )

        model = req.model or self._route_model(req)

        # 3) Budget Check
        try:
            self.budget.check(req.run_id, requested_tokens=req.max_tokens)
        except LLMError as exc:
            return fail(exc.kind, {"message": str(exc)}, provider=provider)

        # 4) Execution（有界重试 + 结构化校验 + 一次回问）
        attempts = 0
        total_retries = 0
        messages = list(req.messages)
        last_error: LLMError | None = None
        reasked = False
        while True:
            attempts += 1
            try:
                with self._semaphore:
                    response = provider.chat(
                        messages,
                        model=model,
                        max_tokens=req.max_tokens,
                        response_json=bool(req.schema_id),
                        ctx=req.context(),
                    )
            except LLMError as exc:
                last_error = exc
                decision = self.retry.decide(
                    exc.kind, attempt=attempts, retry_after=getattr(exc, "retry_after", None)
                )
                if not decision.retry:
                    break
                total_retries += 1
                if decision.delay_s:
                    time.sleep(min(decision.delay_s, 2.0))
                continue

            self.budget.commit(
                req.run_id,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                cost_usd=estimate_cost(
                    response.model, response.input_tokens, response.output_tokens
                ),
            )
            latency_ms = int((time.monotonic() - started) * 1000)
            cost = estimate_cost(response.model, response.input_tokens, response.output_tokens)

            # 5) Structured Validation
            payload: dict[str, Any] | None = None
            validation_status = "not_run"
            if req.schema_id:
                try:
                    payload = _parse_json_object(response.content)
                    validate_payload(
                        schema_for(req.schema_id),
                        payload,
                        schema_id=req.schema_id,
                        provenance=response.provenance,
                    )
                    validation_status = "ok"
                except StructuredOutputError as exc:
                    validation_status = "invalid"
                    last_error = LLMError("invalid_structured_output", str(exc))
                    if req.ask_again_on_invalid and not reasked:
                        reasked = True
                        messages = [
                            *req.messages,
                            {"role": "assistant", "content": response.content[:2000]},
                            {
                                "role": "user",
                                "content": (
                                    "上一次输出未通过结构校验，请只输出符合 JSON Schema 的对象。"
                                    f"错误：{json.dumps(exc.summary(), ensure_ascii=False)}"
                                ),
                            },
                        ]
                        continue
                    break

            # 6) Audit
            record = CallAuditRecord(
                call_id=call_id,
                ts=utc_now(),
                trace_id=trace_id,
                workspace_id=req.workspace_id,
                provider=provider.name,
                provenance=response.provenance.value,
                model=response.model,
                agent=req.agent,
                task_kind=req.task_kind,
                task_id=req.task_id,
                run_id=req.run_id,
                prompt_version=req.prompt_version,
                schema_id=req.schema_id,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                latency_ms=response.latency_ms or latency_ms,
                request_status="ok",
                error_kind="",
                retry_count=total_retries,
                estimated_cost_usd=cost,
                cost_is_estimated=True,
                request_fingerprint=fingerprint_of(req.messages, model),
                validation_status=validation_status,
                output_sha256=output_digest(response.content)[0],
                output_chars=output_digest(response.content)[1],
            )
            try:
                self.audit.record(record)
            except LLMError as exc:
                return fail("audit_failed", {"message": str(exc)}, provider=provider)

            return AIResult(
                ok=True,
                provenance=response.provenance,
                provider_provenance=response.provenance,
                payload=payload,
                text=response.content,
                model=response.model,
                provider=provider.name,
                latency_ms=record.latency_ms,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                estimated_cost_usd=cost,
                retries=total_retries,
                validation_status=validation_status,
                trace_id=trace_id,
                call_id=call_id,
                schema_id=req.schema_id,
            )

        kind = last_error.kind if last_error else "unknown"
        detail = {"message": str(last_error) if last_error else "no response", "attempts": attempts}
        return fail(kind, detail, provider=provider)

    def _route_model(self, req: AIRequest) -> str:
        if not req.complexity or req.complexity == "normal":
            return self.router.default_model
        model, _reason = self.router.resolve(
            req.task_kind, complexity=req.complexity, reason=req.upgrade_reason
        )
        return model


# ------------------------------------------------------------------- bootstrap


def build_ai_runtime(
    settings: Any,
    *,
    root_dir: str = ".",
    database: Any | None = None,
    tracker: TokenUsageTracker | None = None,
    fake_payloads: dict[str, Any] | None = None,
) -> AIRuntime | None:
    """按配置构建 AI Runtime；未配置真实 Provider 时返回 None（调用方保持规则路径）。

    注意：``TG_LLM_PROVIDER=fake`` 只在非生产环境可构造（FakeProviderAdapter 自带门禁）。
    """
    provider_name = str(getattr(settings, "llm_provider", "") or "").strip().lower()
    if not provider_name:
        return None
    from pathlib import Path

    if tracker is None:
        tracker = TokenUsageTracker(
            path=str(Path(root_dir) / ".traceguard" / "llm_usage.jsonl"),
            daily_budget_usd=float(getattr(settings, "llm_daily_budget_usd", 1.0)),
        )
    try:
        provider = build_provider(settings, tracker=tracker)
    except LLMError:
        return None
    if provider is None:
        return None
    if provider_name == "fake" and fake_payloads:
        provider.payloads.update(fake_payloads)  # type: ignore[attr-defined]

    registry = default_registry()
    registry.register(provider.name, provider)
    daily_cap = float(getattr(settings, "llm_daily_budget_usd", 1.0))
    policy = BudgetPolicy(
        per_call_max_tokens=int(getattr(settings, "llm_per_call_max_tokens", 4000)),
        run_max_tokens=int(getattr(settings, "llm_run_max_tokens", 60_000)),
        run_max_calls=int(getattr(settings, "llm_max_calls_per_run", 24)),
        daily_cost_usd=daily_cap,
        max_concurrent_calls=int(getattr(settings, "llm_max_concurrency", 2)),
    )
    ledger = BudgetLedger(
        policy=policy,
        daily_cost_fn=lambda: _today_cost(tracker),
    )
    sinks: list[Any] = [
        JsonlAuditSink(Path(root_dir) / ".traceguard" / "llm_calls.jsonl"),
    ]
    required: tuple[str, ...] = ()
    if database is not None:
        sinks.append(DbAuditSink(database))
        required = ("jsonl", "db")
    else:
        sinks.append(MemoryAuditSink())
    audit = CallAudit(sinks=sinks, required_sinks=required)
    router = ModelRouter(
        default_model=str(getattr(settings, "llm_default_model", "deepseek-flash")),
        reasoning_model=str(getattr(settings, "llm_reasoning_model", "deepseek-v4-pro")),
    )
    return AIRuntime(
        registry=registry,
        provider_name=provider.name,
        router=router,
        retry=RetryPolicy(
            max_attempts=1 + max(0, int(getattr(settings, "llm_max_retries", 2))),
            timeout_retries=1,
        ),
        budget=ledger,
        audit=audit,
        policy=AIPolicy(enabled=True),
    )


def _today_cost(tracker: TokenUsageTracker) -> float | None:
    usage = tracker.usage_for_date()
    cost = usage.get("estimated_cost_usd")
    return float(cost) if cost is not None else None


def _new_trace_id() -> str:
    import secrets

    return f"{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}{secrets.token_hex(4)}"


def _parse_json_object(content: str) -> dict[str, Any]:
    """严格 JSON 解析（允许 ```json 围栏）；非对象 → invalid。"""
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end <= start:
            raise StructuredOutputError("json", "输出不是 JSON 对象") from None
        try:
            parsed = json.loads(content[start : end + 1])
        except json.JSONDecodeError:
            raise StructuredOutputError("json", "JSON 解析失败") from None
    if not isinstance(parsed, dict):
        raise StructuredOutputError("json", f"顶层不是对象：{type(parsed).__name__}")
    return parsed
