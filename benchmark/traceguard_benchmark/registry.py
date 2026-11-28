"""数据集注册与 manifest 守卫（WP5-T1）：加载前校验，篡改即拒绝。

为什么需要：Benchmark 的结论只有在"数据集冻结 + 逐条可核验"时才可信。
- 每条样本记录 SHA-256，manifest 汇总；
- 任何一条被改写/删除 → 立即失败（exit 2），不产生半份结果；
- 数据集版本、Holdout 标识、评测口径都写进 manifest，报告可追溯。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MANIFEST_NAME = "manifest.json"
CASES_NAME = "cases.jsonl"
SUPPORTED_SUITES = ("compiler", "diagnosis", "repair", "e2e")
REQUIRED_ARMS = ("rule",)


class DatasetIntegrityError(Exception):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ExperimentSpecError(Exception):
    pass


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class DatasetRef:
    dataset_id: str
    version: str
    manifest_sha256: str
    path: str
    holdout: bool = True
    case_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "version": self.version,
            "manifest_sha256": self.manifest_sha256,
            "path": self.path,
            "holdout": self.holdout,
            "case_count": self.case_count,
        }


@dataclass
class Dataset:
    ref: DatasetRef
    cases: list[dict[str, Any]] = field(default_factory=list)
    evaluation_policy: dict[str, Any] = field(default_factory=dict)
    suite: str = ""
    scenarios: list[str] = field(default_factory=list)

    def case_ids(self) -> list[str]:
        return [str(c.get("case_id")) for c in self.cases]

    def summary(self) -> dict[str, Any]:
        return {
            "dataset_id": self.ref.dataset_id,
            "version": self.ref.version,
            "case_count": len(self.cases),
            "holdout": self.ref.holdout,
            "suite": self.suite,
            "scenarios": list(self.scenarios),
            "evaluation_policy": dict(self.evaluation_policy),
        }


def compute_manifest_digest(case_hashes: dict[str, str], meta: dict[str, Any]) -> str:
    payload = {"cases": dict(sorted(case_hashes.items())), "meta": meta}
    return sha256_text(canonical_json(payload))


def load_dataset(path: str | Path, *, suite: str = "") -> Dataset:
    root = Path(path)
    manifest_path = root / MANIFEST_NAME
    cases_path = root / CASES_NAME
    if not manifest_path.exists() or not cases_path.exists():
        raise DatasetIntegrityError(f"DATASET_INCOMPLETE: {root}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DatasetIntegrityError(f"MANIFEST_INVALID_JSON: {exc}") from exc

    expected_hashes = dict(manifest.get("cases") or {})
    case_hashes: dict[str, str] = {}
    cases: list[dict[str, Any]] = []
    for lineno, line in enumerate(cases_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetIntegrityError(f"CASE_INVALID_JSON: line {lineno}: {exc}") from exc
        case_id = str(case.get("case_id") or "")
        if not case_id:
            raise DatasetIntegrityError(f"CASE_ID_MISSING: line {lineno}")
        if case_id in case_hashes:
            raise DatasetIntegrityError(f"CASE_ID_DUPLICATE: {case_id}")
        case_hashes[case_id] = sha256_text(canonical_json(case))
        cases.append(case)

    missing = sorted(set(expected_hashes) - set(case_hashes))
    extra = sorted(set(case_hashes) - set(expected_hashes))
    if missing or extra:
        raise DatasetIntegrityError(
            "DATASET_CASE_SET_MISMATCH",
            details={"missing": missing[:10], "extra": extra[:10]},
        )
    mismatched = [cid for cid, digest in case_hashes.items() if expected_hashes[cid] != digest]
    if mismatched:
        raise DatasetIntegrityError(
            "DATASET_TAMPERED", details={"cases": mismatched[:10]}
        )
    meta = {
        "dataset_id": manifest.get("dataset_id"),
        "version": manifest.get("version"),
        "suite": manifest.get("suite"),
        "holdout": manifest.get("holdout"),
    }
    digest = compute_manifest_digest(case_hashes, meta)
    if digest != manifest.get("manifest_sha256"):
        raise DatasetIntegrityError(
            "MANIFEST_DIGEST_MISMATCH", details={"expected": manifest.get("manifest_sha256"),
                                                  "actual": digest}
        )
    ref = DatasetRef(
        dataset_id=str(manifest.get("dataset_id") or ""),
        version=str(manifest.get("version") or ""),
        manifest_sha256=digest,
        path=str(root),
        holdout=bool(manifest.get("holdout", True)),
        case_count=len(cases),
    )
    return Dataset(
        ref=ref,
        cases=cases,
        evaluation_policy=dict(manifest.get("evaluation_policy") or {}),
        suite=str(manifest.get("suite") or suite),
        scenarios=list(manifest.get("scenarios") or []),
    )


def write_dataset(
    path: str | Path,
    *,
    dataset_id: str,
    version: str,
    suite: str,
    cases: list[dict[str, Any]],
    evaluation_policy: dict[str, Any],
    holdout: bool = True,
    scenarios: list[str] | None = None,
    notes: str = "",
) -> DatasetRef:
    """生成数据集与 manifest（仅供数据准备脚本使用；CI 只读）。"""
    root = Path(path)
    root.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    hashes: dict[str, str] = {}
    for case in cases:
        text = canonical_json(case)
        lines.append(text)
        hashes[str(case["case_id"])] = sha256_text(text)
    (root / CASES_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
    meta = {
        "dataset_id": dataset_id,
        "version": version,
        "suite": suite,
        "holdout": holdout,
    }
    digest = compute_manifest_digest(hashes, meta)
    manifest = {
        **meta,
        "case_count": len(cases),
        "scenarios": scenarios or sorted({str(c.get("scenario_type") or "") for c in cases}),
        "evaluation_policy": evaluation_policy,
        "cases": dict(sorted(hashes.items())),
        "manifest_sha256": digest,
        "notes": notes,
        "frozen": True,
    }
    (root / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return DatasetRef(
        dataset_id=dataset_id,
        version=version,
        manifest_sha256=digest,
        path=str(root),
        holdout=holdout,
        case_count=len(cases),
    )


@dataclass(frozen=True)
class ExperimentSpec:
    experiment_id: str
    suite: str
    dataset: DatasetRef
    arms: tuple[str, ...]
    repeats: int = 1
    budget_usd: float = 0.0
    seed: int = 20261128
    prompt_version: str = ""
    model: str = ""

    def validate(self) -> None:
        if self.suite not in SUPPORTED_SUITES:
            raise ExperimentSpecError(f"UNSUPPORTED_SUITE: {self.suite}")
        if not self.arms:
            raise ExperimentSpecError("ARMS_REQUIRED")
        if not any(arm in REQUIRED_ARMS for arm in self.arms):
            raise ExperimentSpecError("RULE_ARM_REQUIRED: 缺少确定性基线臂，结果不可比较")
        if self.repeats < 1 or self.repeats > 10:
            raise ExperimentSpecError("REPEATS_OUT_OF_RANGE")
        if self.budget_usd < 0:
            raise ExperimentSpecError("NEGATIVE_BUDGET")

    def to_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "suite": self.suite,
            "dataset": self.dataset.to_dict(),
            "arms": list(self.arms),
            "repeats": self.repeats,
            "budget_usd": self.budget_usd,
            "seed": self.seed,
            "prompt_version": self.prompt_version,
            "model": self.model,
        }


def default_dataset_dir(suite: str) -> Path:
    root = Path(__file__).resolve().parents[1] / "datasets"
    mapping = {
        "compiler": "compiler-holdout-v1",
        "diagnosis": "diagnosis-holdout-v3",
        "repair": "repair-holdout-v1",
    }
    if suite not in mapping:
        raise DatasetIntegrityError(f"NO_DATASET_FOR_SUITE: {suite}")
    return root / mapping[suite]
