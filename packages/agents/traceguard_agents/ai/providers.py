"""Provider 适配器（WP1-T1/T2）：协议 + 三种互斥实现。

- ``DeepSeekAdapter``：真实外部模型（provenance=REAL_PROVIDER）；
- ``FakeProviderAdapter``：工程测试（provenance=FAKE_PROVIDER，生产环境拒绝实例化）；
- ``RuleProviderAdapter``：确定性规则（provenance=RULE_PROVIDER，不产生自由文本）。

调用方只依赖 ``ProviderAdapter`` 协议，不关心具体厂商；新增 Provider 不需要改业务代码。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from traceguard_agents.gateway.llm_gateway import DeepSeekProvider, LLMError

from .provenance import Provenance

#: Fake Provider 允许运行的环境（生产/预发一律拒绝）。
FAKE_ALLOWED_ENVIRONMENTS = frozenset({"", "test", "dev", "development", "local", "ci"})
FAKE_ENV_FLAG = "TG_LLM_FAKE"
ENV_KEY = "TG_ENVIRONMENT"


@dataclass
class CallContext:
    """一次调用的可审计上下文（不含任何密钥或页面正文）。"""

    agent: str = ""
    task_kind: str = ""
    task_id: str = ""
    run_id: str = ""
    workspace_id: str = ""
    prompt_version: str = ""
    trace_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "task_kind": self.task_kind,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "workspace_id": self.workspace_id,
            "prompt_version": self.prompt_version,
            "trace_id": self.trace_id,
        }


@dataclass
class ProviderResponse:
    content: str
    model: str
    provider: str
    provenance: Provenance
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    latency_ms: int = 0
    retries: int = 0
    finish_reason: str = ""
    raw_usage: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "model": self.model,
            "provider": self.provider,
            "provenance": self.provenance.value,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "latency_ms": self.latency_ms,
            "retries": self.retries,
            "finish_reason": self.finish_reason,
        }


@runtime_checkable
class ProviderAdapter(Protocol):
    name: str
    provenance: Provenance

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        max_tokens: int = 1024,
        response_json: bool = False,
        ctx: CallContext | None = None,
    ) -> ProviderResponse: ...

    def health(self) -> dict[str, Any]: ...

    def capabilities(self) -> dict[str, Any]: ...


# --------------------------------------------------------------------- deepseek


class DeepSeekAdapter:
    """真实 DeepSeek Provider 的适配层。

    重试由 ``AIRuntime`` 统一管理（``managed_retries=True`` 时内部 max_retries=0），
    避免两层各重试一次把故障放大成 4 倍调用。
    """

    name = "deepseek"
    provenance = Provenance.REAL

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.deepseek.com",
        timeout_s: float = 60.0,
        max_retries: int = 0,
        tracker: Any | None = None,
    ) -> None:
        if not api_key:
            raise LLMError("not_configured", "DEEPSEEK_API_KEY 未配置")
        self._provider = DeepSeekProvider(
            api_key=api_key,
            base_url=base_url,
            timeout_s=timeout_s,
            max_retries=max_retries,
            tracker=tracker,
        )

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        max_tokens: int = 1024,
        response_json: bool = False,
        ctx: CallContext | None = None,
    ) -> ProviderResponse:
        c = ctx or CallContext()
        result = self._provider.chat(
            messages,
            model=model,
            agent=c.agent,
            task_id=c.task_id,
            run_id=c.run_id,
            prompt_version=c.prompt_version,
            max_tokens=max_tokens,
            response_json=response_json,
        )
        usage = result.get("usage") or {}
        return ProviderResponse(
            content=str(result.get("content") or ""),
            model=str(result.get("model") or model),
            provider=self.name,
            provenance=self.provenance,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
            latency_ms=int(result.get("latency_ms") or 0),
            retries=int(result.get("retries") or 0),
            finish_reason=str(result.get("finish_reason") or ""),
            raw_usage=usage,
        )

    def health(self) -> dict[str, Any]:
        try:
            models = self._provider.list_models()
            return {
                "provider": self.name,
                "provenance": self.provenance.value,
                "ok": True,
                "models": [m.get("id") for m in models],
            }
        except LLMError as exc:
            return {
                "provider": self.name,
                "provenance": self.provenance.value,
                "ok": False,
                "error_kind": exc.kind,
                "error": str(exc)[:200],
            }

    def capabilities(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "provenance": self.provenance.value,
            "json_mode": True,
            "tool_calling": False,
            "streaming": False,
            "max_context_tokens": 64_000,
        }

    def close(self) -> None:
        self._provider.close()


# ------------------------------------------------------------------------- fake


class FakeProviderAdapter:
    """确定性 Fake Provider：只用于工程测试与离线评测。

    安全门禁（缺一不可）：
    1. ``TG_LLM_FAKE=1``；
    2. ``TG_ENVIRONMENT`` ∈ {test, dev, development, local, ci, ""}；
    3. 显式构造（不会被 ``build_provider`` 在生产配置下选中）。
    """

    name = "fake"
    provenance = Provenance.FAKE

    def __init__(
        self,
        payloads: dict[str, Any] | None = None,
        *,
        responder: Any | None = None,
        error: Exception | None = None,
        latency_ms: int = 5,
    ) -> None:
        self._assert_environment()
        self.payloads = dict(payloads or {})
        self.responder = responder
        self.error = error
        self.latency_ms = latency_ms
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    @staticmethod
    def _assert_environment() -> None:
        env = os.environ.get(ENV_KEY, "").strip().lower()
        flag = os.environ.get(FAKE_ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}
        if env not in FAKE_ALLOWED_ENVIRONMENTS:
            raise LLMError(
                "rejected",
                f"FAKE_PROVIDER_FORBIDDEN_IN_ENVIRONMENT: {env or '<unset>'}",
            )
        if not flag:
            raise LLMError("rejected", f"FAKE_PROVIDER_REQUIRES_{FAKE_ENV_FLAG}=1")

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        max_tokens: int = 1024,
        response_json: bool = False,
        ctx: CallContext | None = None,
    ) -> ProviderResponse:
        if self.error is not None:
            raise self.error
        c = ctx or CallContext()
        with self._lock:
            self.calls.append(
                {
                    "task_kind": c.task_kind,
                    "agent": c.agent,
                    "model": model,
                    "messages": len(messages),
                }
            )
            call_index = len(self.calls)
        schema_id = c.task_kind or "default"
        if self.responder is not None:
            payload = self.responder(schema_id, messages, call_index)
        elif schema_id in self.payloads:
            payload = self.payloads[schema_id]
        elif "default" in self.payloads:
            payload = self.payloads["default"]
        else:
            payload = {}
        if isinstance(payload, str):
            content = payload
        else:
            content = json.dumps(payload, ensure_ascii=False)
        if not response_json and isinstance(payload, str):
            content = payload
        return ProviderResponse(
            content=content,
            model=f"fake:{model}",
            provider=self.name,
            provenance=self.provenance,
            input_tokens=sum(len(m.get("content", "")) for m in messages) // 4,
            output_tokens=len(content) // 4,
            latency_ms=self.latency_ms,
            finish_reason="stop",
            raw_usage={"fake": True, "call_index": call_index},
        )

    def health(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "provenance": self.provenance.value,
            "ok": True,
            "note": "FAKE_PROVIDER：仅工程测试，不计入真实 AI 能力成绩",
        }

    def capabilities(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "provenance": self.provenance.value,
            "json_mode": True,
            "tool_calling": False,
            "deterministic": True,
            "release_eligible": False,
        }


# ------------------------------------------------------------------------- rule


class RuleProviderAdapter:
    """确定性规则 Provider：注册了 handler 的 task_kind 才可用，否则显式失败。

    它存在的意义是让"规则基线"与"真实模型"在同一个运行时里**可比较且不可混淆**：
    provenance 恒为 RULE，永远不会被计入真实 AI 成绩。
    """

    name = "rule"
    provenance = Provenance.RULE

    def __init__(self, handlers: dict[str, Any] | None = None) -> None:
        self.handlers = dict(handlers or {})
        self.calls = 0

    def register(self, task_kind: str, handler: Any) -> None:
        self.handlers[task_kind] = handler

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        max_tokens: int = 1024,
        response_json: bool = False,
        ctx: CallContext | None = None,
    ) -> ProviderResponse:
        c = ctx or CallContext()
        handler = self.handlers.get(c.task_kind)
        if handler is None:
            raise LLMError("not_available", f"RULE_PROVIDER 无 {c.task_kind} 规则实现")
        self.calls += 1
        payload = handler(messages, c)
        content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        return ProviderResponse(
            content=content,
            model=f"rule:{c.task_kind}",
            provider=self.name,
            provenance=self.provenance,
            latency_ms=0,
            finish_reason="deterministic",
        )

    def health(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "provenance": self.provenance.value,
            "ok": True,
            "handlers": sorted(self.handlers),
        }

    def capabilities(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "provenance": self.provenance.value,
            "json_mode": True,
            "tool_calling": False,
            "deterministic": True,
            "release_eligible": False,
        }


# --------------------------------------------------------------------- registry


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, ProviderAdapter] = {}

    def register(self, name: str, adapter: ProviderAdapter) -> None:
        self._providers[name] = adapter

    def get(self, name: str) -> ProviderAdapter:
        if name not in self._providers:
            raise LLMError("not_configured", f"Provider 未注册: {name}")
        return self._providers[name]

    def has(self, name: str) -> bool:
        return name in self._providers

    def names(self) -> list[str]:
        return sorted(self._providers)

    def health(self, name: str) -> dict[str, Any]:
        try:
            return self.get(name).health()
        except LLMError as exc:
            return {"provider": name, "ok": False, "error_kind": exc.kind, "error": str(exc)[:200]}


def provider_registry() -> ProviderRegistry:
    return ProviderRegistry()


#: 进程级默认注册表（由 ``build_provider`` 填充；调用方可注入自定义 registry）
_DEFAULT = ProviderRegistry()


def default_registry() -> ProviderRegistry:
    return _DEFAULT


# ------------------------------------------------------------------------ build


def build_provider(settings: Any, *, tracker: Any | None = None) -> ProviderAdapter | None:
    """按配置选择 Provider。

    - ``TG_LLM_PROVIDER=deepseek`` 且有 key → DeepSeekAdapter（REAL）；
    - ``TG_LLM_PROVIDER=fake`` → 仅非生产环境可构造（FAKE）；
    - ``TG_LLM_PROVIDER=rule`` → RuleProviderAdapter（RULE，需自行注册 handler）；
    - 其它 → None（保持规则引擎，不做任何模型调用）。
    """
    provider_name = str(getattr(settings, "llm_provider", "") or "").strip().lower()
    if not provider_name:
        return None
    if provider_name == "deepseek":
        api_key = str(getattr(settings, "deepseek_api_key", "") or "")
        if not api_key:
            return None
        adapter = DeepSeekAdapter(
            api_key,
            base_url=str(getattr(settings, "llm_base_url", "https://api.deepseek.com")),
            timeout_s=float(getattr(settings, "llm_timeout_s", 60.0)),
            max_retries=0,  # 由 AIRuntime 的 RetryPolicy 统一管理
            tracker=tracker,
        )
        _DEFAULT.register(adapter.name, adapter)
        return adapter
    if provider_name == "fake":
        adapter = FakeProviderAdapter()
        _DEFAULT.register(adapter.name, adapter)
        return adapter
    if provider_name == "rule":
        adapter = RuleProviderAdapter()
        _DEFAULT.register(adapter.name, adapter)
        return adapter
    raise LLMError("not_configured", f"未知 Provider: {provider_name}")


def fingerprint(messages: list[dict[str, str]], model: str) -> str:
    """请求指纹：只存哈希，不存 Prompt 原文（审计可对齐、不可反查内容）。"""
    h = hashlib.sha256()
    h.update(model.encode())
    for m in messages:
        h.update(str(m.get("role", "")).encode())
        h.update(str(m.get("content", "")).encode())
    return h.hexdigest()[:32]


def now_ms() -> int:
    return int(time.monotonic() * 1000)
