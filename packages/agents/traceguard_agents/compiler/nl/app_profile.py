"""应用画像（WP2-T1）：编译器唯一可信的"页面 / 元素 / 测试数据"地图。

为什么需要它：自然语言需求无法凭空产生 locator。编译器只允许从画像里取定位器，
画像之外的元素一律报 ``MISSING_LOCATOR``（阻断），不允许模型猜 css/xpath。

画像版本不可变：任何字段变化都必须新增 ``version``，编译产物记录 ``profile_id@version``。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LocatorStrategy = Literal[
    "role", "accessible_name", "label", "placeholder", "test_id", "css", "xpath"
]

#: 定位器稳定性排序（与既有 Compiler 的 locator 优先级一致，仅用于打分展示）。
STABILITY_BY_STRATEGY: dict[str, float] = {
    "role": 0.90,
    "accessible_name": 0.88,
    "test_id": 0.85,
    "label": 0.72,
    "placeholder": 0.68,
    "css": 0.50,
    "xpath": 0.30,
}

#: 编译器允许从画像取用的定位器策略：css/xpath 允许存在（历史资产），
#: 但自然语言编译默认不允许**生成**它们（见 ``ALLOWED_GENERATED_STRATEGIES``）。
ALLOWED_GENERATED_STRATEGIES = frozenset(
    {"role", "accessible_name", "test_id", "label", "placeholder"}
)


class AppProfileError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RouteSpec(_Strict):
    path: str = Field(min_length=1, max_length=300)
    page_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    title: str = Field(default="", max_length=200)
    requires_auth: bool = False


class ElementSpec(_Strict):
    key: str = Field(min_length=1, max_length=80)
    page_id: str = Field(min_length=1, max_length=64)
    strategy: LocatorStrategy
    value: str = Field(min_length=1, max_length=300)
    semantic: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=200)

    @field_validator("value")
    @classmethod
    def _no_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("元素定位值不能为空")
        return v


class AuthSpec(_Strict):
    mode: Literal["form", "none", "token"] = "form"
    login_route: str = "/login"


class AppProfile(_Strict):
    profile_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$")
    version: str = Field(min_length=1, max_length=32)
    base_url: str = Field(default="", max_length=300)
    auth: AuthSpec = Field(default_factory=AuthSpec)
    routes: list[RouteSpec] = Field(min_length=1)
    elements: dict[str, ElementSpec] = Field(min_length=1)
    test_data: dict[str, Any] = Field(default_factory=dict)
    expectations: dict[str, str] = Field(default_factory=dict)
    business_api: dict[str, str] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=800)

    @model_validator(mode="after")
    def _check_consistency(self) -> AppProfile:
        page_ids = {r.page_id for r in self.routes}
        if len(page_ids) != len(self.routes):
            raise ValueError("routes 中 page_id 必须唯一")
        paths = [r.path for r in self.routes]
        if len(set(paths)) != len(paths):
            raise ValueError("routes 中 path 必须唯一")
        for key, el in self.elements.items():
            if key != el.key:
                raise ValueError(f"elements key '{key}' 与 ElementSpec.key '{el.key}' 不一致")
            if el.page_id not in page_ids:
                raise ValueError(f"元素 '{key}' 引用了不存在的 page_id '{el.page_id}'")
        return self

    # ------------------------------------------------------------------ helpers
    @property
    def ref(self) -> str:
        return f"{self.profile_id}@{self.version}"

    def page(self, page_id: str) -> RouteSpec | None:
        return next((r for r in self.routes if r.page_id == page_id), None)

    def elements_of(self, page_id: str) -> list[ElementSpec]:
        return [e for e in self.elements.values() if e.page_id == page_id]

    def element(self, page_id: str, key: str) -> ElementSpec | None:
        el = self.elements.get(key)
        if el is None or el.page_id != page_id:
            return None
        return el

    def expectation(self, name: str, default: str = "") -> str:
        return str(self.expectations.get(name) or default)

    def business_api_path(self, name: str) -> str:
        return str(self.business_api.get(name) or "")

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    def published_elements(self) -> dict[str, dict[str, Any]]:
        """给 Prompt 用的元素白名单（不含业务规则、不含 Ground Truth）。"""
        return {
            key: {
                "page_id": el.page_id,
                "strategy": el.strategy,
                "value": el.value,
                "semantic": el.semantic,
            }
            for key, el in sorted(self.elements.items())
        }


DEFAULT_PROFILE_PATH = "benchmark/datasets/app-profiles/teamflow-v1.json"


def repo_root() -> Path:
    # packages/agents/traceguard_agents/compiler/nl/app_profile.py → 仓库根
    return Path(__file__).resolve().parents[5]


def resolve_profile_path(path: str | None = None) -> Path:
    if path:
        p = Path(path)
        return p if p.is_absolute() else Path.cwd() / p
    env = os.environ.get("TG_APP_PROFILE_PATH", "").strip()
    if env:
        p = Path(env)
        return p if p.is_absolute() else Path.cwd() / p
    return repo_root() / DEFAULT_PROFILE_PATH


def load_profile(path: str | None = None) -> AppProfile:
    target = resolve_profile_path(path)
    if not target.exists():
        raise AppProfileError("PROFILE_NOT_FOUND", str(target))
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AppProfileError("PROFILE_INVALID_JSON", str(exc)) from exc
    try:
        return AppProfile.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - pydantic ValidationError 统一转领域错误
        raise AppProfileError("PROFILE_INVALID", str(exc)[:400]) from exc


@lru_cache(maxsize=4)
def default_profile() -> AppProfile:
    return load_profile()


def reset_profile_cache() -> None:
    default_profile.cache_clear()
