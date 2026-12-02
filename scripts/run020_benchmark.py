"""RUN-020 WP5：统一 Benchmark 入口。

用法：
    .venv/bin/python scripts/run020_benchmark.py --suite all --arms rule --repeats 1 --budget-usd 0
    .venv/bin/python scripts/run020_benchmark.py --suite compiler --arms rule,real --budget-usd 0.5
    .venv/bin/python scripts/run020_benchmark.py --suite diagnosis --arms rule,fake

输出：``docs/assets/run020-bench/<experiment_id>/{result.json,report.md}``
退出码：0 成功；2 数据集被篡改/规格非法；3 真实臂因缺凭据 BLOCKED。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for path in (
    ROOT / "benchmark",
    ROOT / "packages" / "core",
    ROOT / "packages" / "contracts",
    ROOT / "packages" / "agents",
    ROOT / "packages" / "evidence",
    ROOT / "apps" / "api",
):
    sys.path.insert(0, str(path))

from traceguard_benchmark.metrics import not_measured  # noqa: E402
from traceguard_benchmark.registry import (  # noqa: E402
    DatasetIntegrityError,
    ExperimentSpec,
    ExperimentSpecError,
    default_dataset_dir,
    load_dataset,
)
from traceguard_benchmark.unified import run_experiment  # noqa: E402

SUITES = ("compiler", "diagnosis", "repair", "all")


def _now_id(suite: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"run020-{suite}-{stamp}"


def _build_runtime(arm: str) -> Any | None:
    if arm == "rule":
        return None
    os.environ.setdefault("TG_ENVIRONMENT", "local")
    if arm == "fake":
        os.environ["TG_LLM_FAKE"] = "1"
    # RUN-021 WP2：plan 臂使用真实 Provider 的 Plan-then-Act 模式（与 real 同凭据）。
    os.environ["TG_LLM_PROVIDER"] = "fake" if arm == "fake" else "deepseek"
    from traceguard_core.config import get_settings, reset_settings_cache

    reset_settings_cache()
    settings = get_settings()
    if arm in {"real", "plan"} and not getattr(settings, "deepseek_api_key", ""):
        return None
    from traceguard_agents.ai.runtime import build_ai_runtime

    return build_ai_runtime(settings, root_dir=str(ROOT))


def _fmt(value: Any) -> str:
    if value is None:
        return "NOT_MEASURED"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def render_report(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"# RUN-020 Benchmark：{summary['experiment_id']}")
    lines.append("")
    spec = summary["spec"]
    dataset = spec["dataset"]
    lines.append("## 实验规格")
    lines.append("")
    lines.append(f"- suite：`{spec['suite']}`")
    lines.append(
        f"- 数据集：`{dataset['dataset_id']}@{dataset['version']}`"
        f"（{dataset['case_count']} 条，holdout={dataset['holdout']}）"
    )
    lines.append(f"- manifest SHA-256：`{dataset['manifest_sha256']}`")
    lines.append(
        f"- arms：`{', '.join(spec['arms'])}`；repeats={spec['repeats']}；"
        f"budget={spec['budget_usd']} USD"
    )
    lines.append(f"- 开始：{summary['started_at']}；结束：{summary['finished_at']}")
    lines.append("")
    lines.append("## 结果概览")
    lines.append("")
    lines.append("| arm | provenance | 状态 | 样本数 | 关键指标 |")
    lines.append("|---|---|---|---|---|")
    for arm, item in summary["arm_summary"].items():
        key = "；".join(
            f"{k}={_fmt(v)}" for k, v in item["key_metrics"].items() if k != "latency_p50"
        )
        lines.append(
            f"| {arm} | {item['provenance']} | {item['status']} | {item['sample_count']} | {key} |"
        )
    lines.append("")
    for result in summary["results"]:
        lines.append(f"## 明细：{result['arm']}（{result['provenance']}）")
        lines.append("")
        if result["status"] != "COMPLETED":
            lines.append(f"- 状态：**{result['status']}**；原因：{result['reason']}")
            lines.append("")
            continue
        metrics = result["metrics"]
        lines.append("| 指标 | 值 |")
        lines.append("|---|---|")
        for key, value in metrics.items():
            if isinstance(value, (dict, list)):
                continue
            lines.append(f"| {key} | {_fmt(not_measured(value))} |")
        if metrics.get("step_accuracy_by_difficulty"):
            lines.append("")
            lines.append("按难度分层：")
            for level, value in metrics["step_accuracy_by_difficulty"].items():
                lines.append(f"- {level}: {_fmt(value)}")
        failures = metrics.get("failures") or metrics.get("false_pass_cases") or []
        if failures:
            lines.append("")
            lines.append("失败样本（前 10）：")
            for item in failures[:10]:
                lines.append(f"- `{item}`")
        lines.append("")
    lines.append("## 说明")
    lines.append("")
    lines.append(f"- {summary['release_note']}")
    lines.append("- 0 分母指标显示 NOT_MEASURED，不用 0 冒充。")
    lines.append("- 报告不含 Ground Truth 正文，只含失败样本 ID。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RUN-020 unified benchmark")
    parser.add_argument("--suite", default="all", choices=SUITES)
    parser.add_argument("--arms", default="rule")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--budget-usd", type=float, default=0.0)
    parser.add_argument("--dataset", default="")
    parser.add_argument("--out", default=str(ROOT / "docs" / "assets" / "run020-bench"))
    parser.add_argument("--experiment-id", default="")
    args = parser.parse_args(argv)

    arms = tuple(a.strip() for a in args.arms.split(",") if a.strip())
    suites = ["compiler", "diagnosis", "repair"] if args.suite == "all" else [args.suite]
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    has_blocked_real = False

    for suite in suites:
        dataset_dir = Path(args.dataset) if args.dataset else default_dataset_dir(suite)
        try:
            dataset = load_dataset(dataset_dir, suite=suite)
        except DatasetIntegrityError as exc:
            print(
                json.dumps(
                    {"error": "DATASET_INTEGRITY", "detail": exc.message, "details": exc.details},
                    ensure_ascii=False,
                )
            )
            return 2
        experiment_id = args.experiment_id or _now_id(suite)
        spec = ExperimentSpec(
            experiment_id=experiment_id,
            suite=suite,
            dataset=dataset.ref,
            arms=arms,
            repeats=args.repeats,
            budget_usd=args.budget_usd,
        )
        try:
            summary = run_experiment(spec, dataset, ai_runtime_factory=_build_runtime)
        except ExperimentSpecError as exc:
            print(json.dumps({"error": "EXPERIMENT_SPEC", "detail": str(exc)}, ensure_ascii=False))
            return 2
        target = out_root / f"{experiment_id}-{suite}"
        target.mkdir(parents=True, exist_ok=True)
        (target / "result.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (target / "report.md").write_text(render_report(summary), encoding="utf-8")
        for result in summary["results"]:
            if result["arm"] == "real" and result["status"] == "BLOCKED":
                has_blocked_real = True
        print(
            json.dumps(
                {
                    "suite": suite,
                    "experiment_id": experiment_id,
                    "arms": {
                        r["arm"]: {
                            "status": r["status"],
                            "key_metrics": summary["arm_summary"][r["arm"]]["key_metrics"],
                        }
                        for r in summary["results"]
                    },
                    "report": str(target / "report.md"),
                },
                ensure_ascii=False,
            )
        )
    return 3 if has_blocked_real else 0


if __name__ == "__main__":
    raise SystemExit(main())
