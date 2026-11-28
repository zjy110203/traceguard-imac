"""RUN-020 WP3：多根因裁决（簇化 / 独立支持 / 冲突 / 弃权 / 主因排序）。"""

from __future__ import annotations

from traceguard_evidence.diagnosis.multifault import (
    ABSTAIN_CONFLICT,
    ABSTAIN_INSUFFICIENT_INDEPENDENCE,
    ABSTAIN_NO_EVIDENCE,
    ABSTAIN_TIME_UNALIGNED,
    EvidenceItem,
    MultiFaultAdjudicator,
    abstain_from_engine,
    build_clusters,
    mechanism_of_evidence,
)


def _hyp(
    hid: str,
    mechanism: str,
    support: list[str],
    *,
    status: str = "CONFIRMED",
    trust: str = "TRUSTED",
    contra: list[str] | None = None,
) -> dict:
    return {
        "hypothesis_id": hid,
        "description": f"{mechanism} 故障",
        "status": status,
        "failure_mechanism": mechanism,
        "supporting": [{"id": i, "trust": trust, "confirming": True} for i in support],
        "contradicting": [{"id": i, "trust": trust} for i in (contra or [])],
    }


def test_mechanism_mapping_is_conservative() -> None:
    assert mechanism_of_evidence("network", {"status": 500}) == "API"
    assert mechanism_of_evidence("network", {"status": 403}) == "AUTHORIZATION"
    assert mechanism_of_evidence("network", {"failure": True}) == "NETWORK"
    assert mechanism_of_evidence("api", {}) == "PERSISTENCE"
    assert mechanism_of_evidence("browser", {"source_ref": "dom_snapshot"}) == "UI_RENDERING"
    assert mechanism_of_evidence("browser", {"source_ref": "console_log"}) == "JS"
    assert mechanism_of_evidence("probe", {}) == "UNKNOWN"


def test_single_fault_single_cluster() -> None:
    clusters = build_clusters(
        [
            EvidenceItem("e1", "s1", "API", ts=100.0, source_trust="TRUSTED"),
            EvidenceItem("e2", "s1", "API", ts=100.5, source_trust="TRUSTED"),
        ]
    )
    assert len(clusters) == 1
    assert clusters[0].evidence_ids == ["e1", "e2"]


def test_two_faults_two_clusters() -> None:
    clusters = build_clusters(
        [
            EvidenceItem("e1", "s1", "API", ts=100.0),
            EvidenceItem("e2", "s4", "LOCATOR", ts=101.0),
        ]
    )
    assert {c.mechanism for c in clusters} == {"API", "LOCATOR"}


def test_duplicate_evidence_is_deduplicated() -> None:
    clusters = build_clusters(
        [
            EvidenceItem("e1", "s1", "API", ts=100.0),
            EvidenceItem("e1", "s1", "API", ts=100.0),
        ]
    )
    assert clusters[0].evidence_ids == ["e1"]
    assert clusters[0].independent_sources == 1


def test_time_window_splits_clusters() -> None:
    clusters = build_clusters(
        [
            EvidenceItem("e1", "s1", "API", ts=100.0),
            EvidenceItem("e2", "s1", "API", ts=200.0),
        ]
    )
    assert len(clusters) == 2


def test_primary_cause_prefers_product_mechanism() -> None:
    clusters = build_clusters(
        [
            EvidenceItem("e1", "s1", "API", ts=1.0),
            EvidenceItem("e2", "s2", "LOCATOR", ts=2.0),
        ]
    )
    report = MultiFaultAdjudicator().adjudicate(
        [_hyp("h_locator", "LOCATOR", ["e2"]), _hyp("h_api", "API", ["e1"])], clusters
    )
    assert report["primary_cause"] == "h_api"
    assert report["secondary_causes"] == ["h_locator"]
    assert report["abstained"] is False


def test_duplicate_support_does_not_inflate_rank() -> None:
    clusters = build_clusters(
        [
            EvidenceItem("e1", "s1", "LOCATOR", ts=1.0),
            EvidenceItem("e2", "s1", "API", ts=1.0),
        ]
    )
    # locator 有两条重复证据，api 只有一条独立证据：独立支持数应相等，
    # 排序回落到机制优先级 → API 优先。
    report = MultiFaultAdjudicator().adjudicate(
        [_hyp("h_loc", "LOCATOR", ["e1", "e1"]), _hyp("h_api", "API", ["e2"])], clusters
    )
    causes = {c["hypothesis_id"]: c for c in report["causes"]}
    assert causes["h_loc"]["independent_support"] == 1
    assert causes["h_loc"]["duplicate_support"] == 1
    assert report["primary_cause"] == "h_api"


def test_conflict_between_exclusive_mechanisms_abstains() -> None:
    clusters = build_clusters([EvidenceItem("e1", "s1", "LOCATOR", ts=1.0)])
    report = MultiFaultAdjudicator().adjudicate(
        [
            _hyp("h_loc", "LOCATOR", ["e1"], status="SUPPORTED"),
            _hyp("h_ui", "UI_RENDERING", ["e1"], status="SUPPORTED"),
        ],
        clusters,
    )
    assert report["conflicts"], "互斥机制共享证据必须记录冲突"
    assert report["abstained"] is True
    assert report["abstain_reason"] == ABSTAIN_CONFLICT
    assert report["primary_cause"] is None


def test_no_evidence_abstains() -> None:
    report = MultiFaultAdjudicator().adjudicate([], [])
    assert report["abstain_reason"] == ABSTAIN_NO_EVIDENCE


def test_all_duplicate_support_abstains() -> None:
    report = MultiFaultAdjudicator().adjudicate([_hyp("h1", "API", [])], [])
    assert report["abstain_reason"] in {
        ABSTAIN_INSUFFICIENT_INDEPENDENCE,
        ABSTAIN_NO_EVIDENCE,
    }


def test_time_unaligned_support_abstains() -> None:
    report = MultiFaultAdjudicator().adjudicate([_hyp("h1", "API", ["e1"], trust="POST_HOC")], [])
    assert report["abstain_reason"] == ABSTAIN_TIME_UNALIGNED


def test_contradicted_hypothesis_is_not_primary() -> None:
    clusters = build_clusters([EvidenceItem("e1", "s1", "API", ts=1.0)])
    report = MultiFaultAdjudicator().adjudicate(
        [_hyp("h1", "API", ["e1"], status="CONTRADICTED")], clusters
    )
    assert report["primary_cause"] is None
    assert report["abstained"] is True


def test_confirmed_beats_supported() -> None:
    clusters = build_clusters(
        [
            EvidenceItem("e1", "s1", "LOCATOR", ts=1.0),
            EvidenceItem("e2", "s2", "API", ts=1.0),
        ]
    )
    report = MultiFaultAdjudicator().adjudicate(
        [
            _hyp("h_loc", "LOCATOR", ["e1"], status="CONFIRMED"),
            _hyp("h_api", "API", ["e2"], status="SUPPORTED"),
        ],
        clusters,
    )
    assert report["primary_cause"] == "h_loc"


def test_ordering_is_deterministic() -> None:
    clusters = build_clusters(
        [EvidenceItem("e1", "s1", "API", ts=1.0), EvidenceItem("e2", "s2", "API", ts=1.0)]
    )
    hyps = [_hyp("h_b", "API", ["e2"]), _hyp("h_a", "API", ["e1"])]
    first = MultiFaultAdjudicator().adjudicate(hyps, clusters)
    second = MultiFaultAdjudicator().adjudicate(list(reversed(hyps)), clusters)
    assert first["primary_cause"] == second["primary_cause"] == "h_a"


def test_abstain_from_engine_mapping() -> None:
    assert abstain_from_engine({"outcome": "CONFIRMED"}) == ""
    assert (
        abstain_from_engine({"outcome": "INCONCLUSIVE", "unresolved_conflicts": ["h1"]})
        == ABSTAIN_CONFLICT
    )
    assert abstain_from_engine({"outcome": "INCONCLUSIVE", "hypotheses": []}) == (
        ABSTAIN_NO_EVIDENCE
    )
