"""结构化输出 Schema（WP1-T4）：模型输出必须"结构正确"，不做尽力修复。

设计：
- 全部 ``extra="forbid"``：多字段即非法（防止模型夹带未定义指令）；
- 枚举白名单：动作、locator 策略、故障域、补丁路径前缀；
- 长度上限：防止超长输出撑爆存储与后续 Prompt；
- 非法输出显式失败（``StructuredOutputError``），由上层决定是否回问一次。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EXPLORER_ACTIONS = ("navigate", "fill", "click", "read_page", "stop")
LOCATOR_STRATEGIES = ("role", "accessible_name", "label", "placeholder", "test_id", "css", "xpath")
FAILURE_DOMAINS = ("API", "NETWORK", "UI", "PERSISTENCE", "LOCATOR", "JS", "TIMEOUT")
REPAIR_PATH_PREFIXES = (
    "steps[",
    "preconditions[",
    "run_config.",
    "test_data_refs[",
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExplorerPlan(_Strict):
    action: Literal["navigate", "fill", "click", "read_page", "stop"]
    params: dict[str, str] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=500)


class LocatorPayload(_Strict):
    strategy: Literal["role", "accessible_name", "label", "placeholder", "test_id", "css", "xpath"]
    value: str = Field(min_length=1, max_length=300)


class CompileStep(_Strict):
    action: Literal["navigate", "click", "fill", "select", "press", "assert", "wait", "api"]
    description: str = Field(default="", max_length=300)
    target: LocatorPayload | None = None
    value: str | None = Field(default=None, max_length=500)


class CompileAssertion(_Strict):
    description: str = Field(min_length=1, max_length=300)
    kind: Literal["ui", "business_state", "api", "network", "consistency"]
    expected: dict[str, Any] = Field(default_factory=dict)
    required: bool = True
    evidence_basis: str = Field(default="", max_length=300)


class CompileAdvice(_Strict):
    requirement_summary: str = Field(default="", max_length=800)
    steps: list[CompileStep] = Field(default_factory=list, max_length=40)
    assertions: list[CompileAssertion] = Field(default_factory=list, max_length=12)
    unknowns: list[str] = Field(default_factory=list, max_length=12)
    notes: list[str] = Field(default_factory=list, max_length=12)


# RUN-021 WP2：Plan-then-Act。模型只做"意图规划"，不产出 locator / URL / 断言期望值，
# 由确定性规则层把这些语义绑定到真实页面对象。以下字段全部是可枚举的语义标签，
# 从结构上杜绝模型编造页面元素。
COMPILE_SCENARIOS = (
    "login_success",
    "login_failure",
    "create",
    "list_detail",
    "form_validation",
    "generic",
    "unsupported",
)
COMPILE_PAGES = ("login", "projects", "project_new")
COMPILE_INTENTS = ("navigate", "fill", "click", "submit", "read", "assert", "wait")


class CompilePlanStep(_Strict):
    """语义意图一步：只有动作标签与语义对象名，没有 locator / URL / 业务值。"""

    intent: Literal["navigate", "fill", "click", "submit", "read", "assert", "wait"]
    semantic_object: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=200)


class CompilePlan(_Strict):
    goal: str = Field(default="", max_length=500)
    scenario: Literal[
        "login_success",
        "login_failure",
        "create",
        "list_detail",
        "form_validation",
        "generic",
        "unsupported",
    ]
    page: Literal["login", "projects", "project_new", ""]
    steps: list[CompilePlanStep] = Field(default_factory=list, max_length=30)
    expected_kinds: list[Literal["ui", "business_state", "api", "network", "consistency"]] = Field(
        default_factory=list, max_length=8
    )
    needs_context: list[str] = Field(default_factory=list, max_length=12)
    conflicts: list[str] = Field(default_factory=list, max_length=12)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class DiagnosisHypothesis(_Strict):
    description: str = Field(min_length=1, max_length=500)
    failure_domain: Literal["API", "NETWORK", "UI", "PERSISTENCE", "LOCATOR", "JS", "TIMEOUT"]
    failure_mechanism: str = Field(default="", max_length=120)
    supporting_evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    contradicting_evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    missing_evidence: list[str] = Field(default_factory=list, max_length=10)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class DiagnosisHypotheses(_Strict):
    hypotheses: list[DiagnosisHypothesis] = Field(default_factory=list, max_length=6)
    abstain: bool = False
    abstain_reason: str = Field(default="", max_length=300)


class RepairPatch(_Strict):
    path: str = Field(min_length=1, max_length=120)
    value: Any = None
    reason: str = Field(default="", max_length=300)


class RepairPatchSet(_Strict):
    changes: list[RepairPatch] = Field(default_factory=list, max_length=8)
    evidence_refs: list[str] = Field(default_factory=list, max_length=20)
    rationale: str = Field(default="", max_length=800)


class ProbePlanStep(_Strict):
    capability: Literal[
        "dom_snapshot",
        "screenshot",
        "network_read",
        "console_read",
        "api_read",
        "backend_log_read",
        "database_read",
    ]
    reason: str = Field(default="", max_length=300)
    readonly: bool = True


class ProbePlan(_Strict):
    steps: list[ProbePlanStep] = Field(default_factory=list, max_length=6)
    stop_reason: str = Field(default="", max_length=300)


SCHEMAS: dict[str, type[BaseModel]] = {
    "explorer_plan": ExplorerPlan,
    "compile_advice": CompileAdvice,
    "compile_plan": CompilePlan,
    "diagnosis_hypotheses": DiagnosisHypotheses,
    "repair_patch_set": RepairPatchSet,
    "probe_plan": ProbePlan,
}


def schema_for(schema_id: str) -> type[BaseModel]:
    """按 id 取 Schema；未知 id 显式失败（不静默放宽）。"""
    if schema_id not in SCHEMAS:
        raise KeyError(f"UNKNOWN_SCHEMA: {schema_id}")
    return SCHEMAS[schema_id]


def json_schema_for(schema_id: str) -> dict[str, Any]:
    """给 Prompt 用的 JSON Schema 摘要（不含任何 Ground Truth）。"""
    model = schema_for(schema_id)
    return model.model_json_schema()
