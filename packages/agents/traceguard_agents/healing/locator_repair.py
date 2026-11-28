"""Locator 修复策略（WP4-T2）：只能从"已见元素"或应用画像派生，禁止猜 css/xpath。

流程：诊断/证据给出失败步骤 → 候选定位器（来自观测到的 test_id/role/label）
→ 稳定性不降 → PatchContract 校验 → 生成受控补丁（人工审批后才可晋升）。
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any

from traceguard_contracts.models import LocatorSpec, TestCaseVersion

from .patch_contract import (
    PATCH_ALLOWED_LOCATOR_STRATEGIES,
    ContractResult,
    PatchContract,
    detect_weakening,
)

STABILITY_BY_STRATEGY = {
    "role": 0.90,
    "accessible_name": 0.88,
    "test_id": 0.85,
    "label": 0.72,
    "placeholder": 0.68,
    "css": 0.50,
    "xpath": 0.30,
}


@dataclass
class LocatorCandidate:
    strategy: str
    value: str
    stability_score: float
    source: str = "observed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "value": self.value,
            "stability_score": self.stability_score,
            "source": self.source,
        }


@dataclass
class LocatorRepairPlan:
    step_id: str
    accepted: bool
    reason: str = ""
    chosen: LocatorCandidate | None = None
    rejected: list[dict[str, Any]] = field(default_factory=list)
    contract: ContractResult | None = None
    patch_set: dict[str, Any] = field(default_factory=dict)
    candidate_version: TestCaseVersion | None = None
    diff: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "accepted": self.accepted,
            "reason": self.reason,
            "chosen": self.chosen.to_dict() if self.chosen else None,
            "rejected": list(self.rejected),
            "contract": self.contract.to_dict() if self.contract else None,
            "patch_set": dict(self.patch_set),
            "diff": list(self.diff),
            "candidate_version": (
                {
                    "testcase_id": self.candidate_version.testcase_id,
                    "version": self.candidate_version.version,
                }
                if self.candidate_version
                else None
            ),
        }


def candidates_from_observed(
    observed: list[dict[str, Any]],
    *,
    preferred_semantic: str = "",
    exclude_value: str = "",
) -> list[LocatorCandidate]:
    """从真实观测到的元素派生候选；过滤非白名单策略与无效值。"""
    out: list[LocatorCandidate] = []
    for item in observed:
        strategy = str(item.get("strategy") or "")
        value = str(item.get("value") or "")
        if strategy not in PATCH_ALLOWED_LOCATOR_STRATEGIES or not value.strip():
            continue
        if exclude_value and value == exclude_value:
            continue
        semantic = str(item.get("semantic") or "")
        if preferred_semantic and semantic and preferred_semantic not in semantic:
            continue
        out.append(
            LocatorCandidate(
                strategy=strategy,
                value=value,
                stability_score=float(
                    item.get("stability_score") or STABILITY_BY_STRATEGY.get(strategy, 0.5)
                ),
                source=str(item.get("source") or "observed"),
            )
        )
    out.sort(key=lambda c: (-c.stability_score, c.strategy, c.value))
    return out


def candidates_from_test_ids(
    test_ids: list[str],
    *,
    current_value: str,
    min_similarity: float = 0.6,
    stability_score: float = 0.85,
) -> list[LocatorCandidate]:
    """从真实 DOM 观测到的 data-testid 派生候选，并按"与旧定位值的相似度"限域。

    只按相似度过滤是必要的：DOM 里有几十个 test_id，若不限域会把"页面上随便一个
    稳定元素"当成修复目标（那是猜，不是修复）。阈值默认 0.6，宁缺毋滥。
    """
    out: list[LocatorCandidate] = []
    for tid in dict.fromkeys(str(t).strip() for t in test_ids):
        if not tid or tid == current_value:
            continue
        ratio = difflib.SequenceMatcher(None, current_value, tid).ratio()
        if ratio < min_similarity:
            continue
        out.append(
            LocatorCandidate(
                strategy="test_id",
                value=tid,
                stability_score=stability_score,
                source="dom_observation",
            )
        )
    out.sort(
        key=lambda c: (
            -c.stability_score,
            -difflib.SequenceMatcher(None, current_value, c.value).ratio(),
            c.value,
        )
    )
    return out


def plan_locator_repair(
    base: TestCaseVersion,
    step_id: str,
    candidates: list[LocatorCandidate],
    *,
    evidence_refs: list[str],
    available_evidence_ids: set[str] | None = None,
    contract: PatchContract | None = None,
) -> LocatorRepairPlan:
    contract = contract or PatchContract()
    step = next((s for s in base.steps if s.step_id == step_id), None)
    if step is None:
        return LocatorRepairPlan(step_id=step_id, accepted=False, reason="STEP_NOT_FOUND")
    if step.target is None:
        return LocatorRepairPlan(step_id=step_id, accepted=False, reason="STEP_HAS_NO_TARGET")
    current_score = float(step.target.stability_score or 0.0)

    rejected: list[dict[str, Any]] = []
    for candidate in candidates:
        if candidate.stability_score < current_score:
            rejected.append({**candidate.to_dict(), "reason": "STABILITY_DECREASE"})
            continue
        if candidate.strategy == step.target.strategy and candidate.value == step.target.value:
            rejected.append({**candidate.to_dict(), "reason": "NO_CHANGE"})
            continue
        patch_set = {
            # 使用"整对象替换"路径：与既有 Repair 补丁应用器（steps[N].target）同构，
            # 避免细粒度路径被既有白名单/应用器误判。
            "changes": [
                {
                    "path": f"steps[{_index_of(base, step_id)}].target",
                    "value": {
                        "strategy": candidate.strategy,
                        "value": candidate.value,
                        "stability_score": candidate.stability_score,
                    },
                    "reason": "locator 失效：按观测到的同语义元素修复",
                }
            ],
            "evidence_refs": list(evidence_refs),
            "rationale": f"步骤 {step_id} 定位器修复（{step.target.strategy}={step.target.value}）",
        }
        result = contract.validate(
            base,
            patch_set["changes"],
            evidence_refs=evidence_refs,
            available_evidence_ids=available_evidence_ids,
        )
        if not result.ok:
            rejected.append({**candidate.to_dict(), "reason": "CONTRACT_VIOLATED"})
            continue
        candidate_version = contract.apply(base, patch_set["changes"])
        after = contract.validate_after(base, candidate_version)
        if not after.ok:
            rejected.append({**candidate.to_dict(), "reason": "ASSERTION_OR_ORACLE_WEAKENED"})
            result = after
            continue
        return LocatorRepairPlan(
            step_id=step_id,
            accepted=True,
            chosen=candidate,
            rejected=rejected,
            contract=result,
            patch_set=patch_set,
            candidate_version=candidate_version,
            diff=[
                {
                    "path": f"steps[{_index_of(base, step_id)}].target",
                    "before": step.target.model_dump(mode="json"),
                    "after": {"strategy": candidate.strategy, "value": candidate.value},
                }
            ],
        )

    return LocatorRepairPlan(
        step_id=step_id,
        accepted=False,
        reason="NO_ACCEPTABLE_CANDIDATE",
        rejected=rejected,
        contract=ContractResult(ok=False),
    )


def locator_from_candidate(candidate: LocatorCandidate) -> LocatorSpec:
    return LocatorSpec(
        strategy=candidate.strategy,  # type: ignore[arg-type]
        value=candidate.value,
        source="healed",
        stability_score=candidate.stability_score,
    )


def _index_of(tc: TestCaseVersion, step_id: str) -> int:
    return next(i for i, s in enumerate(tc.steps) if s.step_id == step_id)


def weakening_reasons(base: TestCaseVersion, candidate: TestCaseVersion) -> list[str]:
    """暴露给调用方的弱化原因（与 PatchContract 共用同一判定）。"""
    return detect_weakening(base, candidate)
