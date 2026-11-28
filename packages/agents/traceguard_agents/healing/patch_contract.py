"""修复补丁契约（WP4-T1）：LLM 只能改"允许的路径"，且不能弱化断言。

固定错误码：``PATCH_CONTRACT_VIOLATED`` / ``ORACLE_INCOMPATIBLE``。

规则：
1. 路径白名单：``steps[i].target.value|strategy``、``steps[i].value|description``、
   ``preconditions[i]``、``test_data_refs[i]``、``run_config.timeout_ms`` 等；
2. ``MAX_CHANGES = 5``（一次修复超过 5 处视为重写，必须人工新建版本）；
3. 禁止：断言、Oracle、用例 ID/版本/来源/审核状态/清理策略；
4. ``evidence_refs`` 必填且必须来自真实证据集合（禁止"凭感觉修"）；
5. 补丁应用后必须通过断言保护与 Oracle 完整性校验（复用既有 rules）；
6. 超时只能收紧不能放宽（防止用"等久一点"掩盖真实缺陷）。
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

from traceguard_contracts.models import TestCaseVersion

from .rules import assertion_preserved, oracle_integrity_ok

CONTRACT_VERSION = "patch-contract-v1"
MAX_CHANGES = 5

#: 允许的路径（完整匹配）。
ALLOWED_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^steps\[(\d+)\]\.target$"),
    re.compile(r"^steps\[(\d+)\]\.target\.value$"),
    re.compile(r"^steps\[(\d+)\]\.target\.strategy$"),
    re.compile(r"^steps\[(\d+)\]\.value$"),
    re.compile(r"^steps\[(\d+)\]\.description$"),
    re.compile(r"^preconditions\[(\d+)\]$"),
    re.compile(r"^test_data_refs\[(\d+)\]$"),
    re.compile(r"^run_config\.(timeout_ms|wait_timeout_ms|retries)$"),
)

#: 绝对禁止（即使路径长得像白名单也必须拒绝）。
FORBIDDEN_PREFIXES = (
    "assertions",
    "oracle",
    "testcase_id",
    "version",
    "compile_source",
    "source_origin",
    "source_ref",
    "review_status",
    "review_revision",
    "cleanup_policy",
    "immutable",
    "created_at",
    "schema_version",
    "authoring_hash",
    "preflight",
    "base_url",
    "api",
)

#: 允许的 locator 策略（css/xpath 只能由人工显式修改，不能由补丁引入）。
PATCH_ALLOWED_LOCATOR_STRATEGIES = frozenset(
    {"role", "accessible_name", "test_id", "label", "placeholder"}
)


@dataclass
class PatchViolation:
    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "path": self.path, "message": self.message}


@dataclass
class ContractResult:
    ok: bool
    violations: list[PatchViolation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    contract_version: str = CONTRACT_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "violations": [v.to_dict() for v in self.violations],
            "warnings": list(self.warnings),
            "contract_version": self.contract_version,
        }


class PatchContract:
    def __init__(self, *, max_changes: int = MAX_CHANGES) -> None:
        self.max_changes = max_changes

    # ------------------------------------------------------------------- checks
    def validate(
        self,
        base: TestCaseVersion,
        changes: list[dict[str, Any]],
        *,
        evidence_refs: list[str] | None = None,
        available_evidence_ids: set[str] | None = None,
    ) -> ContractResult:
        violations: list[PatchViolation] = []
        warnings: list[str] = []
        if not changes:
            return ContractResult(
                ok=False,
                violations=[PatchViolation("PATCH_CONTRACT_VIOLATED", "*", "没有任何变更")],
            )
        if len(changes) > self.max_changes:
            violations.append(
                PatchViolation(
                    "PATCH_CONTRACT_VIOLATED",
                    "*",
                    f"变更数 {len(changes)} 超过上限 {self.max_changes}",
                )
            )
        for change in changes:
            path = str(change.get("path") or "")
            if not path:
                violations.append(PatchViolation("PATCH_CONTRACT_VIOLATED", "", "缺少 path"))
                continue
            if any(
                path == p or path.startswith(p + ".") or path.startswith(p + "[")
                for p in FORBIDDEN_PREFIXES
            ):
                violations.append(
                    PatchViolation(
                        "PATCH_CONTRACT_VIOLATED", path, "禁止修改正式资产/Oracle/断言/版本字段"
                    )
                )
                continue
            if not any(p.match(path) for p in ALLOWED_PATH_PATTERNS):
                violations.append(
                    PatchViolation("PATCH_CONTRACT_VIOLATED", path, "路径不在白名单内")
                )
                continue
            message = self._validate_value(base, path, change.get("value"))
            if message:
                violations.append(PatchViolation("PATCH_CONTRACT_VIOLATED", path, message))

        if not evidence_refs:
            violations.append(
                PatchViolation(
                    "PATCH_CONTRACT_VIOLATED", "evidence_refs", "必须引用真实证据（禁止无证据修复）"
                )
            )
        elif available_evidence_ids is not None:
            unknown = [e for e in evidence_refs if e not in available_evidence_ids]
            if unknown:
                violations.append(
                    PatchViolation(
                        "PATCH_CONTRACT_VIOLATED",
                        "evidence_refs",
                        f"引用了不存在的证据：{sorted(unknown)[:5]}",
                    )
                )
        return ContractResult(ok=not violations, violations=violations, warnings=warnings)

    def _validate_value(self, base: TestCaseVersion, path: str, value: Any) -> str:
        match = re.match(r"^steps\[(\d+)\]\.target$", path)
        if match:
            idx = int(match.group(1))
            if idx >= len(base.steps):
                return f"步骤下标越界：{idx}"
            if base.steps[idx].target is None:
                return "该步骤没有 target，不能替换定位器"
            if not isinstance(value, dict):
                return "target 必须是 {strategy, value} 对象"
            extra = set(value) - {"strategy", "value", "source", "stability_score"}
            if extra:
                return f"target 含未允许字段：{sorted(extra)}"
            strategy = str(value.get("strategy") or "")
            if strategy not in PATCH_ALLOWED_LOCATOR_STRATEGIES:
                return f"不允许的定位策略：{strategy!r}"
            locator_value = value.get("value")
            if not isinstance(locator_value, str) or not locator_value.strip():
                return "定位值必须是非空字符串"
            return ""
        match = re.match(r"^steps\[(\d+)\]\.target\.strategy$", path)
        if match:
            if str(value) not in PATCH_ALLOWED_LOCATOR_STRATEGIES:
                return f"不允许的定位策略：{value!r}"
            return ""
        match = re.match(r"^steps\[(\d+)\]\.target\.value$", path)
        if match:
            if not isinstance(value, str) or not value.strip():
                return "定位值必须是非空字符串"
            idx = int(match.group(1))
            if idx >= len(base.steps):
                return f"步骤下标越界：{idx}"
            return ""
        match = re.match(r"^steps\[(\d+)\]\.(value|description)$", path)
        if match:
            idx = int(match.group(1))
            if idx >= len(base.steps):
                return f"步骤下标越界：{idx}"
            if value is not None and not isinstance(value, str):
                return "必须是字符串"
            return ""
        match = re.match(r"^preconditions\[(\d+)\]$", path)
        if match:
            if not isinstance(value, str) or not value.strip():
                return "前置条件必须是非空字符串"
            return ""
        match = re.match(r"^test_data_refs\[(\d+)\]$", path)
        if match:
            if not isinstance(value, str) or not value.strip():
                return "测试数据引用必须是非空字符串"
            return ""
        match = re.match(r"^run_config\.(timeout_ms|wait_timeout_ms|retries)$", path)
        if match:
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                return "必须是正整数"
            current = base.run_config.get(match.group(1))
            if isinstance(current, int) and value > current:
                return f"不允许放宽 {match.group(1)}（{current} → {value}）"
            return ""
        return "路径不在白名单内"

    # -------------------------------------------------------------------- apply
    def apply(self, base: TestCaseVersion, changes: list[dict[str, Any]]) -> TestCaseVersion:
        candidate = base.model_copy(deep=True)
        for change in changes:
            self._set_path(candidate, str(change.get("path")), change.get("value"))
        return candidate

    def _set_path(self, tc: TestCaseVersion, path: str, value: Any) -> None:
        match = re.match(r"^steps\[(\d+)\]\.target$", path)
        if match:
            from traceguard_contracts.models import LocatorSpec

            step = tc.steps[int(match.group(1))]
            if not isinstance(value, dict):
                raise ValueError(f"{path}: target 必须是对象")
            step.target = LocatorSpec(
                strategy=str(value["strategy"]),  # type: ignore[arg-type]
                value=str(value["value"]),
                source="healed",
                stability_score=value.get("stability_score"),
            )
            return
        match = re.match(r"^steps\[(\d+)\]\.target\.(value|strategy)$", path)
        if match:
            step = tc.steps[int(match.group(1))]
            if step.target is None:
                raise ValueError(f"{path}: 步骤没有 target")
            if match.group(2) == "value":
                step.target.value = str(value)
            else:
                step.target.strategy = str(value)  # type: ignore[assignment]
            return
        match = re.match(r"^steps\[(\d+)\]\.(value|description)$", path)
        if match:
            step = tc.steps[int(match.group(1))]
            setattr(step, match.group(2), value)
            return
        match = re.match(r"^preconditions\[(\d+)\]$", path)
        if match:
            tc.preconditions[int(match.group(1))] = str(value)
            return
        match = re.match(r"^test_data_refs\[(\d+)\]$", path)
        if match:
            tc.test_data_refs[int(match.group(1))] = str(value)
            return
        match = re.match(r"^run_config\.(\w+)$", path)
        if match:
            tc.run_config[match.group(1)] = value
            return
        raise ValueError(f"不允许的路径：{path}")

    # ------------------------------------------------------------------ compare
    def validate_after(self, base: TestCaseVersion, candidate: TestCaseVersion) -> ContractResult:
        """补丁应用后的整体校验：断言保护 + Oracle 完整性 + 断言弱化检测。"""
        violations: list[PatchViolation] = []
        if not assertion_preserved(base, candidate):
            violations.append(
                PatchViolation(
                    "PATCH_CONTRACT_VIOLATED", "assertions", "必需断言被删除或严格度被降低"
                )
            )
        if not oracle_integrity_ok(base, candidate):
            violations.append(
                PatchViolation("ORACLE_INCOMPATIBLE", "oracle", "Oracle 引用/版本被修改")
            )
        for reason in detect_weakening(base, candidate):
            violations.append(PatchViolation("PATCH_CONTRACT_VIOLATED", "assertions", reason))
        return ContractResult(ok=not violations, violations=violations)


def detect_weakening(base: TestCaseVersion, candidate: TestCaseVersion) -> list[str]:
    """断言弱化的确定性检测（不依赖 LLM 判断）。"""
    reasons: list[str] = []
    base_map = {a.assertion_id: a for a in base.assertions}
    cand_map = {a.assertion_id: a for a in candidate.assertions}
    for aid, before in base_map.items():
        after = cand_map.get(aid)
        if after is None:
            if before.required:
                reasons.append(f"{aid}: 必需断言被删除")
            continue
        if before.kind != after.kind:
            reasons.append(f"{aid}: 断言类型被改变（{before.kind} → {after.kind}）")
        if before.required is False and after.required is True:
            # 收紧允许
            pass
        if before.required and not after.required:
            reasons.append(f"{aid}: required 被放宽")
        expected_before = dict(before.expected or {})
        expected_after = dict(after.expected or {})
        for key, old in expected_before.items():
            if key not in expected_after:
                reasons.append(f"{aid}: expected.{key} 被删除")
                continue
            new = expected_after[key]
            if isinstance(old, str) and not str(new).strip():
                reasons.append(f"{aid}: expected.{key} 被清空")
            if isinstance(old, (int, float)) and not isinstance(old, bool):
                op = str(expected_before.get("op") or "eq")
                if isinstance(new, (int, float)) and not isinstance(new, bool):
                    if op == "gte" and new < old:
                        reasons.append(f"{aid}: gte 阈值被下调（{old} → {new}）")
                    if op == "lte" and new > old:
                        reasons.append(f"{aid}: lte 阈值被上调（{old} → {new}）")
                else:
                    reasons.append(f"{aid}: expected.{key} 类型被改变")
    # 新增断言允许（只能更严格）
    return reasons


def diff_of(base: TestCaseVersion, candidate: TestCaseVersion) -> list[dict[str, Any]]:
    """结构化 diff（只覆盖允许路径），供人工审批查看。"""
    out: list[dict[str, Any]] = []
    for i, (before, after) in enumerate(zip(base.steps, candidate.steps, strict=False)):
        if before.target and after.target and before.target.value != after.target.value:
            out.append(
                {
                    "path": f"steps[{i}].target.value",
                    "before": before.target.value,
                    "after": after.target.value,
                }
            )
        if (before.value or "") != (after.value or ""):
            out.append({"path": f"steps[{i}].value", "before": before.value, "after": after.value})
        if (before.description or "") != (after.description or ""):
            out.append(
                {
                    "path": f"steps[{i}].description",
                    "before": before.description,
                    "after": after.description,
                }
            )
    for key in set(base.run_config) | set(candidate.run_config):
        before = base.run_config.get(key)
        after = candidate.run_config.get(key)
        if before != after:
            out.append({"path": f"run_config.{key}", "before": before, "after": after})
    return out


def copy_steps_snapshot(tc: TestCaseVersion) -> list[dict[str, Any]]:
    """只读快照（用于审计，不参与修复）。"""
    return copy.deepcopy([s.model_dump(mode="json") for s in tc.steps])
