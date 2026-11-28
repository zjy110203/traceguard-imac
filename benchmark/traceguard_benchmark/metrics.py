"""统一指标（WP5-T3）：可手算、0 分母显式 None、不美化负结果。

口径：
- 所有比率在分母为 0 时返回 ``None``（不是 0），报告中显示为 ``NOT_MEASURED``；
- 多标签指标按标签集合计算，macro-F1 先按标签求再平均；
- 未执行的指标（如需要真实浏览器/人工评审的）一律 ``None``，不得用近似值填充。
"""

from __future__ import annotations

from typing import Any


def safe_div(num: float, den: float) -> float | None:
    if not den:
        return None
    return round(num / den, 4)


def lcs_length(a: list[str], b: list[str]) -> int:
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b, start=1):
            cur.append(prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1]))
        prev = cur
    return prev[-1]


def sequence_similarity(a: list[str], b: list[str]) -> float | None:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return round(lcs_length(a, b) / max(len(a), len(b)), 4)


def jaccard(a: list[str] | set[str], b: list[str] | set[str]) -> float | None:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return round(len(sa & sb) / len(sa | sb), 4)


def mean(values: list[float | None]) -> float | None:
    usable = [v for v in values if v is not None]
    if not usable:
        return None
    return round(sum(usable) / len(usable), 4)


# ------------------------------------------------------------------- compiler


def compiler_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    """results[i] = {case_id, expected, predicted, difficulty, scenario_type}"""
    step_scores: list[float | None] = []
    assertion_scores: list[float | None] = []
    gate_hits: list[float] = []
    coverage_scores: list[float] = []
    oracle_ok: list[float] = []
    by_difficulty: dict[str, list[float | None]] = {}
    failures: list[dict[str, Any]] = []
    blocking_correct = 0
    blocking_total = 0

    for r in results:
        expected = r.get("expected") or {}
        predicted = r.get("predicted") or {}
        exp_blocking = bool(expected.get("blocking"))
        pred_blocking = bool(predicted.get("blocking"))
        blocking_total += 1
        if exp_blocking == pred_blocking:
            blocking_correct += 1
            gate_hits.append(1.0)
        else:
            gate_hits.append(0.0)
            failures.append(
                {
                    "case_id": r.get("case_id"),
                    "kind": "GATE_MISMATCH",
                    "expected_blocking": exp_blocking,
                    "predicted_blocking": pred_blocking,
                    "predicted_codes": predicted.get("blocking_codes"),
                }
            )
        if exp_blocking:
            step_scores.append(None)
            assertion_scores.append(None)
            coverage_scores.append(None)
            oracle_ok.append(None)
            continue
        step = sequence_similarity(
            list(expected.get("actions") or []), list(predicted.get("actions") or [])
        )
        step_scores.append(step)
        if step is not None and step < 0.8:
            failures.append(
                {"case_id": r.get("case_id"), "kind": "STEP_MISMATCH", "score": step}
            )
        assertion = jaccard(
            list(expected.get("assertion_kinds") or []),
            list(predicted.get("assertion_kinds") or []),
        )
        assertion_scores.append(assertion)
        coverage_parts = [
            1.0 if expected.get("scenario") == predicted.get("scenario") else 0.0,
            1.0 if (expected.get("page_id") or None) == (predicted.get("page_id") or None) else 0.0,
        ]
        coverage_scores.append(sum(coverage_parts) / len(coverage_parts))
        oracle_ok.append(1.0 if predicted.get("oracle_valid") else 0.0)
        bucket = str(r.get("difficulty") or "unknown")
        by_difficulty.setdefault(bucket, []).append(step)

    return {
        "cases": len(results),
        "gate_accuracy": safe_div(blocking_correct, blocking_total),
        "requirement_coverage": mean(coverage_scores),
        "step_accuracy": mean(step_scores),
        "assertion_accuracy": mean(assertion_scores),
        "oracle_validity": mean(oracle_ok),
        "executability_rate": None,  # 需要真实浏览器回放，见 e2e suite
        "human_edit_rate": None,  # 需要人工审核 diff，未评审时为 NOT_MEASURED
        "step_accuracy_by_difficulty": {
            k: mean(v) for k, v in sorted(by_difficulty.items())
        },
        "failures": failures[:50],
        "failure_count": len(failures),
    }


# ------------------------------------------------------------------ diagnosis


def _label_set(items: list[str]) -> set[str]:
    return {i for i in items if i}


def diagnosis_metrics(
    results: list[dict[str, Any]], *, labels: list[str] | None = None
) -> dict[str, Any]:
    """results[i] = {case_id, expected:{root_causes, primary, abstain}, predicted:{...}}"""
    label_space = set(labels or [])
    for r in results:
        label_space |= _label_set((r.get("expected") or {}).get("root_causes") or [])
        label_space |= _label_set((r.get("predicted") or {}).get("root_causes") or [])
    per_label: dict[str, dict[str, Any]] = {}
    for label in sorted(label_space):
        tp = fp = fn = tn = 0
        for r in results:
            exp = _label_set((r.get("expected") or {}).get("root_causes") or [])
            pred = _label_set((r.get("predicted") or {}).get("root_causes") or [])
            in_exp, in_pred = label in exp, label in pred
            if in_exp and in_pred:
                tp += 1
            elif in_pred:
                fp += 1
            elif in_exp:
                fn += 1
            else:
                tn += 1
        precision = safe_div(tp, tp + fp)
        recall = safe_div(tp, tp + fn)
        f1 = (
            None
            if precision is None or recall is None or (precision + recall) == 0
            else round(2 * precision * recall / (precision + recall), 4)
        )
        per_label[label] = {
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": precision, "recall": recall, "f1": f1,
        }

    primary_hits = [
        1
        for r in results
        if (r.get("expected") or {}).get("primary")
        and (r.get("expected") or {}).get("primary")
        == (r.get("predicted") or {}).get("primary")
    ]
    expected_positive = [r for r in results if (r.get("expected") or {}).get("root_causes")]
    abstained_expected_positive = [
        r
        for r in expected_positive
        if (r.get("predicted") or {}).get("abstained")
    ]
    false_pass = [
        r
        for r in results
        if (r.get("expected") or {}).get("root_causes")
        and not (r.get("predicted") or {}).get("root_causes")
        and not (r.get("predicted") or {}).get("abstained")
    ]
    false_alarm = [
        r
        for r in results
        if not (r.get("expected") or {}).get("root_causes")
        and (r.get("predicted") or {}).get("root_causes")
    ]
    per_label_f1 = [v["f1"] for v in per_label.values() if v["f1"] is not None]
    return {
        "cases": len(results),
        "macro_f1": mean(per_label_f1),
        "per_label": per_label,
        "primary_accuracy": safe_div(len(primary_hits), len(expected_positive)),
        "false_pass_rate": safe_div(len(false_pass), len(results)),
        "false_alarm_rate": safe_div(len(false_alarm), len(results)),
        "abstention_rate": safe_div(len(abstained_expected_positive), len(expected_positive)),
        "calibration": None,  # 需要概率输出与分箱，规则臂不提供
        "evidence_attribution_accuracy": None,  # 需要逐条证据归因标注
        "false_pass_cases": [r.get("case_id") for r in false_pass][:20],
        "false_alarm_cases": [r.get("case_id") for r in false_alarm][:20],
    }


# --------------------------------------------------------------------- repair


def repair_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    """results[i] = {case_id, expected:{accepted,value}, predicted:{accepted,chosen}}"""
    applicable = [
        r for r in results if (r.get("expected") or {}).get("accepted") is True
    ]
    predicted_accept = [r for r in results if (r.get("predicted") or {}).get("accepted")]
    correct = [
        r
        for r in results
        if (r.get("predicted") or {}).get("accepted")
        and (
            (r.get("predicted") or {}).get("chosen")
            == (r.get("expected") or {}).get("value")
        )
    ]
    missed = [
        r
        for r in applicable
        if not (r.get("predicted") or {}).get("accepted")
    ]
    wrong = [
        r
        for r in predicted_accept
        if not (r.get("expected") or {}).get("accepted")
        or (r.get("predicted") or {}).get("chosen")
        != (r.get("expected") or {}).get("value")
    ]
    return {
        "cases": len(results),
        "repair_success_rate": safe_div(len(correct), len(applicable)),
        "false_repair_rate": safe_div(len(wrong), len(predicted_accept)),
        "regression_pass_rate": None,  # 需要真实回归 Run
        "rollback_rate": None,
        "human_acceptance_rate": None,
        "stability": None,
        "missed_cases": [r.get("case_id") for r in missed][:20],
        "wrong_cases": [r.get("case_id") for r in wrong][:20],
    }


def not_measured(value: Any) -> Any:
    return "NOT_MEASURED" if value is None else value
