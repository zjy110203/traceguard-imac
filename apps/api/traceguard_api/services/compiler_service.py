"""RUN-020 WP2 服务层：自然语言需求 → 解析 → 候选 → 可执行性验证。

边界：
- 候选恒为 PENDING，必须人工审核；不自动绑定 Oracle、不自动晋升；
- 阻断问题未解决 → 409 ``COMPILE_BLOCKED_BY_AMBIGUITY``（draft 仍可查看）；
- 可执行性验证走**真实浏览器 Run**（sandbox，回放 2 次），失败原因可读；
- 验证只回答"能不能跑"，不冒充测试通过（verdict 仍由 Oracle 决定）。
"""

from __future__ import annotations

from typing import Any

from traceguard_agents.compiler.nl.app_profile import AppProfileError, default_profile
from traceguard_agents.compiler.nl.pipeline import CompileDraft, NLCompiler
from traceguard_agents.compiler.nl.requirements import RequirementItem, RequirementParseError
from traceguard_core.errors import AppError, ErrorCode
from traceguard_core.ids import utc_now_iso
from traceguard_core.logging import get_logger

from traceguard_api.runtime import Runtime

logger = get_logger("traceguard.service.nl_compiler")

DRAFT_KIND = "nl_compile"
DRAFT_PREFIX = "nlcompile_"
DEFAULT_REPEATS = 2


def draft_doc_id(intent_id: str) -> str:
    return f"{DRAFT_PREFIX}{intent_id}"


class NLCompilerService:
    def __init__(self, rt: Runtime) -> None:
        self.rt = rt

    # ------------------------------------------------------------------ helpers
    def _compiler(self) -> NLCompiler:
        settings = self.rt.settings
        mode = "rule_only"
        if getattr(settings, "llm_compiler_enabled", True):
            mode = str(getattr(settings, "llm_compiler_mode", "rule_only") or "rule_only")
        ai = self.rt.ai_runtime() if mode != "rule_only" else None
        try:
            profile = default_profile()
        except AppProfileError as exc:
            raise AppError(
                ErrorCode.RESOURCE_UNAVAILABLE,
                f"APP_PROFILE_UNAVAILABLE: {exc.code}",
            ) from exc
        return NLCompiler(profile, ai_runtime=ai, mode=mode)

    def _intent(self, intent_id: str) -> dict[str, Any]:
        intent = self.rt.catalog.get_intent(intent_id)
        if not intent:
            raise AppError(ErrorCode.NOT_FOUND, "intent not found")
        return intent

    @staticmethod
    def requirement_text(intent: dict[str, Any], override: str | None = None) -> str:
        if override and override.strip():
            return override.strip()
        description = str(intent.get("description") or "").strip()
        title = str(intent.get("title") or "").strip()
        return description or title

    def _base_url(self) -> str:
        return str(getattr(self.rt.settings, "teamflow_base_url", "") or "")

    # ------------------------------------------------------------------ analyze
    def analyze(self, intent_id: str, requirement: str | None = None) -> dict[str, Any]:
        intent = self._intent(intent_id)
        text = self.requirement_text(intent, requirement)
        compiler = self._compiler()
        try:
            result = compiler.analyze(text)
        except RequirementParseError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"{exc.code}: {exc.message}") from exc
        result.update(
            {
                "intent_id": intent_id,
                "workspace_id": intent.get("workspace_id", "default"),
                "compiler_mode": compiler.mode,
            }
        )
        return result

    # -------------------------------------------------------------------- draft
    def draft(
        self,
        intent_id: str,
        requirement: str | None = None,
        *,
        suffix: str | None = None,
        data_overrides: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        intent = self._intent(intent_id)
        text = self.requirement_text(intent, requirement)
        compiler = self._compiler()
        try:
            draft = compiler.draft(
                text,
                intent_ref=intent_id,
                suffix=suffix,
                data_overrides=data_overrides,
                workspace_id=intent.get("workspace_id", "default"),
            )
        except RequirementParseError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"{exc.code}: {exc.message}") from exc
        doc = self._draft_document(intent, draft, text)
        if persist:
            self._persist(intent, doc)
        return doc

    def _draft_document(
        self,
        intent: dict[str, Any],
        draft: CompileDraft,
        requirement_text: str,
    ) -> dict[str, Any]:
        payload = draft.to_dict()
        return {
            "doc_id": draft_doc_id(intent["intent_id"]),
            "intent_id": intent["intent_id"],
            "workspace_id": intent.get("workspace_id", "default"),
            "requirement_text": requirement_text,
            "status": "BLOCKED" if draft.blocking else "DRAFT",
            "blocking": draft.blocking,
            "questions": payload["questions"],
            "requirement": payload["requirement"],
            "steps": payload["steps"],
            "assertions": payload["assertions"],
            "oracle_candidates": payload["oracle_candidates"],
            "warnings": payload["warnings"],
            "data_bindings": payload["data_bindings"],
            "provenance": payload["provenance"],
            "profile_ref": payload["profile_ref"],
            "llm_meta": payload["llm_meta"],
            "compiler_version": payload["compiler_version"],
            "prompt_version": payload["prompt_version"],
            "model_version": payload["model_version"],
            "candidate": payload["candidate"],
            "executable": "NOT_RUN",
            "execution": {},
            "answers": {},
            "testcase": None,
            "created_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        }

    def _persist(self, intent: dict[str, Any], doc: dict[str, Any]) -> None:
        self.rt.docs.put(
            doc_id=doc["doc_id"],
            kind=DRAFT_KIND,
            doc=doc,
            workspace_id=intent.get("workspace_id", "default"),
            ref_id=intent["intent_id"],
            status=str(doc.get("status") or ""),
        )

    # ---------------------------------------------------------------- questions
    def latest(self, intent_id: str) -> dict[str, Any] | None:
        rec = self.rt.docs.get(draft_doc_id(intent_id))
        if not rec or rec.kind != DRAFT_KIND:
            return None
        return rec.doc or None

    def questions(self, intent_id: str) -> dict[str, Any]:
        doc = self.latest(intent_id)
        if doc is None:
            doc = self.draft(intent_id)
        return {
            "intent_id": intent_id,
            "status": doc.get("status"),
            "blocking": bool(doc.get("blocking")),
            "questions": doc.get("questions") or {"blocking": False, "questions": []},
            "requirement": doc.get("requirement"),
            "profile_ref": doc.get("profile_ref"),
            "updated_at": doc.get("updated_at"),
        }

    # ------------------------------------------------------------------ compile
    def compile(
        self,
        intent_id: str,
        requirement: str | None = None,
        *,
        answers: dict[str, Any] | None = None,
        verify: bool = True,
        suffix: str | None = None,
    ) -> dict[str, Any]:
        settings = self.rt.settings
        if not getattr(settings, "llm_nl_compiler_enabled", True):
            raise AppError(ErrorCode.CONFLICT, "NL_COMPILER_DISABLED: 自然语言编译未启用")

        intent = self._intent(intent_id)
        text = self.requirement_text(intent, requirement)
        compiler = self._compiler()
        overrides: dict[str, Any] = {}
        graph = compiler.parser.parse(text)
        if answers:
            graph, overrides = self._apply_answers(graph, answers)
        try:
            draft = compiler.draft_from_graph(
                graph,
                intent_ref=intent_id,
                suffix=suffix,
                data_overrides=overrides,
                workspace_id=intent.get("workspace_id", "default"),
            )
        except RequirementParseError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"{exc.code}: {exc.message}") from exc

        doc = self._draft_document(intent, draft, text)
        doc["answers"] = dict(answers or {})
        if draft.blocking:
            self._persist(intent, doc)
            raise AppError(
                ErrorCode.CONFLICT,
                "COMPILE_BLOCKED_BY_AMBIGUITY",
                details={
                    "code": "COMPILE_BLOCKED_BY_AMBIGUITY",
                    "intent_id": intent_id,
                    "questions": doc["questions"],
                    "draft_doc_id": doc["doc_id"],
                },
            )
        if draft.candidate is None:
            self._persist(intent, doc)
            raise AppError(ErrorCode.VALIDATION_ERROR, "NO_CANDIDATE_GENERATED")

        candidate = draft.candidate.model_copy(deep=True)
        candidate.review_status = "PENDING"
        candidate.run_config = {
            **(candidate.run_config or {}),
            "base_url": self._base_url(),
            "fail_fast": False,
            "trace": True,
            "nl_compile": {
                "intent_id": intent_id,
                "profile_ref": draft.profile_ref,
                "provenance": draft.provenance.value,
                "compiler_version": draft.compiler_version,
            },
        }
        created = self.rt.catalog.create_trusted_candidate(
            candidate.model_dump(mode="json"),
            source="compiler",
            source_ref=f"nlcompile:{intent_id}",
            title=f"自然语言生成：{intent.get('title') or intent_id}",
            workspace_id=intent.get("workspace_id", "default"),
            review_status="DRAFT",  # 先 DRAFT：通过真实回放才进入审核队列
        )
        doc["testcase"] = {
            "testcase_id": created["testcase_id"],
            "version": created["version"],
            "review_status": created.get("review_status"),
        }

        if verify:
            verification = self.verify(created["testcase_id"], int(created["version"]))
            doc["executable"] = verification["executable"]
            doc["execution"] = verification
            if verification["executable"] != "true":
                doc["status"] = "COMPILED_NOT_EXECUTABLE"
                self._persist(intent, doc)
                raise AppError(
                    ErrorCode.PRECONDITION_FAILED,
                    "COMPILATION_NOT_EXECUTABLE: 回放未通过，候选未进入审核队列",
                    details={
                        "intent_id": intent_id,
                        "testcase_id": created["testcase_id"],
                        "version": created["version"],
                        "verification": verification,
                    },
                )
            promoted = self.rt.catalog.mark_candidate_pending(
                created["testcase_id"],
                int(created["version"]),
                verification=verification,
                source_ref=f"nlcompile:{intent_id}",
            )
            doc["testcase"]["review_status"] = promoted.get("review_status")
            doc["status"] = "COMPILED"
        else:
            doc["executable"] = "NOT_RUN"
            doc["execution"] = {
                "executable": "NOT_RUN",
                "note": "未执行真实回放：候选保持 DRAFT，不得进入审核队列",
            }
            doc["status"] = "COMPILED_UNVERIFIED"
            doc["warnings"] = list(doc["warnings"]) + [
                "PREFLIGHT_SKIPPED: 未做真实回放，候选停留在 DRAFT，不可审核"
            ]
        self._persist(intent, doc)
        return {
            "intent_id": intent_id,
            "status": doc["status"],
            "testcase": doc["testcase"],
            "executable": doc["executable"],
            "execution": doc["execution"],
            "provenance": draft.provenance.value,
            "profile_ref": draft.profile_ref,
            "warnings": doc["warnings"],
            "llm_meta": doc["llm_meta"],
            "oracle_candidates": doc["oracle_candidates"],
            "questions": doc["questions"],
            "doc_id": doc["doc_id"],
        }

    def _apply_answers(self, graph: Any, answers: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        """把人工回答并入需求图（只接受可验证的两类槽位，其余仍阻断）。"""
        overrides: dict[str, Any] = {}
        if "MISSING_EXPECTED_RESULT" in answers:
            value = str(answers["MISSING_EXPECTED_RESULT"] or "").strip()
            if value:
                graph.items.append(
                    RequirementItem(
                        kind="expectation",
                        text=value[:80],
                        start=0,
                        end=min(len(graph.raw_text), 40),
                        confidence="confirmed",
                        basis="user_answer:MISSING_EXPECTED_RESULT",
                    )
                )
                graph.unknowns = [
                    u for u in graph.unknowns if "MISSING_EXPECTED_RESULT" not in u.basis
                ]
        if "MISSING_TEST_DATA" in answers:
            value = answers["MISSING_TEST_DATA"]
            if isinstance(value, dict) and value:
                overrides.update({str(k): v for k, v in value.items()})
                graph.unknowns = [u for u in graph.unknowns if "MISSING_TEST_DATA" not in u.basis]
        return graph, overrides

    # ------------------------------------------------------------------- verify
    def verify(
        self,
        testcase_id: str,
        version: int,
        *,
        repeats: int = DEFAULT_REPEATS,
        wait_timeout_s: float = 120.0,
    ) -> dict[str, Any]:
        """真实浏览器回放（sandbox）→ 只回答"可执行"，不产生 PASS 结论。"""
        version_doc = self.rt.catalog.get_version(testcase_id, version)
        if not version_doc:
            raise AppError(ErrorCode.NOT_FOUND, "testcase version not found")
        runs: list[dict[str, Any]] = []
        reasons: list[str] = []
        try:
            for idx in range(max(1, repeats)):
                try:
                    task = self.rt.tasks.create_task(
                        testcase_id,
                        f"nlverify-{testcase_id}-{idx}",
                        testcase_version_id=f"{testcase_id}@{version}",
                        mode="sandbox",
                        workspace_id=version_doc.get("workspace_id", "default"),
                    )
                    run = self.rt.tasks.create_run(task["task_id"], f"{testcase_id}@{version}")
                except AppError as exc:
                    reasons.append(f"RUN_CREATE_FAILED: {exc.message}")
                    break
                try:
                    self.rt.execute_run(run["run_id"])
                except Exception as exc:  # noqa: BLE001 - 浏览器不可用必须显式记录
                    logger.warning("nl_compile_verify_execute_failed", error=str(exc)[:200])
                    reasons.append(f"EXECUTION_FAILED: {type(exc).__name__}")
                    runs.append({"run_id": run["run_id"], "execution_status": "FAILED"})
                    continue
                settled = self.rt.wait_for_run(run["run_id"], timeout_s=wait_timeout_s)
                report = settled.get("report") or {}
                failed_steps = [
                    {
                        "step_id": s.get("step_id"),
                        "status": s.get("status"),
                        "error": str(s.get("error") or "")[:200],
                    }
                    for s in report.get("steps") or []
                    if s.get("status") in {"FAILED", "TIMED_OUT", "BLOCKED"}
                ]
                runs.append(
                    {
                        "run_id": run["run_id"],
                        "execution_status": settled.get("execution_status"),
                        "test_verdict": settled.get("test_verdict"),
                        "failed_steps": failed_steps,
                    }
                )
                if settled.get("execution_status") != "COMPLETED":
                    reasons.append(f"RUN_NOT_COMPLETED: {settled.get('execution_status')}")
                if failed_steps:
                    reasons.append(f"STEP_FAILED: {failed_steps[0]['step_id']}")
        finally:
            # 预检可能跑在 API 线程池线程：结束时关闭该线程浏览器，避免常驻进程累积。
            try:
                from traceguard_execution.browser.manager import close_current_thread_browser

                close_current_thread_browser()
            except Exception:  # noqa: BLE001 - 收尾失败不得改变可执行性结论
                pass
        executable = not reasons and len(runs) == max(1, repeats)
        return {
            "executable": "true" if executable else "false",
            "repeats": max(1, repeats),
            "runs": runs,
            "reasons": reasons,
            "note": (
                "可执行性只证明步骤能在真实浏览器中跑通；测试是否通过仍由已批准 Oracle 决定。"
            ),
            "verified_at": utc_now_iso(),
        }
