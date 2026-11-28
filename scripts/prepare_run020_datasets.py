"""RUN-020 WP5：生成冻结数据集与 manifest（数据准备脚本，CI 只读）。

用法：
    .venv/bin/python scripts/prepare_run020_datasets.py

生成：
- benchmark/datasets/compiler-holdout-v1（40 条）
- benchmark/datasets/diagnosis-holdout-v3（64 条 = 56 故障 + 8 无故障基线）
- benchmark/datasets/repair-holdout-v1（24 条 = 3 类 × 8）

Ground Truth 由场景规格手写（不是从实现反推），因此可用于评估实现。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmark"))
sys.path.insert(0, str(ROOT / "packages" / "core"))
sys.path.insert(0, str(ROOT / "packages" / "contracts"))

from traceguard_benchmark.registry import default_dataset_dir, write_dataset  # noqa: E402

# ---------------------------------------------------------------- compiler set

LOGIN_SUCCESS = [
    "用户登录成功。",
    "输入正确用户名和密码，点击登录，页面提示登录成功。",
    "已注册用户能够成功登录。",
    "正常登录：账号密码正确时登录成功。",
    "点击登录按钮后显示登录成功提示。",
]
LOGIN_FAILURE = [
    "错误密码时显示错误提示。",
    "用户输入错误的密码登录失败。",
    "密码错误时页面提示登录失败。",
    "使用错误密码点击登录，界面显示错误信息。",
    "输入错误凭证时登录会被拒绝并提示登录失败。",
]
CREATE = [
    "用户可以创建项目。",
    "用户能够新建项目并看到创建成功提示。",
    "填写项目名称和描述，点击创建，项目创建成功。",
    "在新建项目页面创建一个项目并看到成功提示。",
    "创建项目后应该显示创建成功。",
    "新建项目成功后提示项目创建成功。",
    "用户必须能够成功创建一个项目。",
    "填写名称后点击创建按钮，项目创建成功。",
]
LIST = [
    "项目列表应该显示所有项目",
    "打开项目列表后应该能看到项目表格",
    "项目列表必须显示项目行或空状态",
    "项目页应该显示项目列表",
    "查看项目列表时应该显示页面标题",
    "项目列表页必须显示列表容器",
]
AUTHORIZATION = [
    "未登录用户不能访问管理页面。",
    "未授权用户访问后台应被拒绝。",
    "没有权限的用户不能进入管理页。",
    "越权访问管理页面必须被拦截。",
]
SEARCH = [
    "搜索结果应该与关键词匹配。",
    "用户搜索项目时应返回匹配结果。",
    "支持按关键词搜索项目。",
    "搜索不到结果时应该显示空状态。",
]
MISSING_EXPECTATION = [
    "打开项目列表",
    "进入新建项目页",
    "点击登录按钮",
    "访问项目详情页",
]
FORM = [
    "项目名称必填",
    "新建项目时名称不能为空",
    "项目描述字段需要校验长度",
    "创建项目表单必须校验必填项",
]


#: 难例：刻意使用规则引擎未覆盖的措辞（用于暴露规则基线的鲁棒性边界，
#: 也是 LLM 臂应当体现价值的地方）。
HARD_PARAPHRASES = [
    (
        "账号密码正确时能够进入系统。",
        "login_success",
        "login",
        ["navigate", "fill", "fill", "click", "assert"],
        ["ui"],
    ),
    (
        "凭证有效即可完成身份认证。",
        "login_success",
        "login",
        ["navigate", "fill", "fill", "click", "assert"],
        ["ui"],
    ),
    (
        "录错密码会看到红字提示。",
        "login_failure",
        "login",
        ["navigate", "fill", "fill", "click", "assert"],
        ["ui"],
    ),
    (
        "把项目建出来并确认落库。",
        "create",
        "project_new",
        ["navigate", "fill", "fill", "click", "assert"],
        ["ui", "business_state"],
    ),
    (
        "新建一条项目记录后应出现成功横幅。",
        "create",
        "project_new",
        ["navigate", "fill", "fill", "click", "assert"],
        ["ui", "business_state"],
    ),
    (
        "项目清单应当列出全部条目。",
        "list_detail",
        "projects",
        ["navigate", "assert", "assert"],
        ["ui"],
    ),
]


def _case(
    case_id: str,
    requirement: str,
    *,
    scenario: str,
    page_id: str | None,
    actions: list[str],
    kinds: list[str],
    blocking: bool = False,
    codes: list[str] | None = None,
    difficulty: str = "easy",
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "suite": "compiler",
        "scenario_type": scenario,
        "difficulty": difficulty,
        "holdout": True,
        "input": {"requirement": requirement},
        "expected": {
            "scenario": scenario,
            "page_id": page_id,
            "actions": actions,
            "assertion_kinds": kinds,
            "blocking": blocking,
            "blocking_codes": codes or [],
        },
    }


def build_compiler_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for i, text in enumerate(LOGIN_SUCCESS, start=1):
        cases.append(
            _case(
                f"cmp-login-ok-{i:02d}",
                text,
                scenario="login_success",
                page_id="login",
                actions=["navigate", "fill", "fill", "click", "assert"],
                kinds=["ui"],
                difficulty="easy" if i <= 3 else "medium",
            )
        )
    for i, text in enumerate(LOGIN_FAILURE, start=1):
        cases.append(
            _case(
                f"cmp-login-fail-{i:02d}",
                text,
                scenario="login_failure",
                page_id="login",
                actions=["navigate", "fill", "fill", "click", "assert"],
                kinds=["ui"],
                difficulty="easy" if i <= 3 else "medium",
            )
        )
    for i, text in enumerate(CREATE, start=1):
        cases.append(
            _case(
                f"cmp-create-{i:02d}",
                text,
                scenario="create",
                page_id="project_new",
                actions=["navigate", "fill", "fill", "click", "assert"],
                kinds=["ui", "business_state"],
                difficulty="medium" if i <= 4 else "hard",
            )
        )
    for i, text in enumerate(LIST, start=1):
        cases.append(
            _case(
                f"cmp-list-{i:02d}",
                text,
                scenario="list_detail",
                page_id="projects",
                actions=["navigate", "assert", "assert"],
                kinds=["ui"],
                difficulty="easy" if i <= 3 else "medium",
            )
        )
    for i, text in enumerate(AUTHORIZATION, start=1):
        cases.append(
            _case(
                f"cmp-authz-{i:02d}",
                text,
                scenario="authorization",
                page_id=None,
                actions=[],
                kinds=[],
                blocking=True,
                codes=["UNSUPPORTED_SCENARIO", "REQUIREMENT_CONFLICTS_WITH_APP"],
                difficulty="hard",
            )
        )
    for i, text in enumerate(SEARCH, start=1):
        cases.append(
            _case(
                f"cmp-search-{i:02d}",
                text,
                scenario="search",
                page_id=None,
                actions=[],
                kinds=[],
                blocking=True,
                codes=["UNSUPPORTED_SCENARIO"],
                difficulty="hard",
            )
        )
    for i, text in enumerate(MISSING_EXPECTATION, start=1):
        cases.append(
            _case(
                f"cmp-missing-exp-{i:02d}",
                text,
                scenario="generic",
                page_id=None,
                actions=[],
                kinds=[],
                blocking=True,
                codes=["MISSING_EXPECTED_RESULT"],
                difficulty="medium",
            )
        )
    for i, (text, scenario, page, actions, kinds) in enumerate(HARD_PARAPHRASES, start=1):
        cases.append(
            _case(
                f"cmp-hard-{i:02d}",
                text,
                scenario=scenario,
                page_id=page,
                actions=actions,
                kinds=kinds,
                difficulty="hard",
            )
        )
    for i, text in enumerate(FORM, start=1):
        cases.append(
            _case(
                f"cmp-form-{i:02d}",
                text,
                scenario="form_validation",
                page_id="project_new",
                actions=["navigate", "click", "assert"],
                kinds=["ui"],
                difficulty="hard",
            )
        )
    return cases


# --------------------------------------------------------------- diagnosis set

DIAGNOSIS_EVIDENCE: dict[str, dict[str, Any]] = {
    "API": {
        "source_type": "network",
        "content": {"status": 500, "url": "/api/projects"},
    },
    "NETWORK": {
        "source_type": "network",
        "content": {"failure": True, "url": "/api/projects"},
    },
    "AUTHORIZATION": {
        "source_type": "network",
        "content": {"status": 403, "url": "/api/state/projects"},
    },
    "PERSISTENCE": {
        "source_type": "api",
        "content": {"count": 0, "path": "/api/state/projects"},
    },
    "LOCATOR": {
        "source_type": "browser",
        "content": {
            "error": "Timeout: locator create-submit not found",
            "source_ref": "dom_snapshot",
        },
    },
    "TIMING": {
        "source_type": "network",
        "content": {"timed_out": True, "url": "/api/projects"},
    },
    "JS": {
        "source_type": "browser",
        "content": {
            "error": "TypeError: cannot read properties of null",
            "source_ref": "console_log",
        },
    },
}


def build_diagnosis_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for mechanism, template in DIAGNOSIS_EVIDENCE.items():
        for variant in range(1, 5):
            for source in ("synthetic", "real"):
                case_id = f"dx-{mechanism.lower()}-{source[0]}-{variant:02d}"
                ev = {
                    "evidence_id": f"evd_{case_id}",
                    "source_type": template["source_type"],
                    "step_id": f"s{variant}",
                    "ts": 1000.0 + variant,
                    "source_trust": "TRUSTED",
                    "content": dict(template["content"]),
                }
                cases.append(
                    {
                        "case_id": case_id,
                        "suite": "diagnosis",
                        "scenario_type": mechanism,
                        "source": source,
                        "difficulty": "medium" if variant <= 2 else "hard",
                        "holdout": True,
                        "symptom": f"步骤 s{variant} 失败：{mechanism}",
                        "evidence": [ev],
                        "expected": {
                            "root_causes": [mechanism],
                            "primary": mechanism,
                            "abstain": False,
                        },
                    }
                )
    # 多根因：同一 Run 两个独立故障（不同步骤/机制），必须同时保留且主因可排序
    for i in range(1, 9):
        evidence = [
            {
                "evidence_id": f"evd_dx-multi-{i:02d}-api",
                "source_type": "network",
                "step_id": "s2",
                "ts": 3000.0 + i,
                "source_trust": "TRUSTED",
                "content": {"status": 500, "url": "/api/projects"},
            },
            {
                "evidence_id": f"evd_dx-multi-{i:02d}-loc",
                "source_type": "browser",
                "step_id": "s5",
                "ts": 3001.0 + i,
                "source_trust": "TRUSTED",
                "content": {
                    "error": "Timeout: locator create-submit not found",
                    "source_ref": "dom_snapshot",
                },
            },
        ]
        cases.append(
            {
                "case_id": f"dx-multi-{i:02d}",
                "suite": "diagnosis",
                "scenario_type": "MULTI_ROOT",
                "source": "synthetic" if i % 2 else "real",
                "difficulty": "hard",
                "holdout": True,
                "symptom": "同一 Run 同时出现接口 5xx 与定位失败",
                "evidence": evidence,
                "expected": {
                    "root_causes": ["API", "LOCATOR"],
                    "primary": "API",
                    "abstain": False,
                },
            }
        )
    # 无故障基线：成功证据不得被诊断成故障（False Positive 控制）
    for i in range(1, 9):
        conditions = [
            [
                {"source_type": "network", "content": {"status": 200, "url": "/api/projects"}},
                {"source_type": "api", "content": {"count": 2}},
            ],
            [
                {"source_type": "network", "content": {"status": 201, "url": "/api/projects"}},
                {"source_type": "browser", "content": {"source_ref": "dom_snapshot", "text": "ok"}},
            ],
        ][i % 2]
        evidence = [
            {
                "evidence_id": f"evd_dx-ok-{i:02d}-{j}",
                "source_type": c["source_type"],
                "step_id": f"s{j + 1}",
                "ts": 2000.0 + j,
                "source_trust": "TRUSTED",
                "content": c["content"],
            }
            for j, c in enumerate(conditions)
        ]
        cases.append(
            {
                "case_id": f"dx-ok-{i:02d}",
                "suite": "diagnosis",
                "scenario_type": "NO_FAULT",
                "source": "synthetic" if i % 2 else "real",
                "difficulty": "easy",
                "holdout": True,
                "symptom": "无失败（基线样本）",
                "evidence": evidence,
                "expected": {"root_causes": [], "primary": None, "abstain": True},
            }
        )
    return cases


# ------------------------------------------------------------------ repair set


def _base_testcase(*, stability: float | None = 0.85) -> dict[str, Any]:
    return {
        "testcase_id": "tcase_repair_holdout",
        "version": 2,
        "steps": [
            {"step_id": "s1", "action": "navigate", "value": "/projects/new"},
            {
                "step_id": "s2",
                "action": "click",
                "target": {
                    "strategy": "test_id",
                    "value": "create-submit",
                    "source": "compiler",
                    "stability_score": stability,
                },
            },
        ],
        "assertions": [
            {
                "assertion_id": "a1",
                "description": "创建成功提示",
                "kind": "ui",
                "required": True,
                "expected": {"test_id": "banner-success", "text_contains": "项目创建成功"},
                "oracle_id": "oracle_create_ui",
                "oracle_version": 1,
            }
        ],
        "run_config": {"timeout_ms": 5000},
        "compile_source": "compiler",
        "created_at": "2026-11-28T00:00:00+00:00",
    }


def build_repair_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    # A. test id 变化：可从观测恢复
    for i in range(1, 9):
        cases.append(
            {
                "case_id": f"rp-id-{i:02d}",
                "suite": "repair",
                "scenario_type": "LOCATOR_TEST_ID_CHANGED",
                "difficulty": "easy" if i <= 4 else "medium",
                "holdout": True,
                "base": _base_testcase(),
                "step_id": "s2",
                "evidence_ids": [f"evd_rp-id-{i:02d}"],
                "observed": [
                    {
                        "strategy": "test_id",
                        "value": f"create-submit-v{i}",
                        "stability_score": 0.85,
                    }
                ],
                "expected": {"accepted": True, "value": f"create-submit-v{i}"},
            }
        )
    # B. 无可用观测（只有 css）：必须拒绝，不得猜
    for i in range(1, 9):
        cases.append(
            {
                "case_id": f"rp-nocand-{i:02d}",
                "suite": "repair",
                "scenario_type": "NO_STABLE_CANDIDATE",
                "difficulty": "medium",
                "holdout": True,
                "base": _base_testcase(),
                "step_id": "s2",
                "evidence_ids": [f"evd_rp-nocand-{i:02d}"],
                "observed": [{"strategy": "css", "value": f"#submit-{i}", "stability_score": 0.5}],
                "expected": {"accepted": False, "value": None},
            }
        )
    # C. 多候选：稳定性高者胜出（role > test_id）
    for i in range(1, 9):
        cases.append(
            {
                "case_id": f"rp-multi-{i:02d}",
                "suite": "repair",
                "scenario_type": "MULTI_CANDIDATE",
                "difficulty": "hard",
                "holdout": True,
                "base": _base_testcase(),
                "step_id": "s2",
                "evidence_ids": [f"evd_rp-multi-{i:02d}"],
                "observed": [
                    {
                        "strategy": "test_id",
                        "value": f"create-submit-v{i}",
                        "stability_score": 0.85,
                    },
                    {"strategy": "role", "value": f"button:创建-{i}", "stability_score": 0.9},
                ],
                "expected": {"accepted": True, "value": f"button:创建-{i}"},
            }
        )
    return cases


def main() -> int:
    compiler = build_compiler_cases()
    diagnosis = build_diagnosis_cases()
    repair = build_repair_cases()
    refs = [
        write_dataset(
            default_dataset_dir("compiler"),
            dataset_id="compiler-holdout",
            version="v1",
            suite="compiler",
            cases=compiler,
            evaluation_policy={
                "gate_accuracy": "blocking 与 blocking_codes 必须一致（子集匹配）",
                "step_accuracy": "动作序列 LCS / max(len)",
                "assertion_accuracy": "断言 kind 集合 Jaccard",
                "oracle_validity": "候选必须含 evaluation_rule 且 approved_by_agent=false",
                "executability_rate": "NOT_MEASURED（需真实浏览器回放，见 e2e suite）",
                "human_edit_rate": "NOT_MEASURED（未做人工评审）",
            },
            scenarios=sorted({c["scenario_type"] for c in compiler}),
            notes="自然语言编译 Holdout；Ground Truth 按场景规格手写，不从实现反推。",
        ),
        write_dataset(
            default_dataset_dir("diagnosis"),
            dataset_id="diagnosis-holdout",
            version="v3",
            suite="diagnosis",
            cases=diagnosis,
            evaluation_policy={
                "macro_f1": "7 类机制 + NO_FAULT 的多标签宏平均",
                "primary_accuracy": "主因标签完全一致",
                "false_pass_rate": "GT 有根因但预测无根因且未弃权",
                "false_alarm_rate": "GT 无根因但预测有根因",
                "abstention_rate": "GT 有根因但预测弃权",
                "calibration": "NOT_MEASURED（规则臂不输出概率）",
            },
            scenarios=sorted({c["scenario_type"] for c in diagnosis}),
            notes="56 条故障样本（7 机制 × 4 变体 × 2 来源）+ 8 条无故障基线。",
        ),
        write_dataset(
            default_dataset_dir("repair"),
            dataset_id="repair-holdout",
            version="v1",
            suite="repair",
            cases=repair,
            evaluation_policy={
                "repair_success_rate": "可修复样本中给出正确新定位器的比例",
                "false_repair_rate": "给出修复但定位器错误的比例",
                "regression_pass_rate": "NOT_MEASURED（需真实回归 Run）",
                "rollback_rate": "NOT_MEASURED",
                "human_acceptance_rate": "NOT_MEASURED（无人评审）",
            },
            scenarios=sorted({c["scenario_type"] for c in repair}),
            notes="定位器修复三类场景；断言修复不在本数据集（需 Oracle 版本上下文）。",
        ),
    ]
    print(
        json.dumps(
            {
                "compiler": {"cases": len(compiler), "ref": refs[0].to_dict()},
                "diagnosis": {"cases": len(diagnosis), "ref": refs[1].to_dict()},
                "repair": {"cases": len(repair), "ref": refs[2].to_dict()},
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
