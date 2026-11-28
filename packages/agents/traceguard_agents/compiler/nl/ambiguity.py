"""歧义检测（WP2-T5）：缺业务事实时"主动问"，而不是猜。

阻断语义（6 类）：
1. ``AMBIGUOUS_ENTITY``：同一语义命中多个页面/元素；
2. ``MISSING_LOCATOR``：画像里没有可定位元素；
3. ``MISSING_EXPECTED_RESULT``：需求没有可观察预期；
4. ``MISSING_TEST_DATA``：执行必需数据既未给出也无画像默认；
5. ``REQUIREMENT_CONFLICTS_WITH_APP``：需求与实际页面能力冲突（例如要求登录态校验，但目标未启用鉴权）；
6. ``UNSUPPORTED_SCENARIO``：画像不支持该场景（如搜索页不存在）。

非阻断（1 类）：
7. ``WEAK_ASSERTION``：只能断言"页面可打开"，允许生成但必须人工确认强度。

阻断问题未回答时，``POST /compile`` 返回 409 ``COMPILE_BLOCKED_BY_AMBIGUITY``；
``/compile-draft`` 仍然返回完整解析结果与问题清单（供前端展示）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

BLOCKING_CODES = frozenset(
    {
        "AMBIGUOUS_ENTITY",
        "MISSING_LOCATOR",
        "MISSING_EXPECTED_RESULT",
        "MISSING_TEST_DATA",
        "REQUIREMENT_CONFLICTS_WITH_APP",
        "UNSUPPORTED_SCENARIO",
    }
)
NON_BLOCKING_CODES = frozenset({"WEAK_ASSERTION"})

#: 固定问题文案与选项（前端直接渲染，不依赖模型生成）。
QUESTION_TEMPLATES: dict[str, dict[str, Any]] = {
    "AMBIGUOUS_ENTITY": {
        "question": "需求中的对象在应用中有多个候选，请选择要验证的目标",
        "options": ["使用第一个候选", "补充更精确的页面/元素名", "取消生成"],
    },
    "MISSING_LOCATOR": {
        "question": "应用画像中没有该元素的稳定定位器，请确认元素或补充画像",
        "options": ["补充应用画像元素", "改用已有近似元素", "取消生成"],
    },
    "MISSING_EXPECTED_RESULT": {
        "question": "需求缺少可观察的预期结果，请补充断言依据",
        "options": ["成功提示文案", "业务状态变化（接口/数据库）", "取消生成"],
    },
    "MISSING_TEST_DATA": {
        "question": "执行需要的测试数据未提供，且画像中没有默认值",
        "options": ["提供测试数据", "使用画像默认数据", "取消生成"],
    },
    "REQUIREMENT_CONFLICTS_WITH_APP": {
        "question": "需求与目标应用的实际能力冲突，请确认预期",
        "options": ["按应用现状调整需求", "确认是否需要产品改造", "取消生成"],
    },
    "UNSUPPORTED_SCENARIO": {
        "question": "应用画像不支持该场景，请确认目标页面",
        "options": ["指定已有页面", "补充应用画像", "取消生成"],
    },
    "WEAK_ASSERTION": {
        "question": "当前只能生成弱断言（页面可打开），是否接受",
        "options": ["接受并人工加强", "补充业务状态断言", "取消生成"],
    },
}


@dataclass
class CompileQuestion:
    code: str
    question: str
    options: list[str] = field(default_factory=list)
    blocking: bool = True
    detail: str = ""
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "question": self.question,
            "options": list(self.options),
            "blocking": self.blocking,
            "detail": self.detail,
            "evidence": list(self.evidence),
        }


@dataclass
class AmbiguityReport:
    questions: list[CompileQuestion] = field(default_factory=list)

    @property
    def blocking(self) -> bool:
        return any(q.blocking for q in self.questions)

    @property
    def blocking_codes(self) -> list[str]:
        return [q.code for q in self.questions if q.blocking]

    def add(self, code: str, *, detail: str = "", evidence: list[str] | None = None) -> None:
        if any(q.code == code and q.detail == detail for q in self.questions):
            return
        tpl = QUESTION_TEMPLATES.get(
            code, {"question": f"需要人工确认：{code}", "options": ["确认", "取消生成"]}
        )
        self.questions.append(
            CompileQuestion(
                code=code,
                question=str(tpl["question"]),
                options=list(tpl["options"]),
                blocking=code in BLOCKING_CODES,
                detail=detail,
                evidence=evidence or [],
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocking": self.blocking,
            "blocking_codes": self.blocking_codes,
            "questions": [q.to_dict() for q in self.questions],
        }


class AmbiguityDetector:
    """把需求图 + 解析错误 + 生成警告统一收敛为问题清单。"""

    def detect(
        self,
        *,
        unknown_codes: list[str],
        resolution_errors: list[Any] | None = None,
        warnings: list[str] | None = None,
        scenario: str = "",
        auth_conflict: bool = False,
    ) -> AmbiguityReport:
        report = AmbiguityReport()
        for code in unknown_codes:
            mapped = _map_unknown(code)
            if mapped:
                report.add(mapped, detail=code)
        for err in resolution_errors or []:
            code = getattr(err, "code", "")
            if code in BLOCKING_CODES:
                detail = getattr(err, "message", "")
                candidates = getattr(err, "candidates", [])
                if candidates:
                    detail = f"{detail}（候选：{', '.join(candidates[:5])}）"
                report.add(code, detail=detail)
        for warning in warnings or []:
            if warning.startswith("WEAK_ASSERTION"):
                report.add("WEAK_ASSERTION", detail=warning)
            elif warning.startswith("UNSUPPORTED_SCENARIO"):
                report.add("UNSUPPORTED_SCENARIO", detail=warning)
        if scenario == "authorization" and auth_conflict:
            # 授权类需求必须由人工确认目标是否真的启用鉴权（不能由编译器假设）。
            report.add(
                "REQUIREMENT_CONFLICTS_WITH_APP",
                detail="需求涉及访问控制，但应用画像中所有路由 requires_auth=false",
            )
        return report


def _map_unknown(code: str) -> str:
    """未知槽位 → 阻断码（未列出的槽位不阻断，只作为提示进入 warnings）。"""
    mapping = {
        "MISSING_EXPECTED_RESULT": "MISSING_EXPECTED_RESULT",
        "MISSING_TEST_DATA": "MISSING_TEST_DATA",
        "UNSUPPORTED_PAGE": "UNSUPPORTED_SCENARIO",
        "UNSUPPORTED_SCENARIO": "UNSUPPORTED_SCENARIO",
        "ASSUMED_CREATE_PAGE": "",  # 推断而非阻断
        "ASSUMED_LOGIN_PAGE": "",
    }
    return mapping.get(code, "")
