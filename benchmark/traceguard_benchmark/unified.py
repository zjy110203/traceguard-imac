"""统一 Benchmark 执行器（WP5-T2/T5）：三个 suite 同一入口，结果可追溯。

臂（arm）语义：
- ``rule``：确定性规则基线（永远存在，结果必须报告）；
- ``fake``：Fake Provider 工程验证（不计入真实 AI 成绩，provenance=FAKE_PROVIDER）；
- ``real``：真实 Provider（无凭据 → 该臂显式 ``BLOCKED``，不得伪造结果）。

对比实验只允许同数据集、同口径；FAKE 与 REAL 分开汇报，不混合平均。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from traceguard_agents.ai.provenance import Provenance

from .metrics import (
    compiler_metrics,
    diagnosis_metrics,
    mean,
    repair_metrics,
)
from .registry import Dataset, ExperimentSpec, ExperimentSpecError

SUPPORTED_ARMS = ("rule", "fake", "real", "plan")
#: RUN-021 WP2：real=直接生成（RUN-020 基线），plan=Plan-then-Act（本轮改进）。
ARM_COMPILER_MODE = {
    "rule": "rule_only",
    "fake": "llm_plus_rule_validation",
    "real": "llm_plus_rule_validation",
    "plan": "plan_then_act",
}


@dataclass
class BenchResult:
    experiment_id: str
    suite: str
    arm: str
    provenance: str
    dataset: dict[str, Any]
    metrics: dict[str, Any]
    samples: list[dict[str, Any]] = field(default_factory=list)
    status: str = "COMPLETED"
    reason: str = ""
    repeats: int = 1
    estimated_cost_usd: float | None = 0.0
    started_at: str = ""
    finished_at: str = ""
    environment: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "suite": self.suite,
            "arm": self.arm,
            "provenance": self.provenance,
            "dataset": dict(self.dataset),
            "status": self.status,
            "reason": self.reason,
            "repeats": self.repeats,
            "metrics": dict(self.metrics),
            "sample_count": len(self.samples),
            "samples": list(self.samples),
            "estimated_cost_usd": self.estimated_cost_usd,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "environment": dict(self.environment),
        }


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _arm_provenance(arm: str) -> Provenance:
    return {
        "rule": Provenance.RULE,
        "fake": Provenance.FAKE,
        "real": Provenance.REAL,
        "plan": Provenance.REAL,
    }[arm]


# ------------------------------------------------------------------- compiler


def _predicted_compiler(draft: Any) -> dict[str, Any]:
    assertions = list(draft.assertions)
    oracle_valid = bool(draft.oracle_candidates) == bool(assertions) and all(
        c.get("assertion_id")
        and c.get("expected_behavior")
        and c.get("evaluation_rule")
        and c.get("approved_by_agent") is False
        for c in draft.oracle_candidates
    )
    route_to_page = {
        "/login": "login",
        "/projects": "projects",
        "/projects/new": "project_new",
    }
    first_nav = next((s.value for s in draft.steps if s.action == "navigate"), "")
    return {
        "scenario": draft.scenario,
        "page_id": draft.requirement.page_id or route_to_page.get(str(first_nav or ""), None),
        "actions": [s.action for s in draft.steps],
        "assertion_kinds": sorted({a.kind for a in assertions}),
        "blocking": draft.blocking,
        "blocking_codes": draft.questions.blocking_codes,
        "oracle_valid": oracle_valid,
        "provenance": draft.provenance.value,
        "warnings": list(draft.warnings)[:10],
    }


def run_compiler(
    dataset: Dataset,
    arm: str,
    *,
    ai_runtime: Any | None = None,
    repeats: int = 1,
) -> BenchResult:
    from traceguard_agents.compiler.nl.app_profile import default_profile
    from traceguard_agents.compiler.nl.pipeline import NLCompiler

    started = _now()
    if arm in {"real", "plan"} and ai_runtime is None:
        return BenchResult(
            experiment_id="",
            suite="compiler",
            arm=arm,
            provenance=Provenance.REAL.value,
            dataset=dataset.summary(),
            metrics={},
            status="BLOCKED",
            reason="REAL_PROVIDER_NOT_CONFIGURED",
            started_at=started,
            finished_at=_now(),
        )
    compiler = NLCompiler(
        default_profile(),
        ai_runtime=ai_runtime if arm != "rule" else None,
        mode=ARM_COMPILER_MODE[arm],
    )
    results: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    errors = 0
    total_cost = 0.0
    for case in dataset.cases:
        requirement = str((case.get("input") or {}).get("requirement") or "")
        predicted: dict[str, Any]
        try:
            draft = compiler.draft(requirement, intent_ref=str(case.get("case_id")))
            predicted = _predicted_compiler(draft)
            total_cost += float(draft.llm_meta.get("estimated_cost_usd") or 0.0)
        except Exception as exc:  # noqa: BLE001 - 单例失败不得中断整个数据集
            errors += 1
            predicted = {
                "error": f"{type(exc).__name__}: {exc}",
                "blocking": True,
                "blocking_codes": ["COMPILER_ERROR"],
            }
        results.append(
            {
                "case_id": case.get("case_id"),
                "expected": case.get("expected"),
                "predicted": predicted,
                "difficulty": case.get("difficulty"),
                "scenario_type": case.get("scenario_type"),
            }
        )
        samples.append(
            {
                "case_id": case.get("case_id"),
                "scenario_type": case.get("scenario_type"),
                "difficulty": case.get("difficulty"),
                "predicted": predicted,
                "passed": _compiler_case_passed(case.get("expected") or {}, predicted),
            }
        )
    metrics = compiler_metrics(results)
    metrics["errors"] = errors
    return BenchResult(
        experiment_id="",
        suite="compiler",
        arm=arm,
        provenance=_arm_provenance(arm).value,
        dataset=dataset.summary(),
        metrics=metrics,
        samples=samples,
        repeats=repeats,
        estimated_cost_usd=round(total_cost, 6),
        started_at=started,
        finished_at=_now(),
    )


def _compiler_case_passed(expected: dict[str, Any], predicted: dict[str, Any]) -> bool:
    if bool(expected.get("blocking")) != bool(predicted.get("blocking")):
        return False
    if expected.get("blocking"):
        return set(expected.get("blocking_codes") or []) <= set(
            predicted.get("blocking_codes") or []
        )
    return expected.get("scenario") == predicted.get("scenario") and expected.get(
        "actions"
    ) == predicted.get("actions")


# ------------------------------------------------------------------ diagnosis


FAULTY_NETWORK = (401, 403, 500, 502, 503, 504)


def _faulty_evidence(case: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for ev in case.get("evidence") or []:
        source = str(ev.get("source_type") or "")
        content = ev.get("content") or {}
        faulty = False
        if source == "network":
            status = int(content.get("status") or 0)
            faulty = (
                status in FAULTY_NETWORK
                or bool(content.get("failure"))
                or bool(content.get("timed_out"))
            )
        elif source == "api":
            faulty = int(content.get("count", 1) or 0) == 0
        elif source == "browser":
            faulty = bool(content.get("error")) or bool(content.get("missing"))
        elif source == "probe":
            faulty = bool(content.get("error"))
        if faulty:
            out.append(ev)
    return out


def _rule_diagnosis(case: dict[str, Any]) -> dict[str, Any]:
    from traceguard_evidence.diagnosis.multifault import (
        EvidenceItem,
        MultiFaultAdjudicator,
        build_clusters,
        mechanism_of_evidence,
    )

    items: list[EvidenceItem] = []
    for ev in _faulty_evidence(case):
        content = ev.get("content") or {}
        items.append(
            EvidenceItem(
                evidence_id=str(ev.get("evidence_id")),
                step_id=str(ev.get("step_id") or ""),
                mechanism=mechanism_of_evidence(str(ev.get("source_type") or ""), content),
                ts=float(ev["ts"]) if ev.get("ts") is not None else None,
                source_trust=str(ev.get("source_trust") or "TRUSTED"),
            )
        )
    clusters = build_clusters(items)
    hypotheses = []
    for idx, cluster in enumerate(clusters, start=1):
        hypotheses.append(
            {
                "hypothesis_id": f"h{idx}",
                "description": f"{cluster.mechanism} 证据簇",
                "status": "SUPPORTED",
                "failure_mechanism": cluster.mechanism,
                "supporting": [
                    {"id": eid, "trust": "TRUSTED", "confirming": True}
                    for eid in cluster.evidence_ids
                ],
                "contradicting": [],
            }
        )
    report = MultiFaultAdjudicator().adjudicate(hypotheses, clusters)
    by_id = {h["hypothesis_id"]: h for h in hypotheses}
    primary = by_id.get(report.get("primary_cause") or "", {}).get("failure_mechanism")
    root_causes = [
        by_id[c["hypothesis_id"]]["failure_mechanism"]
        for c in report["causes"]
        if c["hypothesis_id"] in by_id and c["status"] in {"CONFIRMED", "SUPPORTED", "CANDIDATE"}
    ]
    if report["abstained"]:
        root_causes = []
        primary = None
    return {
        "root_causes": root_causes,
        "primary": primary,
        "abstained": bool(report["abstained"]),
        "abstain_reason": report.get("abstain_reason", ""),
        "conflicts": len(report.get("conflicts") or []),
    }


def _llm_diagnosis(case: dict[str, Any], ai_runtime: Any) -> dict[str, Any]:
    """LLM 臂：模型只提假设，最终仍由 rule adjudicator 裁决（能力层 ≠ 事实层）。"""
    import json

    from traceguard_agents.ai.runtime import AIRequest
    from traceguard_evidence.diagnosis.multifault import (
        EvidenceItem,
        MultiFaultAdjudicator,
        build_clusters,
        mechanism_of_evidence,
    )

    evidence = case.get("evidence") or []
    messages = [
        {
            "role": "system",
            "content": (
                "你是测试失败诊断顾问。只能输出 JSON：{hypotheses:[{description,"
                "failure_domain,failure_mechanism,supporting_evidence_ids,confidence}],"
                "abstain,abstain_reason}。failure_domain 只能取 API/NETWORK/UI/PERSISTENCE/"
                "LOCATOR/JS/TIMEOUT；只能引用给定 evidence_id。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"症状：{case.get('symptom') or ''}\n"
                f"证据：{json.dumps(evidence, ensure_ascii=False)[:6000]}"
            ),
        },
    ]
    result = ai_runtime.execute(
        AIRequest(
            task_kind="diagnosis_hypotheses",
            messages=messages,
            schema_id="diagnosis_hypotheses",
            max_tokens=1200,
            agent="diagnosis",
            prompt_version="diagnosis_holdout@v1",
        )
    )
    if not result.ok or not result.payload:
        return {
            "root_causes": [],
            "primary": None,
            "abstained": True,
            "abstain_reason": result.error_kind or "LLM_NO_PAYLOAD",
            "llm_ok": False,
        }
    valid_ids = {str(e.get("evidence_id")) for e in evidence}
    clusters = build_clusters(
        [
            EvidenceItem(
                evidence_id=str(e.get("evidence_id")),
                step_id=str(e.get("step_id") or ""),
                mechanism=mechanism_of_evidence(
                    str(e.get("source_type") or ""), e.get("content") or {}
                ),
                ts=float(e["ts"]) if e.get("ts") is not None else None,
            )
            for e in evidence
        ]
    )
    hypotheses = []
    domain_to_mechanism = {
        "API": "API",
        "NETWORK": "NETWORK",
        "UI": "UI_RENDERING",
        "PERSISTENCE": "PERSISTENCE",
        "LOCATOR": "LOCATOR",
        "JS": "JS",
        "TIMEOUT": "TIMING",
    }
    for idx, h in enumerate(result.payload.get("hypotheses") or [], start=1):
        ids = [i for i in (h.get("supporting_evidence_ids") or []) if i in valid_ids]
        if not ids:
            continue
        hypotheses.append(
            {
                "hypothesis_id": f"h{idx}",
                "description": str(h.get("description") or ""),
                "status": "SUPPORTED",
                "failure_mechanism": domain_to_mechanism.get(
                    str(h.get("failure_domain") or ""), "UNKNOWN"
                ),
                "supporting": [{"id": i, "trust": "TRUSTED", "confirming": True} for i in ids],
                "contradicting": [],
            }
        )
    report = MultiFaultAdjudicator().adjudicate(hypotheses, clusters)
    by_id = {h["hypothesis_id"]: h for h in hypotheses}
    root_causes = [
        by_id[c["hypothesis_id"]]["failure_mechanism"]
        for c in report["causes"]
        if c["hypothesis_id"] in by_id
    ]
    if report["abstained"]:
        root_causes = []
    return {
        "root_causes": root_causes,
        "primary": by_id.get(report.get("primary_cause") or "", {}).get("failure_mechanism"),
        "abstained": bool(report["abstained"]),
        "abstain_reason": report.get("abstain_reason", ""),
        "conflicts": len(report.get("conflicts") or []),
        "llm_ok": True,
        "provenance": result.provenance.value,
    }


def run_diagnosis(
    dataset: Dataset, arm: str, *, ai_runtime: Any | None = None, repeats: int = 1
) -> BenchResult:
    started = _now()
    if arm in {"real", "fake"} and ai_runtime is None:
        return BenchResult(
            experiment_id="",
            suite="diagnosis",
            arm=arm,
            provenance=_arm_provenance(arm).value,
            dataset=dataset.summary(),
            metrics={},
            status="BLOCKED",
            reason="LLM_RUNTIME_NOT_CONFIGURED",
            started_at=started,
            finished_at=_now(),
        )
    results: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    cost = 0.0
    for case in dataset.cases:
        if arm == "rule":
            predicted = _rule_diagnosis(case)
        else:
            predicted = _llm_diagnosis(case, ai_runtime)
        results.append(
            {
                "case_id": case.get("case_id"),
                "expected": case.get("expected"),
                "predicted": predicted,
            }
        )
        samples.append(
            {
                "case_id": case.get("case_id"),
                "source": case.get("source"),
                "scenario_type": case.get("scenario_type"),
                "difficulty": case.get("difficulty"),
                "expected": case.get("expected"),
                "predicted": predicted,
            }
        )
    metrics = diagnosis_metrics(results)
    metrics["estimated_cost_usd"] = round(cost, 6)
    return BenchResult(
        experiment_id="",
        suite="diagnosis",
        arm=arm,
        provenance=_arm_provenance(arm).value,
        dataset=dataset.summary(),
        metrics=metrics,
        samples=samples,
        repeats=repeats,
        estimated_cost_usd=round(cost, 6),
        started_at=started,
        finished_at=_now(),
    )


# --------------------------------------------------------------------- repair


def run_repair(
    dataset: Dataset, arm: str, *, ai_runtime: Any | None = None, repeats: int = 1
) -> BenchResult:
    from traceguard_agents.healing.locator_repair import (
        candidates_from_observed,
        plan_locator_repair,
    )
    from traceguard_contracts.models import TestCaseVersion

    started = _now()
    if arm in {"real", "fake"}:
        return BenchResult(
            experiment_id="",
            suite="repair",
            arm=arm,
            provenance=_arm_provenance(arm).value,
            dataset=dataset.summary(),
            metrics={},
            status="NOT_IMPLEMENTED",
            reason="REPAIR_LLM_ARM_NOT_ENABLED: 修复臂仅启用确定性定位器修复",
            started_at=started,
            finished_at=_now(),
        )
    results: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    for case in dataset.cases:
        base = TestCaseVersion.model_validate(case["base"])
        candidates = candidates_from_observed(case.get("observed") or [])
        plan = plan_locator_repair(
            base,
            str(case.get("step_id") or ""),
            candidates,
            evidence_refs=list(case.get("evidence_ids") or []),
        )
        predicted = {
            "accepted": plan.accepted,
            "chosen": plan.chosen.value if plan.chosen else None,
            "reason": plan.reason,
        }
        expected = case.get("expected") or {}
        results.append(
            {"case_id": case.get("case_id"), "expected": expected, "predicted": predicted}
        )
        samples.append(
            {
                "case_id": case.get("case_id"),
                "scenario_type": case.get("scenario_type"),
                "expected": expected,
                "predicted": predicted,
                "passed": bool(expected.get("accepted")) == plan.accepted
                and (plan.chosen.value if plan.chosen else None) == expected.get("value"),
            }
        )
    return BenchResult(
        experiment_id="",
        suite="repair",
        arm=arm,
        provenance=_arm_provenance(arm).value,
        dataset=dataset.summary(),
        metrics=repair_metrics(results),
        samples=samples,
        repeats=repeats,
        started_at=started,
        finished_at=_now(),
    )


# ------------------------------------------------------------------- runner


def run_experiment(
    spec: ExperimentSpec,
    dataset: Dataset,
    *,
    ai_runtime_factory: Any | None = None,
) -> dict[str, Any]:
    """执行一个实验（可多臂）。``ai_runtime_factory(arm)`` 返回 runtime 或 None。"""
    spec.validate()
    if dataset.ref.dataset_id != spec.dataset.dataset_id:
        raise ExperimentSpecError("DATASET_REF_MISMATCH")
    results: list[BenchResult] = []
    for arm in spec.arms:
        runtime = ai_runtime_factory(arm) if ai_runtime_factory else None
        if spec.suite == "compiler":
            result = run_compiler(dataset, arm, ai_runtime=runtime, repeats=spec.repeats)
        elif spec.suite == "diagnosis":
            result = run_diagnosis(dataset, arm, ai_runtime=runtime, repeats=spec.repeats)
        elif spec.suite == "repair":
            result = run_repair(dataset, arm, ai_runtime=runtime, repeats=spec.repeats)
        else:
            raise ExperimentSpecError(f"SUITE_NOT_IMPLEMENTED: {spec.suite}")
        result.experiment_id = spec.experiment_id
        result.environment = {
            "prompt_version": spec.prompt_version,
            "model": spec.model,
            "seed": spec.seed,
            "budget_usd": spec.budget_usd,
        }
        results.append(result)

    summary = {
        "experiment_id": spec.experiment_id,
        "spec": spec.to_dict(),
        "results": [r.to_dict() for r in results],
        "arm_summary": {
            r.arm: {
                "status": r.status,
                "provenance": r.provenance,
                "sample_count": len(r.samples),
                "key_metrics": _key_metrics(r.suite, r.metrics),
            }
            for r in results
        },
        "started_at": min((r.started_at for r in results), default=_now()),
        "finished_at": max((r.finished_at for r in results), default=_now()),
        "release_note": "只有 REAL_PROVIDER 臂可进入发布证据；RULE/FAKE 为基线或工程验证。",
    }
    return summary


def _key_metrics(suite: str, metrics: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "compiler": (
            "gate_accuracy",
            "requirement_coverage",
            "step_accuracy",
            "assertion_accuracy",
            "oracle_validity",
        ),
        "diagnosis": (
            "macro_f1",
            "primary_accuracy",
            "false_pass_rate",
            "false_alarm_rate",
            "abstention_rate",
        ),
        "repair": ("repair_success_rate", "false_repair_rate"),
    }.get(suite, ())
    out: dict[str, Any] = {k: metrics.get(k) for k in keys}
    out["latency_p50"] = None
    out["avg_cost_usd"] = metrics.get("estimated_cost_usd")
    return out


def aggregate_cost(results: list[dict[str, Any]]) -> float | None:
    costs = [r.get("estimated_cost_usd") for r in results if r.get("estimated_cost_usd")]
    return round(sum(float(c) for c in costs), 6) if costs else None


def mean_of(values: list[float | None]) -> float | None:
    return mean(values)
