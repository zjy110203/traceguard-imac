"""多根因裁决（WP3-T1/T2/T3）：证据簇化、独立支持计数、弃权原因与主因排序。

设计要点：
- **簇化**：以 ``(step_id, mechanism, 时间窗)`` 聚簇，同一簇内证据合并，跨簇独立；
- **独立性**：同一 evidence_id 只计一次；同源（同 step + 同 mechanism + 同时刻）
  不得靠"重复计数"抬高置信度；
- **互斥机制**：定位失败与渲染缺失不能由同一批证据同时支撑；冲突不强行择一，
  进入 ``unresolved_conflicts`` 并允许弃权；
- **弃权可解释**：5 类固定原因，不允许把 INCONCLUSIVE 当成唯一桶；
- **主因可复算**：状态 → 独立支持数 → 机制优先级 → hypothesis_id（确定性）。

本模块只做裁决输入与排序，**不改写**既有 DiagnosisEngine 的 CONFIRMED 判定规则。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: 机制优先级：产品缺陷优先于测试资产/环境问题（数值越小越优先）。
MECHANISM_PRIORITY: dict[str, int] = {
    "API": 1,
    "PERSISTENCE": 2,
    "UI_RENDERING": 3,
    "AUTHORIZATION": 4,
    "LOCATOR": 5,
    "TIMING": 6,
    "TEST_DATA": 7,
    "NETWORK": 8,
    "BROWSER": 9,
    "JS": 10,
    "UNKNOWN": 99,
}

#: 互斥机制：同一批证据不能同时支撑两者（避免"一个症状解释成两种根因"）。
MUTUALLY_EXCLUSIVE: set[frozenset[str]] = {
    frozenset({"LOCATOR", "UI_RENDERING"}),
    frozenset({"LOCATOR", "PERSISTENCE"}),
    frozenset({"TIMING", "PERSISTENCE"}),
    frozenset({"NETWORK", "AUTHORIZATION"}),
}

#: 5 类弃权原因（固定枚举，可统计）。
ABSTAIN_NO_EVIDENCE = "NO_EVIDENCE"
ABSTAIN_CONFLICT = "EVIDENCE_CONFLICT"
ABSTAIN_INSUFFICIENT_INDEPENDENCE = "INSUFFICIENT_INDEPENDENT_SUPPORT"
ABSTAIN_TIME_UNALIGNED = "TIME_UNALIGNED"
ABSTAIN_MISSING_CAPABILITY = "MISSING_REQUIRED_CAPABILITY"
ABSTAIN_REASONS = (
    ABSTAIN_NO_EVIDENCE,
    ABSTAIN_CONFLICT,
    ABSTAIN_INSUFFICIENT_INDEPENDENCE,
    ABSTAIN_TIME_UNALIGNED,
    ABSTAIN_MISSING_CAPABILITY,
)

#: 时间窗（秒）：同一机制在同一时间窗内的证据视为同一簇。
DEFAULT_WINDOW_S = 2.0

STATUS_RANK = {"CONFIRMED": 0, "SUPPORTED": 1, "CANDIDATE": 2, "CONTRADICTED": 3, "EXCLUDED": 4}


@dataclass
class EvidenceItem:
    evidence_id: str
    step_id: str = ""
    mechanism: str = "UNKNOWN"
    ts: float | None = None
    source_trust: str = "UNKNOWN"
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "step_id": self.step_id,
            "mechanism": self.mechanism,
            "ts": self.ts,
            "source_trust": self.source_trust,
        }


@dataclass
class EvidenceCluster:
    cluster_id: str
    step_id: str
    mechanism: str
    evidence_ids: list[str] = field(default_factory=list)
    time_window: tuple[float | None, float | None] = (None, None)
    sources: list[str] = field(default_factory=list)

    @property
    def independent_sources(self) -> int:
        return len(self.sources)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "step_id": self.step_id,
            "mechanism": self.mechanism,
            "evidence_ids": list(self.evidence_ids),
            "time_window": list(self.time_window),
            "independent_sources": self.independent_sources,
        }


def mechanism_of_evidence(source_type: str, content: dict[str, Any] | None = None) -> str:
    """证据 → 机制（保守映射，不做因果推断）。"""
    content = content or {}
    if source_type == "network":
        status = int(content.get("status") or 0)
        if status in (401, 403):
            return "AUTHORIZATION"
        if status >= 500:
            return "API"
        if content.get("timed_out"):
            return "TIMING"
        if content.get("failure"):
            return "NETWORK"
        return "NETWORK"
    if source_type == "api":
        return "PERSISTENCE"
    if source_type == "browser":
        ref = str(content.get("source_ref") or content.get("kind") or "")
        error = str(content.get("error") or "").lower()
        if "locator" in error or "locator" in ref:
            return "LOCATOR"
        if "console" in ref or "typeerror" in error or "javascript" in error:
            return "JS"
        if "dom" in ref or "aria" in ref:
            return "UI_RENDERING"
        return "BROWSER"
    if source_type == "probe":
        if content.get("timed_out") or content.get("timeout"):
            return "TIMING"
        return "UNKNOWN"
    return "UNKNOWN"


def build_clusters(
    items: list[EvidenceItem], *, window_s: float = DEFAULT_WINDOW_S
) -> list[EvidenceCluster]:
    """按 (step, mechanism, 时间窗) 聚簇；同簇内去重证据与来源。"""
    buckets: dict[tuple[str, str], list[EvidenceItem]] = {}
    for item in items:
        buckets.setdefault((item.step_id, item.mechanism), []).append(item)

    clusters: list[EvidenceCluster] = []
    for (step_id, mechanism), group in sorted(buckets.items()):
        timed = sorted([g for g in group if g.ts is not None], key=lambda g: g.ts or 0.0)
        untimed = [g for g in group if g.ts is None]
        segments: list[list[EvidenceItem]] = []
        for item in timed:
            if segments and abs((item.ts or 0.0) - (segments[-1][-1].ts or 0.0)) <= window_s:
                segments[-1].append(item)
            else:
                segments.append([item])
        if untimed:
            segments.append(untimed)
        for segment in segments:
            ids = list(dict.fromkeys(i.evidence_id for i in segment))
            sources = sorted({f"{i.source_trust}:{i.mechanism}" for i in segment})
            times = [i.ts for i in segment if i.ts is not None]
            clusters.append(
                EvidenceCluster(
                    cluster_id=f"cluster_{len(clusters) + 1}",
                    step_id=step_id,
                    mechanism=mechanism,
                    evidence_ids=ids,
                    time_window=(min(times), max(times)) if times else (None, None),
                    sources=sources,
                )
            )
    return clusters


@dataclass
class CauseAssessment:
    hypothesis_id: str
    status: str
    mechanism: str
    description: str
    independent_support: int
    duplicate_support: int
    conflicting: bool
    time_aligned: bool
    rank: tuple[Any, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "status": self.status,
            "mechanism": self.mechanism,
            "description": self.description[:200],
            "independent_support": self.independent_support,
            "duplicate_support": self.duplicate_support,
            "conflicting": self.conflicting,
            "time_aligned": self.time_aligned,
        }


class MultiFaultAdjudicator:
    """把假设与证据簇对齐，输出主因/次因/冲突/弃权。"""

    def adjudicate(
        self,
        hypotheses: list[dict[str, Any]],
        clusters: list[EvidenceCluster],
    ) -> dict[str, Any]:
        cluster_by_evidence: dict[str, EvidenceCluster] = {}
        for cluster in clusters:
            for eid in cluster.evidence_ids:
                cluster_by_evidence.setdefault(eid, cluster)

        assessments: list[CauseAssessment] = []
        for h in hypotheses:
            hid = str(h.get("hypothesis_id") or "")
            support = [str(e.get("id") or "") for e in h.get("supporting") or []]
            contra = [str(e.get("id") or "") for e in h.get("contradicting") or []]
            unique = list(dict.fromkeys(i for i in support if i))
            duplicates = max(0, len(support) - len(unique))
            mechanisms = {
                cluster_by_evidence[e].mechanism for e in unique if e in cluster_by_evidence
            }
            mechanisms.add(str(h.get("failure_mechanism") or "UNKNOWN"))
            conflicting = any(
                frozenset({str(h.get("failure_mechanism") or ""), m}) in MUTUALLY_EXCLUSIVE
                for m in mechanisms
            ) and any(e for e in contra)
            time_aligned = bool(unique) and not all(
                str(e.get("trust")) in {"POST_HOC", "TIME_UNKNOWN"}
                for e in h.get("supporting") or []
            )
            status = str(h.get("status") or "CANDIDATE")
            mechanism = str(h.get("failure_mechanism") or "UNKNOWN")
            rank = (
                STATUS_RANK.get(status, 9),
                -len(unique),
                MECHANISM_PRIORITY.get(mechanism, 99),
                hid,
            )
            assessments.append(
                CauseAssessment(
                    hypothesis_id=hid,
                    status=status,
                    mechanism=mechanism,
                    description=str(h.get("description") or ""),
                    independent_support=len(unique),
                    duplicate_support=duplicates,
                    conflicting=conflicting,
                    time_aligned=time_aligned,
                    rank=rank,
                )
            )

        assessments.sort(key=lambda a: a.rank)
        conflicts = self._conflicts(hypotheses, clusters)
        active = [a for a in assessments if a.status in {"CONFIRMED", "SUPPORTED", "CANDIDATE"}]
        primary = active[0].hypothesis_id if active else None
        secondary = [a.hypothesis_id for a in active[1:]]

        abstain_reason = self._abstain_reason(assessments, active, conflicts)
        return {
            "clusters": [c.to_dict() for c in clusters],
            "primary_cause": primary if not abstain_reason else None,
            "secondary_causes": secondary if not abstain_reason else [],
            "causes": [a.to_dict() for a in assessments],
            "conflicts": conflicts,
            "abstained": bool(abstain_reason),
            "abstain_reason": abstain_reason,
            "explanation": self._explain(primary, secondary, abstain_reason, conflicts),
            "ordering_rule": (
                "status(CONFIRMED>SUPPORTED>CANDIDATE) → 独立支持数降序 → "
                "机制优先级(产品>资产>环境) → hypothesis_id"
            ),
            "note": "独立支持按 evidence_id 去重；重复证据不提高置信度。",
        }

    # ------------------------------------------------------------------ helpers
    def _conflicts(
        self, hypotheses: list[dict[str, Any]], clusters: list[EvidenceCluster]
    ) -> list[dict[str, Any]]:
        """互斥机制且共享证据 → 未解决冲突（不强行择一）。"""
        cluster_of = {eid: c.cluster_id for c in clusters for eid in c.evidence_ids}
        conflicts: list[dict[str, Any]] = []
        for i, a in enumerate(hypotheses):
            for b in hypotheses[i + 1 :]:
                mech_a = str(a.get("failure_mechanism") or "UNKNOWN")
                mech_b = str(b.get("failure_mechanism") or "UNKNOWN")
                if frozenset({mech_a, mech_b}) not in MUTUALLY_EXCLUSIVE:
                    continue
                ids_a = {str(e.get("id")) for e in a.get("supporting") or []}
                ids_b = {str(e.get("id")) for e in b.get("supporting") or []}
                shared = ids_a & ids_b
                if not shared:
                    continue
                conflicts.append(
                    {
                        "hypothesis_a": a.get("hypothesis_id"),
                        "hypothesis_b": b.get("hypothesis_id"),
                        "mechanisms": [mech_a, mech_b],
                        "shared_evidence": sorted(shared),
                        "clusters": sorted({cluster_of[i] for i in shared if i in cluster_of}),
                        "resolution": "UNRESOLVED",
                    }
                )
        return conflicts

    def _abstain_reason(
        self,
        assessments: list[CauseAssessment],
        active: list[CauseAssessment],
        conflicts: list[dict[str, Any]],
    ) -> str:
        if not assessments:
            return ABSTAIN_NO_EVIDENCE
        if conflicts:
            return ABSTAIN_CONFLICT
        if not active:
            return ABSTAIN_NO_EVIDENCE
        if all(a.independent_support == 0 for a in active):
            return ABSTAIN_INSUFFICIENT_INDEPENDENCE
        if all(not a.time_aligned for a in active):
            return ABSTAIN_TIME_UNALIGNED
        return ""

    @staticmethod
    def _explain(
        primary: str | None,
        secondary: list[str],
        abstain_reason: str,
        conflicts: list[dict[str, Any]],
    ) -> str:
        if abstain_reason == ABSTAIN_CONFLICT:
            return (
                f"存在 {len(conflicts)} 组互斥机制共享证据，无法在不引入假设的前提下择一，"
                "按弃权处理并请求补充证据。"
            )
        if abstain_reason == ABSTAIN_NO_EVIDENCE:
            return "没有可用于裁决的证据支持。"
        if abstain_reason == ABSTAIN_INSUFFICIENT_INDEPENDENCE:
            return "支持证据全部重复或来自同一来源，独立支持数不足。"
        if abstain_reason == ABSTAIN_TIME_UNALIGNED:
            return "支持证据全部为事后/时间未知证据，不能对齐到失败时刻。"
        if abstain_reason == ABSTAIN_MISSING_CAPABILITY:
            return "缺少获取关键证据所需的只读能力。"
        if primary and secondary:
            return f"主因为 {primary}，另有 {len(secondary)} 条并存根因（多故障）。"
        if primary:
            return f"主因为 {primary}。"
        return "无可裁决根因。"


def abstain_from_engine(diagnosis: dict[str, Any]) -> str:
    """既有引擎输出 → 弃权原因（保持向后兼容的映射）。"""
    outcome = str(diagnosis.get("outcome") or "")
    if outcome == "CONFIRMED":
        return ""
    if diagnosis.get("unresolved_conflicts"):
        return ABSTAIN_CONFLICT
    hypotheses = diagnosis.get("hypotheses") or []
    if not hypotheses:
        return ABSTAIN_NO_EVIDENCE
    if not any(h.get("supporting") for h in hypotheses):
        return ABSTAIN_INSUFFICIENT_INDEPENDENCE
    return ""
