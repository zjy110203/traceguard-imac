"""步骤与断言生成（WP2-T4）：从需求图 + 画像生成可执行步骤与有来源的断言。

约束：
- 断言必须有 ``expected`` 与来源（``ui_text`` / ``business_api`` / ``requirement``）；
- 断言强度下限：至少 1 条业务状态或 1 条关键 UI 结果，禁止只断言"页面可打开"；
- Oracle 只产**候选**（``approved_by_agent=false``），不自动绑定、不自动批准；
- ``assertion_id`` 由场景与序号决定，可复现。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any

from traceguard_contracts.models import AssertionSpec, LocatorSpec, TestStep

from .app_profile import AppProfile
from .page_objects import PageObjectResolver, ResolutionError
from .requirements import RequirementGraph

STRONG_ASSERTION_KINDS = frozenset({"business_state", "api", "network", "consistency"})


@dataclass
class GenerationOutput:
    scenario: str
    steps: list[TestStep] = field(default_factory=list)
    assertions: list[AssertionSpec] = field(default_factory=list)
    oracle_candidates: list[dict[str, Any]] = field(default_factory=list)
    data_bindings: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    base_url: str = ""

    @property
    def has_strong_assertion(self) -> bool:
        return any(a.kind in STRONG_ASSERTION_KINDS for a in self.assertions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "steps": [s.model_dump(mode="json") for s in self.steps],
            "assertions": [a.model_dump(mode="json") for a in self.assertions],
            "oracle_candidates": list(self.oracle_candidates),
            "data_bindings": dict(self.data_bindings),
            "warnings": list(self.warnings),
            "base_url": self.base_url,
        }


class StepGenerator:
    def __init__(self, profile: AppProfile, resolver: PageObjectResolver | None = None) -> None:
        self.profile = profile
        self.resolver = resolver or PageObjectResolver(profile)

    # ------------------------------------------------------------------ public
    def generate(
        self,
        graph: RequirementGraph,
        *,
        intent_ref: str = "",
        suffix: str | None = None,
        data_overrides: dict[str, Any] | None = None,
    ) -> GenerationOutput:
        out = GenerationOutput(scenario=graph.scenario, base_url=self.profile.base_url)
        if graph.scenario in {"login_success", "login_failure"}:
            self._login(graph, out, success=graph.scenario == "login_success")
        elif graph.scenario == "create":
            self._create(graph, out, suffix=suffix or secrets.token_hex(3))
        elif graph.scenario in {"list_detail", "generic"}:
            self._browse(graph, out)
        elif graph.scenario == "form_validation":
            self._form_validation(graph, out)
        else:
            out.warnings.append(f"UNSUPPORTED_SCENARIO: {graph.scenario}")
        if data_overrides:
            out.data_bindings.update({k: str(v) for k, v in data_overrides.items()})
        self._attach_assert_steps(out)
        self._propose_oracles(out, intent_ref=intent_ref, graph=graph)
        return out

    # --------------------------------------------------------------- scenarios
    def _nav(self, out: GenerationOutput, page_id: str) -> None:
        path = self.resolver.route_path(page_id)
        out.steps.append(
            TestStep(
                step_id=f"s{len(out.steps) + 1}",
                action="navigate",
                value=path,
                description=f"打开{page_id}",
            )
        )

    def _fill(self, out: GenerationOutput, page_id: str, key: str, value: str) -> None:
        el = self.resolver.element(page_id, key)
        out.steps.append(
            TestStep(
                step_id=f"s{len(out.steps) + 1}",
                action="fill",
                target=self.resolver.locator(el),
                value=value,
                description=f"填写{el.semantic or key}",
            )
        )

    def _click(self, out: GenerationOutput, page_id: str, key: str) -> None:
        el = self.resolver.element(page_id, key)
        out.steps.append(
            TestStep(
                step_id=f"s{len(out.steps) + 1}",
                action="click",
                target=self.resolver.locator(el),
                description=f"点击{el.semantic or key}",
            )
        )

    def _login(self, graph: RequirementGraph, out: GenerationOutput, *, success: bool) -> None:
        page = "login"
        self._nav(out, page)
        valid = self.profile.test_data.get("valid_user") or {}
        invalid = self.profile.test_data.get("invalid_user") or {}
        user = str(valid.get("username") or "tester")
        password = (
            str(valid.get("password") or "tester123")
            if success
            else str(invalid.get("password") or "wrong-password")
        )
        self._fill(out, page, "login.username", user)
        self._fill(out, page, "login.password", password)
        self._click(out, page, "login.submit")
        out.data_bindings.update({"username": user, "password": password})
        if success:
            text = self.profile.expectation("login_success_text", "登录成功")
            out.assertions.append(
                AssertionSpec(
                    assertion_id="nl_login_success",
                    description=f"登录成功后提示包含「{text}」",
                    kind="ui",
                    required=True,
                    expected={"test_id": "login-message", "text_contains": text},
                )
            )
        else:
            text = self.profile.expectation("login_error_text", "登录失败")
            out.assertions.append(
                AssertionSpec(
                    assertion_id="nl_login_error",
                    description=f"错误密码时提示包含「{text}」",
                    kind="ui",
                    required=True,
                    expected={"test_id": "login-message", "text_contains": text},
                )
            )
        if graph.has_unknown("MISSING_EXPECTED_RESULT"):
            out.warnings.append("EXPECTATION_FROM_PROFILE: 需求未给文案，使用应用画像默认文案")

    def _create(self, graph: RequirementGraph, out: GenerationOutput, *, suffix: str) -> None:
        page = "project_new"
        self._nav(out, page)
        template = str(
            self.profile.test_data.get("project_name_template") or "RUN020-项目-{suffix}"
        )
        name = template.replace("{suffix}", suffix)
        description = str(self.profile.test_data.get("project_description") or "")
        self._fill(out, page, "project_new.name", name)
        if description:
            self._fill(out, page, "project_new.description", description)
        self._click(out, page, "project_new.submit")
        out.data_bindings.update({"project_name": name})
        text = self.profile.expectation("create_success_text", "项目创建成功")
        out.assertions.append(
            AssertionSpec(
                assertion_id="nl_create_ui",
                description=f"创建成功后提示包含「{text}」",
                kind="ui",
                required=True,
                expected={"test_id": "banner-success", "text_contains": text},
            )
        )
        api = self.profile.business_api_path("project_state")
        if api:
            out.assertions.append(
                AssertionSpec(
                    assertion_id="nl_create_persist",
                    description="创建后业务状态中存在对应项目（独立状态查询）",
                    kind="business_state",
                    required=True,
                    expected={"api": api, "field": "count", "op": "gte", "value": 1},
                )
            )
        else:
            out.warnings.append("NO_BUSINESS_STATE_API: 只能验证 UI 行为，不能宣称持久化已验证")
        if graph.object_name not in {"项目", "页面"}:
            out.warnings.append(
                f"OBJECT_SUBSTITUTED: 需求对象「{graph.object_name}」在画像中不存在，"
                "已按项目对象生成（需人工确认）"
            )

    def _browse(self, graph: RequirementGraph, out: GenerationOutput) -> None:
        page = graph.page_id or "projects"
        try:
            self._nav(out, page)
        except ResolutionError:
            out.warnings.append(f"UNSUPPORTED_SCENARIO: 页面 {page} 不在画像中")
            return
        title = self.profile.expectation("projects_title", "项目列表")
        if page == "projects":
            out.assertions.append(
                AssertionSpec(
                    assertion_id="nl_list_title",
                    description=f"页面标题为「{title}」",
                    kind="ui",
                    required=True,
                    expected={"test_id": "page-title", "text_contains": title},
                )
            )
            rows = self.resolver.element("projects", "projects.rows")
            # 列表页允许"空状态"或"有行"两种合法结果：断言容器存在，而不是断言行数。
            out.assertions.append(
                AssertionSpec(
                    assertion_id="nl_list_container",
                    description="项目列表容器可见（存在行或空状态）",
                    kind="ui",
                    required=True,
                    expected={"test_id": rows.value, "present": True},
                )
            )
        else:
            out.warnings.append(f"WEAK_ASSERTION: 页面 {page} 仅有弱断言可用")

    def _form_validation(self, graph: RequirementGraph, out: GenerationOutput) -> None:
        page = graph.page_id or "project_new"
        try:
            self._nav(out, page)
            el = self.resolver.element(page, "project_new.message")
        except ResolutionError as exc:
            out.warnings.append(f"UNSUPPORTED_SCENARIO: {exc.message}")
            return
        self._click(out, page, "project_new.submit")
        out.assertions.append(
            AssertionSpec(
                assertion_id="nl_form_message_present",
                description="提交空表单后页面仍可读（弱断言，需人工加强文案断言）",
                kind="ui",
                required=True,
                expected={"test_id": el.value, "present": True},
            )
        )
        out.warnings.append("WEAK_ASSERTION: 表单校验依赖浏览器原生提示，无法稳定断言具体文案")

    # ---------------------------------------------------------------- helpers
    def _attach_assert_steps(self, out: GenerationOutput) -> None:
        """为 UI 断言补 assert 观测步骤（执行内核只从 assert 步骤取 DOM 文本）。"""
        for assertion in out.assertions:
            tid = (assertion.expected or {}).get("test_id")
            if not tid:
                continue
            if any(
                s.action == "assert" and s.target is not None and s.target.value == tid
                for s in out.steps
            ):
                continue
            out.steps.append(
                TestStep(
                    step_id=f"assert_{assertion.assertion_id}",
                    action="assert",
                    target=LocatorSpec(
                        strategy="test_id", value=str(tid), source="compiler", stability_score=0.85
                    ),
                    value=str(tid),
                    description=f"读取断言目标 {tid}",
                )
            )

    def _propose_oracles(
        self, out: GenerationOutput, *, intent_ref: str, graph: RequirementGraph
    ) -> None:
        for assertion in out.assertions:
            out.oracle_candidates.append(
                {
                    "assertion_id": assertion.assertion_id,
                    "expected_behavior": assertion.description,
                    "requirement_ref": intent_ref or "requirement:inline",
                    "evaluation_rule": {"kind": assertion.kind, "expected": assertion.expected},
                    "consistency_window_ms": 0,
                    "required": True,
                    "version": 1,
                    "approved_by_agent": False,  # 契约层禁止 Agent 自批
                    "source": "compiler",
                    "requirement_span": (
                        [graph.expectations[0].start, graph.expectations[0].end]
                        if graph.expectations
                        else [0, 0]
                    ),
                }
            )
