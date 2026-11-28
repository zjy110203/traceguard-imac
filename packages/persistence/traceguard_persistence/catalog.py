"""测试资产目录：Workspace / TestIntent / TestCaseVersion / Oracle。

不变量：
- TestCaseVersion 内容不可变（`immutable=True`），流程状态（review_status）可流转；
- Oracle 版本化，Agent 不能批准（`approved_by_agent` 恒 False），审批人必须是具名角色；
- 只有 APPROVED 的用例版本才允许被正式执行（执行器强制校验）。

RUN-006 WP1-01 增强：
- 审核前必须为全部 required assertion 绑定"存在且已审批、同 Workspace、版本明确"的 Oracle；
- 审核通过时把 `oracle_version` 固定到断言上，执行端不得无条件使用最新版本；
- 审查人身份用主体类型校验（拒绝 agent:/llm:/system: 等非人类主体），并明确
  单机开发环境没有强认证，不宣称生产级 RBAC；
- 并发审核用 `review_revision` 做 CAS，只允许一次成功。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import func, select, update
from traceguard_contracts.models import OracleSpec, TestCaseVersion, TestIntent
from traceguard_core.errors import AppError, ErrorCode
from traceguard_core.ids import new_id, utc_now_iso

from . import stability_gate
from .db import Database
from .models import (
    DocRow,
    IntentRow,
    OracleRow,
    PromotionReceiptRow,
    TestCaseRow,
    TestCaseVersionRow,
    WorkspaceRow,
)

DEFAULT_WORKSPACE = "default"

#: RUN-019-R2：版本"作者内容"字段。审核/绑定可以追加流程元数据，但不得改动这些字段。
AUTHORING_FIELDS = (
    "intent_ref",
    "intent_text",
    "steps",
    "preconditions",
    "postconditions",
    "test_data_refs",
    "cleanup_policy",
    "run_config",
    "compile_source",
    "source_origin",
    "source_ref",
)
#: Oracle 绑定属于独立关联（审批前可变、审批后冻结），不计入作者内容摘要。
VOLATILE_ASSERTION_FIELDS = {"oracle_id", "oracle_version"}


def authoring_digest(doc: dict[str, Any]) -> str:
    """计算版本作者内容摘要（排除 Oracle 绑定与审核元数据）。

    用于把 `immutable=True` 从"流程约定"变成可验证不变量：
    - 创建时写入 `authoring_hash`；
    - 审核 / 绑定写库前重新计算，不一致即拒绝（说明历史业务内容被改写）。
    """
    assertions = []
    for a in doc.get("assertions") or []:
        if isinstance(a, dict):
            assertions.append({k: v for k, v in a.items() if k not in VOLATILE_ASSERTION_FIELDS})
        else:  # pragma: no cover - 历史脏数据按原样参与摘要
            assertions.append(a)
    payload = {key: doc.get(key) for key in AUTHORING_FIELDS}
    payload["assertions"] = assertions
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


#: 非人类主体标识：审核 / 审批 / 晋升一律拒绝（agent 可以"提案"，但不能"批准"）
NON_HUMAN_TOKENS = {
    "agent",
    "agents",
    "ai",
    "assistant",
    "bot",
    "llm",
    "model",
    "robot",
    "service",
    "system",
    "worker",
}


def _now() -> str:
    return utc_now_iso()


def _subject_tokens(actor: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", (actor or "").lower()) if t]


def is_non_human_actor(actor: str) -> bool:
    """判断主体是否为"非人类"（按命名空间/首段标识，而不是整串精确匹配）。

    这样 `agent:gpt`、`agent-1`、`LLM:deepseek`、`system:promotion` 都会被拒绝，
    不再存在"字符串精确匹配"的绕过空间。
    """
    tokens = _subject_tokens(actor)
    if not tokens:
        return True  # 空主体同样不可信
    return tokens[0] in NON_HUMAN_TOKENS


def require_human_actor(actor: str, *, field: str = "reviewer") -> str:
    value = (actor or "").strip()
    if not value:
        raise AppError(ErrorCode.PRECONDITION_FAILED, f"{field}_REQUIRED")
    if is_non_human_actor(value):
        raise AppError(
            ErrorCode.AUTHORIZATION_ERROR,
            f"{field.upper()}_MUST_BE_HUMAN: '{value}' 不是可用的具名人类主体",
        )
    return value


class CatalogService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._ensure_default_workspace()

    # ---------------- Workspace ----------------
    def _ensure_default_workspace(self) -> None:
        with self.db.session() as s:
            if not s.get(WorkspaceRow, DEFAULT_WORKSPACE):
                s.add(
                    WorkspaceRow(
                        workspace_id=DEFAULT_WORKSPACE,
                        name="Default Workspace",
                        description="TraceGuard 默认工作区",
                    )
                )

    def create_workspace(
        self, name: str, description: str = "", created_by: str = "system"
    ) -> dict[str, Any]:
        with self.db.session() as s:
            wid = f"ws_{new_id('x').split('_', 1)[1]}"
            s.add(
                WorkspaceRow(
                    workspace_id=wid,
                    name=name,
                    description=description,
                    created_by=created_by,
                )
            )
            return {
                "workspace_id": wid,
                "name": name,
                "description": description,
                "created_from": created_by,
                "created_by": created_by,
            }

    def list_workspaces(self) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.scalars(select(WorkspaceRow).order_by(WorkspaceRow.created_at)).all()
            return [
                {
                    "workspace_id": r.workspace_id,
                    "name": r.name,
                    "description": r.description,
                    "created_at": r.created_at,
                    "created_by": r.created_by,
                }
                for r in rows
            ]

    def get_workspace(self, workspace_id: str) -> dict[str, Any] | None:
        with self.db.session() as s:
            r = s.get(WorkspaceRow, workspace_id)
            if not r:
                return None
            return {
                "workspace_id": r.workspace_id,
                "name": r.name,
                "description": r.description,
                "created_at": r.created_at,
                "created_by": r.created_by,
            }

    def update_workspace(
        self, workspace_id: str, *, name: str | None = None, description: str | None = None
    ) -> dict[str, Any]:
        """更新 Workspace 基础信息。默认 Workspace 受保护，不允许改名或改写。"""
        if workspace_id == DEFAULT_WORKSPACE:
            raise AppError(
                ErrorCode.AUTHORIZATION_ERROR,
                "DEFAULT_WORKSPACE_PROTECTED: 默认工作区不允许编辑",
            )
        with self.db.session() as s:
            r = s.get(WorkspaceRow, workspace_id)
            if not r:
                raise AppError(ErrorCode.NOT_FOUND, "workspace not found")
            if name is not None:
                cleaned = str(name).strip()
                if not cleaned:
                    raise AppError(ErrorCode.VALIDATION_ERROR, "workspace name required")
                r.name = cleaned[:200]
            if description is not None:
                r.description = str(description)
            s.flush()
            return {
                "workspace_id": r.workspace_id,
                "name": r.name,
                "description": r.description,
                "created_at": r.created_at,
                "created_by": r.created_by,
            }

    # ---------------- TestIntent ----------------
    def create_intent(self, payload: dict[str, Any]) -> dict[str, Any]:
        clean = {k: v for k, v in payload.items() if k in TestIntent.model_fields}
        intent = TestIntent(**clean)
        with self.db.session() as s:
            if s.get(IntentRow, intent.intent_id) is not None:
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"INTENT_ID_EXISTS: {intent.intent_id} 已存在，不得跨 Workspace 复用 ID",
                )
            s.add(
                IntentRow(
                    intent_id=intent.intent_id,
                    workspace_id=payload.get("workspace_id", DEFAULT_WORKSPACE),
                    title=intent.title,
                    status=intent.status,
                    version=intent.version,
                    doc=intent.model_dump(),
                )
            )
        out = intent.model_dump()
        out["workspace_id"] = payload.get("workspace_id", DEFAULT_WORKSPACE)
        return out

    def list_intents(
        self,
        workspace_id: str | None = None,
        status: str | None = None,
        *,
        workspace_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.session() as s:
            q = select(IntentRow)
            if workspace_id:
                q = q.where(IntentRow.workspace_id == workspace_id)
            if workspace_ids is not None:
                q = q.where(IntentRow.workspace_id.in_(list(workspace_ids)))
            if status:
                q = q.where(IntentRow.status == status)
            rows = s.scalars(q.order_by(IntentRow.created_at.desc())).all()
            return [_intent_dict(r) for r in rows]

    def get_intent(self, intent_id: str) -> dict[str, Any] | None:
        with self.db.session() as s:
            r = s.get(IntentRow, intent_id)
            return _intent_dict(r) if r else None

    def update_intent_status(self, intent_id: str, status: str) -> dict[str, Any]:
        """需求状态机：拒绝非法跳转（RUN-019 WP1）。

        允许：DRAFT→REVIEW/DEPRECATED；REVIEW→APPROVED/DRAFT/DEPRECATED；
        APPROVED→DEPRECATED；DEPRECATED 为终态。
        """
        transitions = {
            "DRAFT": {"REVIEW", "DEPRECATED"},
            "REVIEW": {"APPROVED", "DRAFT", "DEPRECATED"},
            "APPROVED": {"DEPRECATED"},
            "DEPRECATED": set(),
        }
        if status not in transitions:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"invalid status {status}")
        with self.db.session() as s:
            r = s.get(IntentRow, intent_id)
            if not r:
                raise AppError(ErrorCode.NOT_FOUND, "intent not found")
            if status not in transitions.get(r.status, set()):
                raise AppError(
                    ErrorCode.PRECONDITION_FAILED,
                    f"INVALID_INTENT_TRANSITION: {r.status} -> {status}",
                )
            r.status = status
            r.updated_at = _now()
            doc = dict(r.doc or {})
            doc["status"] = status
            r.doc = doc
            s.flush()
            return _intent_dict(r)

    @staticmethod
    def _linked_testcase_count(s: Any, intent_id: str) -> int:
        return int(
            s.scalar(
                select(func.count())
                .select_from(TestCaseRow)
                .where(TestCaseRow.intent_ref == intent_id)
            )
            or 0
        )

    def linked_testcase_count(self, intent_id: str) -> int:
        with self.db.session() as s:
            return self._linked_testcase_count(s, intent_id)

    def update_intent(self, intent_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """编辑需求内容：保留原始来源、版本递增，并保护已编译用例的引用关系。"""
        editable = {
            "title",
            "description",
            "owner",
            "requirement_refs",
            "preconditions",
            "candidate_assertions",
            "business_context",
        }
        clean = {k: v for k, v in changes.items() if k in editable}
        if not clean:
            raise AppError(ErrorCode.VALIDATION_ERROR, "no editable fields provided")
        with self.db.session() as s:
            r = s.get(IntentRow, intent_id)
            if not r:
                raise AppError(ErrorCode.NOT_FOUND, "intent not found")
            if r.status in {"APPROVED", "DEPRECATED"} and self._linked_testcase_count(s, intent_id):
                raise AppError(
                    ErrorCode.PRECONDITION_FAILED,
                    "INTENT_HAS_LINKED_TESTCASES: 已有关联用例，请先废弃用例或新建需求版本",
                )
            doc = dict(r.doc or {})
            doc.setdefault("original_requirement_refs", list(doc.get("requirement_refs") or []))
            doc.setdefault("original_description", str(doc.get("description") or ""))
            doc.update(clean)
            next_version = int(r.version or 1) + 1
            doc["version"] = next_version
            doc["status"] = "DRAFT"  # 编辑后必须重新走评审
            doc["updated_at"] = _now()
            r.version = next_version
            r.status = "DRAFT"
            r.title = str(doc.get("title") or r.title)
            r.doc = doc
            r.updated_at = _now()
            s.flush()
            return _intent_dict(r)

    # ---------------- TestCase ----------------
    #: RUN-019-R2：可信候选来源 → 允许的血缘前缀（写库时一并记录）。
    TRUSTED_CANDIDATE_ORIGINS = {
        "compiler": "compiler_flow",
        "healed": "repair_sandbox",
    }

    def create_trusted_candidate(
        self,
        payload: dict[str, Any],
        *,
        source: str,
        source_ref: str,
        title: str = "",
        workspace_id: str = DEFAULT_WORKSPACE,
        review_status: str = "PENDING",
    ) -> dict[str, Any]:
        """服务端可信候选入口：Explorer Compiler / Repair 服务专用。

        公共 HTTP 只能创建 `compile_source="human"`；`compiler` / `healed` 候选必须
        经本方法写入，并携带来源血缘（exploration_id / proposal_id）。不接受 `human`，
        避免把"人工编写豁免"做成可被程序调用的后门。
        """
        clean_source = str(source or "").strip().lower()
        origin = self.TRUSTED_CANDIDATE_ORIGINS.get(clean_source)
        if not origin:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"TRUSTED_CANDIDATE_SOURCE_INVALID: '{source}'（只接受 compiler / healed）",
            )
        if not str(source_ref or "").strip():
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "TRUSTED_CANDIDATE_SOURCE_REF_REQUIRED: 可信候选必须携带来源血缘",
            )
        trusted = {
            **payload,
            "compile_source": clean_source,
            "source_origin": origin,
            "source_ref": str(source_ref),
        }
        # 版本号由 create_testcase 按行内 latest_version 递增，这里的 1 只是占位。
        trusted.setdefault("version", 1)
        trusted.setdefault("created_at", _now())
        return self.create_testcase(
            trusted, title=title, workspace_id=workspace_id, review_status=review_status
        )

    def mark_candidate_pending(
        self,
        testcase_id: str,
        version: int,
        *,
        verification: dict[str, Any],
        source_ref: str = "",
    ) -> dict[str, Any]:
        """RUN-020 WP2-T6：把**已通过真实回放**的候选从 DRAFT 推进到 PENDING。

        这不是人工审批（PENDING 只是进入审核队列），因此不要求人类主体；但必须满足：
        - 版本来源是服务端可信编译器流程（``compile_source=compiler`` + ``source_origin=compiler_flow``）；
        - 当前状态是 DRAFT（幂等：已 PENDING 直接返回，不重复推进）；
        - ``verification["executable"] == "true"``（未验证/验证失败一律拒绝）。

        推进记录写入 ``doc["preflight"]`` 与 ``doc["status_history"]``，可审计。
        """
        with self.db.session() as s:
            v = s.get(TestCaseVersionRow, f"{testcase_id}@{version}")
            if not v:
                raise AppError(ErrorCode.NOT_FOUND, "testcase version not found")
            doc = dict(v.doc or {})
            if v.review_status == "PENDING":
                return {
                    "testcase_id": testcase_id,
                    "version": version,
                    "review_status": "PENDING",
                    "idempotent": True,
                }
            if v.review_status != "DRAFT":
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"CANDIDATE_STATUS_NOT_DRAFT: 当前 {v.review_status}，不能推进为 PENDING",
                )
            if (
                str(doc.get("compile_source")) != "compiler"
                or str(doc.get("source_origin")) != "compiler_flow"
            ):
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "CANDIDATE_SOURCE_NOT_COMPILER: 只有编译器流程候选允许自动进入审核队列",
                )
            if str(verification.get("executable")) != "true":
                raise AppError(
                    ErrorCode.PRECONDITION_FAILED,
                    "CANDIDATE_NOT_EXECUTABLE: 未通过真实回放的候选不得进入审核队列",
                    details={"verification": verification},
                )
            doc["preflight"] = dict(verification)
            doc["preflight_source_ref"] = str(source_ref or doc.get("source_ref") or "")
            doc["status_history"] = list(doc.get("status_history") or []) + [
                {
                    "from": "DRAFT",
                    "to": "PENDING",
                    "reason": "PREFLIGHT_EXECUTABLE",
                    "runs": [r.get("run_id") for r in verification.get("runs") or []],
                    "at": utc_now_iso(),
                }
            ]
            doc["review_status"] = "PENDING"
            doc["authoring_hash"] = authoring_digest(doc)
            v.doc = doc
            v.review_status = "PENDING"
            v.review_revision = int(v.review_revision or 0) + 1
            row = s.get(TestCaseRow, testcase_id)
            if row is not None:
                row.review_status = "PENDING"
                row.updated_at = utc_now_iso()
            s.flush()
            return {
                "testcase_id": testcase_id,
                "version": version,
                "review_status": "PENDING",
                "idempotent": False,
            }

    def create_testcase(
        self,
        payload: dict[str, Any],
        *,
        title: str = "",
        workspace_id: str = DEFAULT_WORKSPACE,
        review_status: str = "DRAFT",
    ) -> dict[str, Any]:
        """创建用例新版本；已存在则递增版本，历史版本不被覆盖。

        入参允许携带展示用附加字段（review_history/workspace_id 等），
        进入契约模型前按 model_fields 过滤，避免历史字段污染新版本。
        """
        clean = {k: v for k, v in payload.items() if k in TestCaseVersion.model_fields}
        tc = TestCaseVersion(**clean)
        # 数据库无关的长度护栏：SQLite 不校验 VARCHAR 长度，PG 会直接抛 DataError(500)。
        # 这里显式返回校验错误，避免"本地过、CI/PG 崩"的差异。
        if tc.intent_ref and len(tc.intent_ref) > 255:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"intent_ref 过长（{len(tc.intent_ref)} > 255）：引用字段不得存放需求正文，"
                "正文请放 intent_text",
            )
        if title and len(title) > 300:
            raise AppError(ErrorCode.VALIDATION_ERROR, f"title 过长（{len(title)} > 300）")
        tc.review_status = review_status  # type: ignore[assignment]
        with self.db.session() as s:
            row = s.get(TestCaseRow, tc.testcase_id)
            if row is not None and (row.workspace_id or DEFAULT_WORKSPACE) != (
                workspace_id or DEFAULT_WORKSPACE
            ):
                raise AppError(
                    ErrorCode.AUTHORIZATION_ERROR,
                    f"CROSS_WORKSPACE_TESTCASE: {tc.testcase_id} 属于 workspace "
                    f"'{row.workspace_id}'，不能在 '{workspace_id}' 下追加版本",
                )
            if row is None:
                row = TestCaseRow(
                    testcase_id=tc.testcase_id,
                    workspace_id=workspace_id,
                    intent_ref=tc.intent_ref,
                    title=title or tc.testcase_id,
                    review_status=review_status,
                    latest_version=0,
                    compile_source=tc.compile_source,
                    doc={},
                )
                s.add(row)
                s.flush()
            next_version = (row.latest_version or 0) + 1
            if tc.version != next_version:
                tc.version = next_version
            version_doc = tc.model_dump()
            version_doc["review_status"] = review_status
            # RUN-019-R2：作者内容摘要随版本落库，后续审核/绑定写库前必须复核。
            version_doc["authoring_hash"] = authoring_digest(version_doc)
            s.add(
                TestCaseVersionRow(
                    id=f"{tc.testcase_id}@{tc.version}",
                    testcase_id=tc.testcase_id,
                    workspace_id=workspace_id,
                    version=tc.version,
                    review_status=review_status,
                    immutable=True,
                    doc=version_doc,
                )
            )
            row.latest_version = tc.version
            row.review_status = review_status
            row.updated_at = _now()
            if title:
                row.title = title
            s.flush()
            return version_doc

    def list_testcases(
        self,
        workspace_id: str | None = None,
        review_status: str | None = None,
        *,
        workspace_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.session() as s:
            q = select(TestCaseRow)
            if workspace_id:
                q = q.where(TestCaseRow.workspace_id == workspace_id)
            if workspace_ids is not None:
                q = q.where(TestCaseRow.workspace_id.in_(list(workspace_ids)))
            if review_status:
                q = q.where(TestCaseRow.review_status == review_status)
            rows = s.scalars(q.order_by(TestCaseRow.updated_at.desc())).all()
            out = []
            for r in rows:
                ver = s.get(TestCaseVersionRow, f"{r.testcase_id}@{r.latest_version}")
                out.append(
                    {
                        "testcase_id": r.testcase_id,
                        "title": r.title,
                        "workspace_id": r.workspace_id,
                        "intent_ref": r.intent_ref,
                        "review_status": r.review_status,
                        "latest_version": r.latest_version,
                        "compile_source": r.compile_source,
                        "step_count": len((ver.doc or {}).get("steps", [])) if ver else 0,
                        "assertion_count": len((ver.doc or {}).get("assertions", [])) if ver else 0,
                        "updated_at": r.updated_at,
                    }
                )
            return out

    def get_testcase(self, testcase_id: str) -> dict[str, Any] | None:
        with self.db.session() as s:
            r = s.get(TestCaseRow, testcase_id)
            if not r:
                return None
            ver = s.get(TestCaseVersionRow, f"{testcase_id}@{r.latest_version}")
            return {
                "testcase_id": r.testcase_id,
                "title": r.title,
                "workspace_id": r.workspace_id,
                "intent_ref": r.intent_ref,
                "review_status": r.review_status,
                "latest_version": r.latest_version,
                "compile_source": r.compile_source,
                "latest": dict(ver.doc or {}) if ver else None,
            }

    def list_versions(self, testcase_id: str) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.scalars(
                select(TestCaseVersionRow)
                .where(TestCaseVersionRow.testcase_id == testcase_id)
                .order_by(TestCaseVersionRow.version.desc())
            ).all()
            return [
                {
                    "testcase_id": r.testcase_id,
                    "version": r.version,
                    "review_status": r.review_status,
                    "immutable": r.immutable,
                    "created_at": r.created_at,
                    "doc": dict(r.doc or {}),
                }
                for r in rows
            ]

    def get_version(self, testcase_id: str, version: int) -> dict[str, Any] | None:
        with self.db.session() as s:
            r = s.get(TestCaseVersionRow, f"{testcase_id}@{version}")
            if not r:
                return None
            out = dict(r.doc or {})
            out["review_status"] = r.review_status
            # RUN-011 WP1：workspace 归属是行属性，不在 doc JSON 里。
            # 不回填会导致下游（稳定性回放的 Oracle 完整性、审核门禁、Repair）
            # 用默认 workspace 比较，非 default workspace 的用例永远 ORACLE_WORKSPACE_MISMATCH。
            out["workspace_id"] = r.workspace_id or DEFAULT_WORKSPACE
            out.setdefault("testcase_id", testcase_id)
            out.setdefault("version", version)
            return out

    def version_workspace(self, testcase_id: str, version: int) -> str | None:
        """指定版本的**权威** Workspace（RUN-011-R1.1 WP1：唯一来源，禁止采信请求体）。"""
        with self.db.session() as s:
            r = s.get(TestCaseVersionRow, f"{testcase_id}@{version}")
            return (r.workspace_id or DEFAULT_WORKSPACE) if r else None

    def version_row(self, testcase_id: str, version: int) -> dict[str, Any] | None:
        """版本行的归属信息（testcase_id / version / workspace_id）。"""
        with self.db.session() as s:
            r = s.get(TestCaseVersionRow, f"{testcase_id}@{version}")
            if not r:
                return None
            return {
                "id": r.id,
                "testcase_id": r.testcase_id,
                "version": r.version,
                "workspace_id": r.workspace_id or DEFAULT_WORKSPACE,
                "review_status": r.review_status,
            }

    def review_testcase(
        self,
        testcase_id: str,
        version: int,
        decision: str,
        reviewer: str,
        note: str = "",
        *,
        require_stability: bool = True,
    ) -> dict[str, Any]:
        """人工审核：APPROVED 前必须通过 Oracle 绑定门禁 **和** 稳定性回放门禁，并用修订号 CAS 防并发。

        RUN-007 WP1-01：Agent 生成的候选（`compile_source in {compiler, healed}`）必须存在
        "同版本、已完成、全样本终态、STABLE_PASS、Oracle 完整且版本固定" 的稳定性回放，
        否则不得 APPROVED。        人工编写版本（`compile_source == "human"`）显式记录豁免事实，
        不做静默跳过；豁免会写进 `review_history`，可审计。

        RUN-011-R1.2：`require_stability=False` 仅用于受信任的服务端内部
        历史迁移/数据修复路径；公共 HTTP 审核 API 固定传入 True，
        不允许客户端通过该参数跳过门禁。
        """
        if decision not in {"APPROVED", "REJECTED", "PENDING"}:
            raise AppError(ErrorCode.VALIDATION_ERROR, "decision must be APPROVED/REJECTED/PENDING")
        actor = require_human_actor(reviewer)
        with self.db.session() as s:
            v = s.get(TestCaseVersionRow, f"{testcase_id}@{version}")
            if not v:
                raise AppError(ErrorCode.NOT_FOUND, "testcase version not found")
            base_revision = int(v.review_revision or 0)
            doc = dict(v.doc or {})
            stored_hash = str(doc.get("authoring_hash") or "")
            if stored_hash and authoring_digest(doc) != stored_hash:
                raise AppError(
                    ErrorCode.CONFLICT,
                    "TESTCASE_VERSION_CONTENT_MUTATED: 历史版本的步骤/断言/配置已被改写，"
                    "拒绝在其上继续流转（必须新建版本）",
                )
            wsid = v.workspace_id or DEFAULT_WORKSPACE
            warnings: list[str] = list(doc.get("oracle_binding_warnings") or [])
            stability_evidence: dict[str, Any] | None = None
            stability_policy = ""

            if decision == "APPROVED":
                problems, warnings = self._oracle_gate(s, doc, workspace_id=wsid)
                if problems:
                    raise AppError(
                        ErrorCode.PRECONDITION_FAILED,
                        "ORACLE_BINDING_INCOMPLETE: " + "; ".join(problems[:6]),
                        details={"problems": problems, "warnings": warnings},
                    )
                doc = self._pin_oracle_versions(s, doc, workspace_id=wsid)
                doc["oracle_binding_warnings"] = warnings
                stability_evidence, stability_policy = self._stability_gate(
                    s,
                    testcase_id,
                    version,
                    doc,
                    workspace_id=wsid,
                    require=require_stability,
                )

            doc["review_status"] = decision
            doc["review_history"] = list(doc.get("review_history") or []) + [
                {
                    "decision": decision,
                    "reviewer": actor,
                    "note": note,
                    "at": _now(),
                    "review_revision": base_revision + 1,
                    "stability_policy": stability_policy,
                    "stability_evidence": stability_evidence,
                    # RUN-019-R2：来源血缘随审核留痕，人工豁免不再是"看不见的旁路"。
                    "source_provenance": {
                        "compile_source": str(doc.get("compile_source") or "human"),
                        "source_origin": str(doc.get("source_origin") or "legacy"),
                        "source_ref": str(doc.get("source_ref") or ""),
                    },
                }
            ]
            doc["review_revision"] = base_revision + 1
            # 历史版本（R2 之前）没有摘要：首次流转时建立基线，不回溯改写内容。
            doc["authoring_hash"] = stored_hash or authoring_digest(doc)

            # 行级 CAS：并发审核只有一个能推进修订号，另一个得到 CONFLICT
            result = s.execute(
                update(TestCaseVersionRow)
                .where(
                    TestCaseVersionRow.id == f"{testcase_id}@{version}",
                    TestCaseVersionRow.review_revision == base_revision,
                )
                .values(review_status=decision, doc=doc, review_revision=base_revision + 1)
            )
            if result.rowcount != 1:
                raise AppError(
                    ErrorCode.CONFLICT,
                    "CONCURRENT_REVIEW_CONFLICT: 该版本已被其他审核操作更新，请重新读取",
                )
            tc = s.get(TestCaseRow, testcase_id)
            if tc:
                tc.review_status = decision
                tc.updated_at = _now()
            s.flush()
            return {
                "testcase_id": testcase_id,
                "version": version,
                "review_status": decision,
                "reviewer": actor,
                "review_revision": base_revision + 1,
                "warnings": warnings,
            }

    # ------------------------------------------------------------ oracle binding
    def bind_oracles(
        self,
        testcase_id: str,
        version: int,
        bindings: dict[str, dict[str, Any]],
        *,
        actor: str,
    ) -> dict[str, Any]:
        """把 Oracle 绑定到具体 Assertion（只提案绑定，不等于审批）。

        `bindings`：`{assertion_id: {"oracle_id": ..., "oracle_version": int|None}}`
        校验：断言存在、Oracle 存在、已审批、同 Workspace、断言与 Oracle 声明一致。
        已 APPROVED 的版本不允许再改绑定（必须新建版本，保持版本不可变语义）。
        """
        actor = require_human_actor(actor, field="actor")
        if not bindings:
            raise AppError(ErrorCode.VALIDATION_ERROR, "bindings 不能为空")
        with self.db.session() as s:
            v = s.get(TestCaseVersionRow, f"{testcase_id}@{version}")
            if not v:
                raise AppError(ErrorCode.NOT_FOUND, "testcase version not found")
            if v.review_status == "APPROVED":
                raise AppError(
                    ErrorCode.PRECONDITION_FAILED,
                    "APPROVED_VERSION_CONTENT_IMMUTABLE: 请创建新版本后再绑定 Oracle",
                )
            doc = dict(v.doc or {})
            stored_hash = str(doc.get("authoring_hash") or "")
            if stored_hash and authoring_digest(doc) != stored_hash:
                raise AppError(
                    ErrorCode.CONFLICT,
                    "TESTCASE_VERSION_CONTENT_MUTATED: 历史版本的步骤/断言/配置已被改写，"
                    "拒绝继续绑定 Oracle（必须新建版本）",
                )
            wsid = v.workspace_id or DEFAULT_WORKSPACE
            assertions = {a.get("assertion_id"): a for a in doc.get("assertions") or []}
            bound: dict[str, Any] = dict(doc.get("oracle_bindings") or {})
            warnings: list[str] = list(doc.get("oracle_binding_warnings") or [])
            for assertion_id, spec in bindings.items():
                if assertion_id not in assertions:
                    raise AppError(ErrorCode.VALIDATION_ERROR, f"UNKNOWN_ASSERTION: {assertion_id}")
                oracle_id = str(spec.get("oracle_id") or "")
                version_hint = spec.get("oracle_version")
                row = self._resolve_oracle(s, oracle_id, version_hint, workspace_id=wsid)
                mismatch = str(row.assertion_id or "") not in ("", str(assertion_id))
                if mismatch:
                    # 语义复用：记录事实并显式告警，不静默假装"这条 Oracle 就是为它写的"
                    warnings.append(
                        f"ORACLE_REUSED_ACROSS_ASSERTIONS: {oracle_id}"
                        f"(声明用于 {row.assertion_id}) -> {assertion_id}"
                    )
                assertions[assertion_id]["oracle_id"] = oracle_id
                assertions[assertion_id]["oracle_version"] = int(row.version)
                bound[assertion_id] = {
                    "oracle_id": oracle_id,
                    "oracle_version": int(row.version),
                    "workspace_id": row.workspace_id,
                    "approved": bool(row.approved),
                    "approved_by": row.approved_by,
                    "oracle_assertion_id": row.assertion_id,
                    "assertion_id_mismatch": mismatch,
                    "bound_by": actor,
                    "bound_at": _now(),
                }
            doc["assertions"] = list(assertions.values())
            doc["oracle_bindings"] = bound
            doc["oracle_binding_warnings"] = warnings
            doc["binding_history"] = list(doc.get("binding_history") or []) + [
                {"actor": actor, "bindings": bound, "warnings": warnings, "at": _now()}
            ]
            doc["authoring_hash"] = stored_hash or authoring_digest(doc)
            v.doc = doc
            s.flush()
            return {
                "testcase_id": testcase_id,
                "version": version,
                "review_status": v.review_status,
                "oracle_bindings": bound,
                "warnings": warnings,
            }

    def _resolve_oracle(
        self,
        s: Any,
        oracle_id: str,
        version: int | None,
        *,
        workspace_id: str,
    ) -> OracleRow:
        """解析 Oracle 行并做存在性/审批/Workspace 校验。"""
        if not oracle_id:
            raise AppError(ErrorCode.VALIDATION_ERROR, "ORACLE_ID_REQUIRED")
        if version is not None:
            row = s.get(OracleRow, f"{oracle_id}@{int(version)}")
        else:
            row = s.scalar(
                select(OracleRow)
                .where(OracleRow.oracle_id == oracle_id)
                .order_by(OracleRow.version.desc())
                .limit(1)
            )
        if row is None:
            raise AppError(
                ErrorCode.NOT_FOUND, f"ORACLE_NOT_FOUND: {oracle_id}@{version or 'latest'}"
            )
        if (row.workspace_id or DEFAULT_WORKSPACE) != (workspace_id or DEFAULT_WORKSPACE):
            raise AppError(
                ErrorCode.AUTHORIZATION_ERROR,
                f"CROSS_WORKSPACE_ORACLE: {oracle_id} 属于 {row.workspace_id}",
            )
        if not row.approved:
            raise AppError(
                ErrorCode.PRECONDITION_FAILED, f"ORACLE_NOT_APPROVED: {oracle_id}@{row.version}"
            )
        approval = (row.doc or {}).get("approval_history") or []
        approver = row.approved_by or next(
            (a.get("approved_by") for a in reversed(approval) if a.get("approved")), ""
        )
        if not approver or is_non_human_actor(str(approver)):
            raise AppError(
                ErrorCode.PRECONDITION_FAILED,
                f"ORACLE_APPROVER_NOT_HUMAN: {oracle_id}@{row.version}",
            )
        return row

    def _oracle_gate(
        self, s: Any, doc: dict[str, Any], *, workspace_id: str
    ) -> tuple[list[str], list[str]]:
        """审核门禁：全部 required assertion 必须绑定合法、已审批、同 Workspace 的 Oracle。

        返回 (problems, warnings)：problems 非空则不得 APPROVED；
        warnings 记录"跨断言复用 Oracle"等需要人看到但不阻断的事实。
        """
        problems: list[str] = []
        warnings: list[str] = []
        assertions = doc.get("assertions") or []
        if not assertions:
            return ["NO_ASSERTIONS: 用例必须至少有一条断言"], []
        if not any(a.get("required", True) for a in assertions):
            return ["NO_REQUIRED_ASSERTION: 空必需断言集非法"], []
        for a in assertions:
            aid = a.get("assertion_id")
            if not a.get("required", True):
                continue
            oracle_id = a.get("oracle_id")
            if not oracle_id:
                problems.append(f"MISSING_ORACLE: {aid}")
                continue
            try:
                row = self._resolve_oracle(
                    s, str(oracle_id), a.get("oracle_version"), workspace_id=workspace_id
                )
            except AppError as exc:
                problems.append(f"{exc.message} ({aid})")
                continue
            if str(row.assertion_id or "") not in ("", str(aid)):
                warnings.append(
                    f"ORACLE_REUSED_ACROSS_ASSERTIONS: {oracle_id}"
                    f"(声明用于 {row.assertion_id}) -> {aid}"
                )
        return problems, warnings

    def _pin_oracle_versions(
        self, s: Any, doc: dict[str, Any], *, workspace_id: str
    ) -> dict[str, Any]:
        """审核通过时把 Oracle 版本固定写入断言，避免每次执行都用"最新版本"。"""
        pinned: dict[str, Any] = dict(doc.get("oracle_bindings") or {})
        for a in doc.get("assertions") or []:
            if not a.get("oracle_id"):
                continue
            row = self._resolve_oracle(
                s, str(a["oracle_id"]), a.get("oracle_version"), workspace_id=workspace_id
            )
            a["oracle_version"] = int(row.version)
            pinned[a["assertion_id"]] = {
                **(pinned.get(a["assertion_id"]) or {}),
                "oracle_id": a["oracle_id"],
                "oracle_version": int(row.version),
                "approved": True,
                "approved_by": row.approved_by,
                "workspace_id": row.workspace_id,
                "pinned_at": _now(),
            }
        doc["oracle_bindings"] = pinned
        doc["oracle_binding_frozen"] = True
        return doc

    def latest_approved_version(self, testcase_id: str) -> dict[str, Any] | None:
        with self.db.session() as s:
            row = s.scalar(
                select(TestCaseVersionRow)
                .where(
                    TestCaseVersionRow.testcase_id == testcase_id,
                    TestCaseVersionRow.review_status == "APPROVED",
                )
                .order_by(TestCaseVersionRow.version.desc())
                .limit(1)
            )
            if not row:
                return None
            return dict(row.doc or {})

    # ------------------------------------------------------- stability gate (F08)
    def _replay_oracle_problems(
        self,
        s: Any,
        version_doc: dict[str, Any],
        replay_doc: dict[str, Any],
        *,
        workspace_id: str,
    ) -> list[str]:
        """审核时重新核验：回放固定的 Oracle 版本必须与本次审核绑定的版本一致。

        缺少这一步时，"回放使用 Oracle v1 → 审核前 Oracle 升到 v2" 会沿用
        v1 的 STABLE_PASS 结论，等于用旧业务预期批准新断言。
        """
        pinned_at_replay = dict(replay_doc.get("oracle_versions") or {})
        problems: list[str] = []
        for a in version_doc.get("assertions") or []:
            if not a.get("required", True):
                continue
            aid = str(a.get("assertion_id") or "")
            oracle_id = a.get("oracle_id")
            version = a.get("oracle_version")
            if not oracle_id or version is None:
                problems.append(f"ORACLE_NOT_PINNED_AT_REVIEW: {aid}")
                continue
            expected = f"{oracle_id}@{int(version)}"
            actual = str(pinned_at_replay.get(aid) or "")
            if actual != expected:
                problems.append(
                    f"STABILITY_ORACLE_VERSION_CHANGED: {aid} replay={actual or 'MISSING'} "
                    f"review={expected}"
                )
                continue
            row = s.get(OracleRow, expected)
            if row is None:
                problems.append(f"STABILITY_ORACLE_VERSION_MISSING: {expected}")
            elif not row.approved:
                problems.append(f"STABILITY_ORACLE_NOT_APPROVED: {expected}")
            elif str(row.workspace_id) != str(workspace_id or ""):
                problems.append(f"STABILITY_ORACLE_WORKSPACE_MISMATCH: {expected}")
        return problems

    def _best_replay(
        self,
        s: Any,
        testcase_id: str,
        version: int,
        doc: dict[str, Any],
        *,
        workspace_id: str,
    ) -> tuple[list[str], dict[str, Any] | None]:
        """从同版本回放中选出问题最少的一条；返回 (problems, replay_doc)。"""
        version_ref = f"{testcase_id}@{version}"
        rows = s.scalars(
            select(DocRow)
            .where(DocRow.kind == stability_gate.REPLAY_KIND, DocRow.ref_id == version_ref)
            .order_by(DocRow.created_at.desc())
            .limit(20)
        ).all()
        if not rows:
            return (
                [
                    f"STABILITY_REPLAY_REQUIRED: {version_ref} 没有任何稳定性回放记录"
                    f"（compile_source={doc.get('compile_source') or 'human'}）"
                ],
                None,
            )

        best: list[str] | None = None
        best_doc: dict[str, Any] | None = None
        for row in rows:
            replay = row.doc or {}
            problems = stability_gate.replay_problems(replay, version_ref)
            # RUN-013 WP3：回放结论只对"当时固定的 Oracle 版本"有效。
            # 审核时若绑定/审批到了不同版本，必须重跑回放，不能沿用旧结论。
            problems = problems + self._replay_oracle_problems(
                s, doc, replay, workspace_id=workspace_id
            )
            if not problems:
                return [], replay
            if best is None or len(problems) < len(best):
                best, best_doc = problems, replay
        return best or ["STABILITY_REPLAY_INVALID"], best_doc

    def stability_gate_preview(
        self, testcase_id: str, version: int, *, workspace_id: str | None = None
    ) -> tuple[list[str], dict[str, Any] | None]:
        """只读预检：与审核事务使用同一套规则（含 Oracle 版本重核验）。"""
        with self.db.session() as s:
            v = s.get(TestCaseVersionRow, f"{testcase_id}@{version}")
            if not v:
                raise AppError(ErrorCode.NOT_FOUND, "testcase version not found")
            doc = dict(v.doc or {})
            wsid = workspace_id or v.workspace_id or DEFAULT_WORKSPACE
            if str(doc.get("compile_source") or "human") == "human":
                return [], None
            try:
                doc = self._pin_oracle_versions(s, doc, workspace_id=wsid)
            except AppError:
                # 绑定不完整时由审核路径给出更精确的 ORACLE_BINDING_INCOMPLETE；
                # 预检不吞掉问题，继续用未固定的 doc 计算回放问题。
                pass
            return self._best_replay(s, testcase_id, version, doc, workspace_id=wsid)

    def _stability_gate(
        self,
        s: Any,
        testcase_id: str,
        version: int,
        doc: dict[str, Any],
        *,
        workspace_id: str,
        require: bool = True,
    ) -> tuple[dict[str, Any] | None, str]:
        """正式审核的稳定性回放入口。

        返回 `(evidence, policy)`：
        - `policy = "ENFORCED"`：采纳了一条合法回放，`evidence` 是留痕摘要；
        - `policy = "EXEMPT_HUMAN_AUTHORED"`：人工编写版本，记录豁免事实（不是静默跳过）；
        - `policy = "SKIPPED_BY_CALLER"`：调用方显式 `require_stability=False`（仅用于
          历史数据修复/迁移，正常审核路径不得使用）。
        """
        compile_source = str(doc.get("compile_source") or "human")
        if not require:
            return None, "SKIPPED_BY_CALLER"
        if compile_source == "human":
            # 人工编写用例没有"候选晋升"语义；仍然留痕，便于审计追溯
            return None, "EXEMPT_HUMAN_AUTHORED"

        version_ref = f"{testcase_id}@{version}"
        problems, replay_doc = self._best_replay(
            s, testcase_id, version, doc, workspace_id=workspace_id
        )
        if not problems and replay_doc is not None:
            return stability_gate.gate_evidence(replay_doc), "ENFORCED"
        raise AppError(
            ErrorCode.PRECONDITION_FAILED,
            "STABILITY_REPLAY_GATE_FAILED: " + "; ".join((problems or [])[:6]),
            details={
                "problems": problems or [],
                "testcase_version_ref": version_ref,
                "compile_source": compile_source,
            },
        )

    # --------------------------------------------------- atomic promotion (CAS)
    def approved_version_number(self, testcase_id: str) -> int:
        """当前正式（APPROVED）版本号；0 表示还没有正式版本。"""
        with self.db.session() as s:
            return self._approved_version_in_session(s, testcase_id)

    @staticmethod
    def _approved_version_in_session(s: Any, testcase_id: str) -> int:
        value = s.scalar(
            select(TestCaseVersionRow.version)
            .where(
                TestCaseVersionRow.testcase_id == testcase_id,
                TestCaseVersionRow.review_status == "APPROVED",
            )
            .order_by(TestCaseVersionRow.version.desc())
            .limit(1)
        )
        return int(value or 0)

    def promote_version_cas(
        self,
        testcase_id: str,
        *,
        base_version: int,
        candidate: dict[str, Any],
        workspace_id: str = DEFAULT_WORKSPACE,
        title: str = "",
        idempotency_key: str = "",
        proposal_id: str = "",
    ) -> dict[str, Any]:
        """正式版本晋升：比较 + 写入 + 幂等回执在同一个数据库事务内完成（真正原子 CAS）。

        两个基于同一 base_version 的并发晋升只允许一个成功，另一个得到 VERSION_CONFLICT；
        绝不"先在事务 A 比较，再在事务 B 无条件创建版本"。

        RUN-007 WP1-02：传 `idempotency_key` 时，回执与版本指针在同一事务提交，
        因此"CAS 已提交但进程随后崩溃"的重试会命中回执并返回原结果，
        不会被误判成 VERSION_CONFLICT。
        """
        with self.db.session() as s:
            replay = self._receipt_replay(
                s,
                idempotency_key,
                proposal_id,
                kind="PROMOTE",
                testcase_id=testcase_id,
                workspace_id=workspace_id,
                base_version=base_version,
            )
            if replay is not None:
                return replay
            row = s.get(TestCaseRow, testcase_id)
            if row is None:
                raise AppError(ErrorCode.NOT_FOUND, "testcase not found")
            current = self._approved_version_in_session(s, testcase_id)
            if current != base_version:
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"VERSION_CONFLICT: current_approved={current} base={base_version}",
                    details={"current_approved_version": current, "base_version": base_version},
                )
            expected_latest = int(row.latest_version or 0)
            new_version = max(expected_latest, current) + 1
            doc = self._promoted_doc(candidate, new_version=new_version)
            # RUN-019-R2：晋升是服务端可信路径，来源血缘固定为 repair_promotion + 提案 ID。
            doc["source_origin"] = "repair_promotion"
            doc["source_ref"] = proposal_id or str(doc.get("source_ref") or "")
            doc["authoring_hash"] = authoring_digest(doc)
            updated = s.execute(
                update(TestCaseRow)
                .where(
                    TestCaseRow.testcase_id == testcase_id,
                    TestCaseRow.latest_version == expected_latest,
                )
                .values(
                    latest_version=new_version,
                    review_status="APPROVED",
                    updated_at=_now(),
                    compile_source=doc.get("compile_source", row.compile_source),
                    title=title or row.title,
                )
            )
            if updated.rowcount != 1:
                raise AppError(
                    ErrorCode.CONFLICT,
                    "VERSION_CONFLICT: latest_version 已被并发修改",
                )
            s.add(
                TestCaseVersionRow(
                    id=f"{testcase_id}@{new_version}",
                    testcase_id=testcase_id,
                    workspace_id=workspace_id,
                    version=new_version,
                    review_status="APPROVED",
                    review_revision=1,
                    immutable=True,
                    doc=doc,
                )
            )
            self._write_receipt(
                s,
                idempotency_key=idempotency_key,
                kind="PROMOTE",
                proposal_id=proposal_id,
                testcase_id=testcase_id,
                workspace_id=workspace_id,
                base_version=base_version,
                target_version=new_version,
                result={"version": new_version, "testcase_id": testcase_id, "kind": "PROMOTE"},
            )
            s.flush()
            return doc

    def rollback_version_cas(
        self,
        testcase_id: str,
        *,
        promoted_version: int,
        restored: dict[str, Any],
        workspace_id: str = DEFAULT_WORKSPACE,
        title: str = "",
        idempotency_key: str = "",
        proposal_id: str = "",
    ) -> dict[str, Any]:
        """回滚：只有"当前正式版本仍是本提案晋升的版本"时才允许回滚。

        与晋升相同：幂等回执与版本指针在同一事务提交，重试可确定性恢复。
        """
        with self.db.session() as s:
            replay = self._receipt_replay(
                s,
                idempotency_key,
                proposal_id,
                kind="ROLLBACK",
                testcase_id=testcase_id,
                workspace_id=workspace_id,
                base_version=promoted_version,
            )
            if replay is not None:
                return replay
            row = s.get(TestCaseRow, testcase_id)
            if row is None:
                raise AppError(ErrorCode.NOT_FOUND, "testcase not found")
            current = self._approved_version_in_session(s, testcase_id)
            if current != promoted_version:
                raise AppError(
                    ErrorCode.CONFLICT,
                    f"ROLLBACK_CONFLICT: current_approved={current} promoted={promoted_version}",
                    details={
                        "current_approved_version": current,
                        "promoted_version": promoted_version,
                    },
                )
            expected_latest = int(row.latest_version or 0)
            new_version = max(expected_latest, current) + 1
            doc = self._promoted_doc(restored, new_version=new_version)
            # RUN-019-R2：回滚同样由服务端可信路径产生，血缘指向触发回滚的提案。
            doc["source_origin"] = "repair_rollback"
            doc["source_ref"] = proposal_id or str(doc.get("source_ref") or "")
            doc["authoring_hash"] = authoring_digest(doc)
            updated = s.execute(
                update(TestCaseRow)
                .where(
                    TestCaseRow.testcase_id == testcase_id,
                    TestCaseRow.latest_version == expected_latest,
                )
                .values(
                    latest_version=new_version,
                    review_status="APPROVED",
                    updated_at=_now(),
                    title=title or row.title,
                )
            )
            if updated.rowcount != 1:
                raise AppError(ErrorCode.CONFLICT, "ROLLBACK_CONFLICT: latest_version 已被并发修改")
            s.add(
                TestCaseVersionRow(
                    id=f"{testcase_id}@{new_version}",
                    testcase_id=testcase_id,
                    workspace_id=workspace_id,
                    version=new_version,
                    review_status="APPROVED",
                    review_revision=1,
                    immutable=True,
                    doc=doc,
                )
            )
            self._write_receipt(
                s,
                idempotency_key=idempotency_key,
                kind="ROLLBACK",
                proposal_id=proposal_id,
                testcase_id=testcase_id,
                workspace_id=workspace_id,
                base_version=promoted_version,
                target_version=new_version,
                result={"version": new_version, "testcase_id": testcase_id, "kind": "ROLLBACK"},
            )
            s.flush()
            return doc

    # -------------------------------------------------------- promotion receipts
    @staticmethod
    def _receipt_identity(row: PromotionReceiptRow) -> dict[str, Any]:
        return {
            "idempotency_key": row.idempotency_key,
            "kind": row.kind,
            "proposal_id": row.proposal_id,
            "testcase_id": row.testcase_id,
            "workspace_id": row.workspace_id,
            "base_version": int(row.base_version or 0),
            "target_version": int(row.target_version or 0),
        }

    @staticmethod
    def _assert_receipt_identity(
        row: PromotionReceiptRow,
        *,
        kind: str,
        proposal_id: str,
        testcase_id: str,
        workspace_id: str,
        base_version: int,
    ) -> None:
        """回执必须严格绑定同一动作的完整身份。

        RUN-007-FINALIZATION-2（WP1-B）：只按幂等键命中就返回 `row.result` 会让
        "Proposal B 复用 Proposal A 的 key" 直接拿到 A 的 promoted_version，
        于是 B 被错误标记为 PROMOTED。这里逐字段比对，任一不一致都显式冲突。
        """
        mismatched: list[dict[str, Any]] = []
        expected = {
            "kind": kind,
            "proposal_id": proposal_id,
            "testcase_id": testcase_id,
            "workspace_id": workspace_id,
        }
        actual = CatalogService._receipt_identity(row)
        for field, want in expected.items():
            got = actual.get(field)
            if str(got or "") != str(want or ""):
                mismatched.append({"field": field, "receipt": got, "request": want})
        if int(actual.get("base_version") or 0) != int(base_version or 0):
            mismatched.append(
                {
                    "field": "base_version",
                    "receipt": int(actual.get("base_version") or 0),
                    "request": int(base_version or 0),
                }
            )
        if mismatched:
            raise AppError(
                ErrorCode.CONFLICT,
                "IDEMPOTENCY_KEY_REUSED: 该幂等键已绑定到另一个动作/提案/用例/基线版本，"
                "禁止跨 Proposal 或跨操作类型复用",
                details={
                    "idempotency_key": row.idempotency_key,
                    "mismatched": mismatched,
                    "receipt": actual,
                },
            )

    @staticmethod
    def _receipt_replay(
        s: Any,
        idempotency_key: str,
        proposal_id: str,
        *,
        kind: str,
        testcase_id: str = "",
        workspace_id: str = "",
        base_version: int = 0,
    ) -> dict[str, Any] | None:
        """命中已提交的回执 → 返回原结果（幂等重放），不再动版本指针。

        两个来源：
        1. 同一幂等键（正常重试）——必须身份完全一致，否则显式 CONFLICT；
        2. 同一 proposal 的同类回执（不同幂等键重试同一动作）——同样校验身份，
           避免另一个用例/工作区/基线版本的同名 proposal 复用结果。
        """
        if idempotency_key:
            row = s.get(PromotionReceiptRow, idempotency_key)
            if row is not None:
                CatalogService._assert_receipt_identity(
                    row,
                    kind=kind,
                    proposal_id=proposal_id,
                    testcase_id=testcase_id,
                    workspace_id=workspace_id,
                    base_version=base_version,
                )
                return {**dict(row.result or {}), "idempotent_hit": True, "matched_by": "key"}
        if proposal_id:
            row = s.scalar(
                select(PromotionReceiptRow)
                .where(
                    PromotionReceiptRow.proposal_id == proposal_id,
                    PromotionReceiptRow.kind == kind,
                )
                .order_by(PromotionReceiptRow.created_at.desc())
                .limit(1)
            )
            if row is not None:
                CatalogService._assert_receipt_identity(
                    row,
                    kind=kind,
                    proposal_id=proposal_id,
                    testcase_id=testcase_id,
                    workspace_id=workspace_id,
                    base_version=base_version,
                )
                return {**dict(row.result or {}), "idempotent_hit": True, "matched_by": "proposal"}
        return None

    @staticmethod
    def _write_receipt(
        s: Any,
        *,
        idempotency_key: str,
        kind: str,
        proposal_id: str,
        testcase_id: str,
        workspace_id: str,
        base_version: int,
        target_version: int,
        result: dict[str, Any],
    ) -> None:
        if not idempotency_key:
            return
        existing = s.get(PromotionReceiptRow, idempotency_key)
        if existing is not None:
            # 同一事务内重复写回执：只有身份一致才保持第一次结果；否则必须冲突，
            # 绝不能把已属于别的提案的回执悄悄覆盖或复用。
            CatalogService._assert_receipt_identity(
                existing,
                kind=kind,
                proposal_id=proposal_id,
                testcase_id=testcase_id,
                workspace_id=workspace_id,
                base_version=base_version,
            )
            return
        s.add(
            PromotionReceiptRow(
                idempotency_key=idempotency_key,
                kind=kind,
                proposal_id=proposal_id,
                testcase_id=testcase_id,
                workspace_id=workspace_id,
                base_version=base_version,
                target_version=target_version,
                result=result,
                created_at=_now(),
            )
        )

    def record_receipt(
        self,
        *,
        idempotency_key: str,
        kind: str,
        proposal_id: str,
        testcase_id: str,
        workspace_id: str,
        base_version: int,
        target_version: int,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """为历史 PROMOTED 提案补写**持久化**回执（不是内存临时字典）。

        旧数据里存在"已晋升但没有回执"的提案；补回执必须真正落库，
        否则下一次重试仍然拿不到回执，幂等语义是假的。
        """
        if not idempotency_key:
            raise AppError(ErrorCode.VALIDATION_ERROR, "idempotency_key 不能为空")
        with self.db.session() as s:
            self._write_receipt(
                s,
                idempotency_key=idempotency_key,
                kind=kind,
                proposal_id=proposal_id,
                testcase_id=testcase_id,
                workspace_id=workspace_id,
                base_version=base_version,
                target_version=target_version,
                result=result,
            )
            s.flush()
            row = s.get(PromotionReceiptRow, idempotency_key)
            return self._receipt_identity(row) if row else {}

    def get_promotion_receipt(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.db.session() as s:
            row = s.get(PromotionReceiptRow, idempotency_key)
            return _receipt_dict(row) if row else None

    def find_promotion_receipt(
        self, proposal_id: str, *, kind: str | None = None
    ) -> dict[str, Any] | None:
        with self.db.session() as s:
            q = select(PromotionReceiptRow).where(PromotionReceiptRow.proposal_id == proposal_id)
            if kind:
                q = q.where(PromotionReceiptRow.kind == kind)
            row = s.scalar(q.order_by(PromotionReceiptRow.created_at.desc()).limit(1))
            return _receipt_dict(row) if row else None

    @staticmethod
    def _promoted_doc(candidate: dict[str, Any], *, new_version: int) -> dict[str, Any]:
        """构造正式版本文档：断言与 Oracle 绑定原样保留，不因晋升而放宽。"""
        doc = {
            k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
            for k, v in candidate.items()
        }
        doc.pop("review_history", None)
        doc["version"] = new_version
        doc["review_status"] = "APPROVED"
        doc["created_at"] = _now()
        return doc

    # ---------------- Oracle ----------------
    def create_oracle(
        self,
        payload: dict[str, Any],
        *,
        approved_by: str = "",
        approval_note: str = "",
        approved: bool = False,
    ) -> dict[str, Any]:
        spec = OracleSpec(**{k: v for k, v in payload.items() if k in OracleSpec.model_fields})
        with self.db.session() as s:
            prev = s.scalar(
                select(OracleRow)
                .where(OracleRow.oracle_id == spec.oracle_id)
                .order_by(OracleRow.version.desc())
                .limit(1)
            )
            if prev and (prev.workspace_id or DEFAULT_WORKSPACE) != (
                payload.get("workspace_id", DEFAULT_WORKSPACE)
            ):
                raise AppError(
                    ErrorCode.AUTHORIZATION_ERROR,
                    f"CROSS_WORKSPACE_ORACLE: {spec.oracle_id} 已属于 workspace "
                    f"'{prev.workspace_id}'，不能在 '{payload.get('workspace_id')}' 下追加版本",
                )
            version = (prev.version + 1) if prev else spec.version
            spec.version = version
            if approved:
                # 主体类型校验（不接受 agent:*/llm:*/system:* 等非人类主体）
                approved_by = require_human_actor(approved_by, field="approved_by")
            doc = spec.model_dump()
            history = list((prev.doc or {}).get("approval_history") or []) if prev else []
            history.append(
                {
                    "approved": approved,
                    "approved_by": approved_by,
                    "note": approval_note,
                    "at": _now(),
                }
            )
            doc["approval_history"] = history
            # OracleManager 校验读取 expectation_approval，必须与行级审批状态一致
            doc["expectation_approval"] = {
                "approved": bool(approved),
                "approver": approved_by,
                "note": approval_note,
                "at": doc["approval_history"][-1]["at"],
            }
            s.add(
                OracleRow(
                    id=f"{spec.oracle_id}@{version}",
                    oracle_id=spec.oracle_id,
                    workspace_id=payload.get("workspace_id", DEFAULT_WORKSPACE),
                    version=version,
                    assertion_id=spec.assertion_id,
                    approved=approved,
                    approved_by=approved_by,
                    doc=doc,
                )
            )
            doc["approved"] = bool(approved)
            doc["approved_by"] = approved_by
            doc["workspace_id"] = payload.get("workspace_id", DEFAULT_WORKSPACE)
            s.flush()
            return doc

    def list_oracle_versions(self, oracle_id: str) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.scalars(
                select(OracleRow)
                .where(OracleRow.oracle_id == oracle_id)
                .order_by(OracleRow.version.asc())
            ).all()
            return [
                {
                    "oracle_id": r.oracle_id,
                    "version": r.version,
                    "workspace_id": r.workspace_id,
                    "approved": bool(r.approved),
                    "approved_by": r.approved_by,
                    "approval_history": list((r.doc or {}).get("approval_history") or []),
                    "created_at": r.created_at,
                }
                for r in rows
            ]

    def oracle_references(self, oracle_id: str, version: int | None = None) -> list[dict[str, Any]]:
        """反向查询哪些 TestCase 版本断言引用了该 Oracle（含固定版本）。"""
        refs: list[dict[str, Any]] = []
        with self.db.session() as s:
            rows = s.scalars(select(TestCaseVersionRow)).all()
            for r in rows:
                for assertion in (r.doc or {}).get("assertions") or []:
                    if assertion.get("oracle_id") != oracle_id:
                        continue
                    pinned = assertion.get("oracle_version")
                    if version is not None and pinned is not None and int(pinned) != version:
                        continue
                    refs.append(
                        {
                            "testcase_id": r.testcase_id,
                            "version": r.version,
                            "assertion_id": assertion.get("assertion_id"),
                            "oracle_version": pinned,
                            "review_status": r.review_status,
                            "workspace_id": r.workspace_id,
                        }
                    )
        return refs

    def approve_oracle(
        self, oracle_id: str, version: int, approved_by: str, note: str = ""
    ) -> dict[str, Any]:
        """基于既有版本创建新版本并完成审批；历史版本不可覆盖。"""
        previous = self.get_oracle(oracle_id, version)
        if not previous:
            raise AppError(ErrorCode.NOT_FOUND, "oracle version not found")
        payload = {k: v for k, v in previous.items() if k in OracleSpec.model_fields}
        payload["oracle_id"] = oracle_id
        payload["workspace_id"] = previous["workspace_id"]
        return self.create_oracle(
            payload,
            approved_by=require_human_actor(approved_by, field="approved_by"),
            approval_note=note,
            approved=True,
        )

    def get_oracle(self, oracle_id: str, version: int | None = None) -> dict[str, Any] | None:
        with self.db.session() as s:
            if version is not None:
                r = s.get(OracleRow, f"{oracle_id}@{version}")
            else:
                r = s.scalar(
                    select(OracleRow)
                    .where(OracleRow.oracle_id == oracle_id)
                    .order_by(OracleRow.version.desc())
                    .limit(1)
                )
            if not r:
                return None
            doc = dict(r.doc or {})
            doc["version"] = r.version
            doc["approved"] = r.approved
            doc["approved_by"] = r.approved_by
            doc["workspace_id"] = r.workspace_id
            return doc

    def list_oracles(
        self,
        workspace_id: str | None = None,
        *,
        workspace_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.session() as s:
            q = select(OracleRow)
            if workspace_id:
                q = q.where(OracleRow.workspace_id == workspace_id)
            if workspace_ids is not None:
                q = q.where(OracleRow.workspace_id.in_(list(workspace_ids)))
            rows = s.scalars(q.order_by(OracleRow.created_at.desc())).all()
            return [
                {
                    "oracle_id": r.oracle_id,
                    "version": r.version,
                    "assertion_id": r.assertion_id,
                    "approved": r.approved,
                    "approved_by": r.approved_by,
                    "expected_behavior": (r.doc or {}).get("expected_behavior", ""),
                    "workspace_id": r.workspace_id,
                    "created_at": r.created_at,
                }
                for r in rows
            ]


def _receipt_dict(r: PromotionReceiptRow) -> dict[str, Any]:
    return {
        "idempotency_key": r.idempotency_key,
        "kind": r.kind,
        "proposal_id": r.proposal_id,
        "testcase_id": r.testcase_id,
        "workspace_id": r.workspace_id,
        "base_version": r.base_version,
        "target_version": r.target_version,
        "result": dict(r.result or {}),
        "created_at": r.created_at,
    }


def _intent_dict(r: IntentRow) -> dict[str, Any]:
    out = dict(r.doc or {})
    out["status"] = r.status
    out["version"] = r.version
    out["workspace_id"] = r.workspace_id
    out["created_at"] = r.created_at
    out["updated_at"] = r.updated_at
    return out
