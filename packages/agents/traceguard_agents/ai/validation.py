"""结构化输出校验（WP1-T4）：错误显式、不静默接受、不回传 Ground Truth。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError

from .provenance import Provenance


class StructuredOutputError(Exception):
    """模型输出结构非法。``detail`` 只含字段路径与错误类型，不含模型原文。"""

    kind = "invalid_structured_output"

    def __init__(self, schema_id: str, detail: str, errors: list[dict[str, Any]] | None = None):
        super().__init__(f"{schema_id}: {detail}")
        self.schema_id = schema_id
        self.detail = detail
        self.errors = errors or []

    def summary(self, *, limit: int = 5) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "detail": self.detail[:300],
            "errors": [
                {"path": e.get("loc"), "type": e.get("type"), "msg": str(e.get("msg"))[:160]}
                for e in self.errors[:limit]
            ],
        }


def _redact_error(error: dict[str, Any]) -> dict[str, Any]:
    """只保留字段路径与错误类型：模型的输入值可能是页面内容，不能进日志。"""
    loc = error.get("loc") or ()
    return {
        "loc": ".".join(str(p) for p in loc),
        "type": str(error.get("type") or ""),
        "msg": str(error.get("msg") or "")[:160],
    }


def validate_payload(
    schema: type[BaseModel],
    payload: Any,
    *,
    schema_id: str = "",
    provenance: Provenance = Provenance.REAL,
) -> BaseModel:
    """严格校验；失败抛 ``StructuredOutputError``。

    ``provenance`` 仅用于错误信息（FAKE 数据非法同样是缺陷，不放宽）。
    """
    if not isinstance(payload, dict):
        raise StructuredOutputError(
            schema_id or schema.__name__,
            f"顶层必须是对象，实际是 {type(payload).__name__}（provenance={provenance.value}）",
        )
    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        errors = [_redact_error(e) for e in exc.errors()]
        first = errors[0] if errors else {"loc": "", "type": "", "msg": "unknown"}
        raise StructuredOutputError(
            schema_id or schema.__name__,
            f"{first['loc'] or '<root>'}: {first['type']}",
            errors,
        ) from exc
