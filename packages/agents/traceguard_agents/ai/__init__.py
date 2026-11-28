"""RUN-020 WP1：统一 AI Runtime。

三层隔离（不可混用，也不可互相冒充）：
- ``RULE_PROVIDER``：确定性规则能力，用于基线 / 兜底；
- ``FAKE_PROVIDER``：工程测试专用，只在 ``TG_LLM_FAKE=1`` 且非生产环境可实例化；
- ``REAL_PROVIDER``：真实外部模型调用，必须具备凭据、预算与审计。

调用生命周期（``AIRuntime.execute``）：
Request → Policy Check → Provider Selection → Budget Check → Execution
→ Structured Validation → Audit → Result。

安全边界：
- 模型输出一律视为不可信数据，必须过 Schema 校验后才是"候选"；
- 失败/降级必须显式标记 provenance 与 fallback 原因，绝不伪装成真实 AI 成功；
- 密钥只来自环境变量，不进日志、不进审计、不进 Prompt。
"""

from .audit import CallAudit, CallAuditRecord, JsonlAuditSink, MemoryAuditSink
from .budget import BudgetLedger, BudgetPolicy
from .provenance import Provenance, normalize_provenance
from .providers import (
    CallContext,
    DeepSeekAdapter,
    FakeProviderAdapter,
    ProviderAdapter,
    ProviderResponse,
    RuleProviderAdapter,
    build_provider,
    provider_registry,
)
from .retry import RetryDecision, RetryPolicy
from .runtime import AIResult, AIRuntime, build_ai_runtime
from .schemas import SCHEMAS, schema_for
from .validation import StructuredOutputError, validate_payload

__all__ = [
    "AIResult",
    "AIRuntime",
    "BudgetLedger",
    "BudgetPolicy",
    "CallAudit",
    "CallAuditRecord",
    "CallContext",
    "DeepSeekAdapter",
    "FakeProviderAdapter",
    "JsonlAuditSink",
    "MemoryAuditSink",
    "Provenance",
    "ProviderAdapter",
    "ProviderResponse",
    "RetryDecision",
    "RetryPolicy",
    "RuleProviderAdapter",
    "SCHEMAS",
    "StructuredOutputError",
    "build_ai_runtime",
    "build_provider",
    "normalize_provenance",
    "provider_registry",
    "schema_for",
    "validate_payload",
]
