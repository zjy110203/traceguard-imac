"""断言修复（WP4-T3）：只允许 ``expected`` 值更新，类型必须一致，Oracle 版本不可改。

与 Locator 修复不同，断言变更会改变"业务预期"，因此**不能**走 SelfHealingService 的
自动补丁通道（该通道要求 ``expected`` 完全不变）。本模块只产出"新版本计划"：

- 类型不一致 / 键集合变化 / 阈值放宽 → ``REJECTED``（固定原因码）；
- Oracle 引用或固定版本被改动 → ``ORACLE_INCOMPATIBLE``；
- 通过校验 → 产出 ``version+1`` 的候选版本（DRAFT），必须走人工审核与 Oracle 重新绑定。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from traceguard_contracts.models import AssertionSpec, TestCaseVersion
from traceguard_core.ids import utc_now_iso

from .patch_contract import detect_weakening

REJECT_TYPE_MISMATCH = "EXPECTED_TYPE_MISMATCH"
REJECT_KEY_SET_CHANGED = "EXPECTED_KEY_SET_CHANGED"
REJECT_ORACLE_INCOMPATIBLE = "ORACLE_INCOMPATIBLE"
REJECT_WEAKENED = "ASSERTION_WEAKENED"
REJECT_NOT_FOUND = "ASSERTION_NOT_FOUND"
REJECT_EMPTY = "EXPECTED_EMPTY"


@dataclass
class AssertionRepairPlan:
    assertion_id: str
    accepted: bool
    reason: str = ""
    old_expected: dict[str, Any] = field(default_factory=dict)
    new_expected: dict[str, Any] = field(default_factory=dict)
    oracle_compatible: bool = True
    candidate_version: TestCaseVersion | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "assertion_id": self.assertion_id,
            "accepted": self.accepted,
            "reason": self.reason,
            "old_expected": dict(self.old_expected),
            "new_expected": dict(self.new_expected),
            "oracle_compatible": self.oracle_compatible,
            "notes": list(self.notes),
            "candidate_version": (
                {
                    "testcase_id": self.candidate_version.testcase_id,
                    "version": self.candidate_version.version,
                    "review_status": self.candidate_version.review_status,
                }
                if self.candidate_version
                else None
            ),
        }


def _same_type(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return True
    return type(a) is type(b)


def plan_assertion_repair(
    base: TestCaseVersion,
    assertion_id: str,
    new_expected: dict[str, Any],
) -> AssertionRepairPlan:
    assertion = next((a for a in base.assertions if a.assertion_id == assertion_id), None)
    if assertion is None:
        return AssertionRepairPlan(
            assertion_id=assertion_id, accepted=False, reason=REJECT_NOT_FOUND
        )
    old = dict(assertion.expected or {})
    if not new_expected:
        return AssertionRepairPlan(
            assertion_id=assertion_id,
            accepted=False,
            reason=REJECT_EMPTY,
            old_expected=old,
        )
    if set(old) != set(new_expected):
        return AssertionRepairPlan(
            assertion_id=assertion_id,
            accepted=False,
            reason=REJECT_KEY_SET_CHANGED,
            old_expected=old,
            new_expected=dict(new_expected),
            notes=[f"键集合必须一致：{sorted(old)} vs {sorted(new_expected)}"],
        )
    for key, before in old.items():
        if not _same_type(before, new_expected[key]):
            return AssertionRepairPlan(
                assertion_id=assertion_id,
                accepted=False,
                reason=REJECT_TYPE_MISMATCH,
                old_expected=old,
                new_expected=dict(new_expected),
                notes=[
                    f"expected.{key} 类型变化：{type(before).__name__} → "
                    f"{type(new_expected[key]).__name__}"
                ],
            )
    if assertion.kind == "business_state" and "api" not in new_expected:
        return AssertionRepairPlan(
            assertion_id=assertion_id,
            accepted=False,
            reason=REJECT_ORACLE_INCOMPATIBLE,
            old_expected=old,
            new_expected=dict(new_expected),
            oracle_compatible=False,
            notes=["业务状态断言必须保留 api 字段，否则 Oracle 无法评估"],
        )

    # 构造新版本（断言 kind/required/oracle 绑定保持不变）
    candidate = base.model_copy(deep=True)
    candidate.version = base.version + 1
    candidate.review_status = "DRAFT"
    candidate.compile_source = "healed"
    candidate.created_at = utc_now_iso()
    for a in candidate.assertions:
        if a.assertion_id == assertion_id:
            a.expected = dict(new_expected)
    weakened = detect_weakening(base, candidate)
    if weakened:
        return AssertionRepairPlan(
            assertion_id=assertion_id,
            accepted=False,
            reason=REJECT_WEAKENED,
            old_expected=old,
            new_expected=dict(new_expected),
            notes=weakened,
        )
    # Oracle 绑定与版本必须完全一致（不得借修复改 Oracle）
    base_oracle = {a.assertion_id: (a.oracle_id, a.oracle_version) for a in base.assertions}
    new_oracle = {a.assertion_id: (a.oracle_id, a.oracle_version) for a in candidate.assertions}
    if base_oracle != new_oracle:
        return AssertionRepairPlan(
            assertion_id=assertion_id,
            accepted=False,
            reason=REJECT_ORACLE_INCOMPATIBLE,
            old_expected=old,
            new_expected=dict(new_expected),
            oracle_compatible=False,
        )
    return AssertionRepairPlan(
        assertion_id=assertion_id,
        accepted=True,
        old_expected=old,
        new_expected=dict(new_expected),
        candidate_version=candidate,
        notes=["新版本必须人工审核并重新绑定/固定 Oracle 后才可晋升"],
    )


def assertion_of(tc: TestCaseVersion, assertion_id: str) -> AssertionSpec | None:
    return next((a for a in tc.assertions if a.assertion_id == assertion_id), None)
