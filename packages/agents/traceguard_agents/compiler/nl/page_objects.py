"""页面对象解析（WP2-T3）：动作 → 画像中的页面与元素。

硬约束：
- 只从 ``AppProfile`` 取定位器；0 条"自动生成 css/xpath"的兜底路径；
- 未命中 → ``MISSING_LOCATOR``；多义 → ``AMBIGUOUS_ELEMENT``（两者都会进入歧义检测）；
- ``stability_score`` 由策略决定并原样带入候选，不得事后抬高。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from traceguard_contracts.models import LocatorSpec

from .app_profile import (
    ALLOWED_GENERATED_STRATEGIES,
    STABILITY_BY_STRATEGY,
    AppProfile,
    ElementSpec,
    RouteSpec,
)


class ResolutionError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        candidates: list[str] | None = None,
        page_id: str = "",
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.candidates = candidates or []
        self.page_id = page_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "candidates": list(self.candidates),
            "page_id": self.page_id,
        }


@dataclass(frozen=True)
class ResolvedElement:
    page_id: str
    key: str
    semantic: str
    locator: LocatorSpec

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_id": self.page_id,
            "key": self.key,
            "semantic": self.semantic,
            "locator": self.locator.model_dump(mode="json"),
        }


class PageObjectResolver:
    def __init__(self, profile: AppProfile) -> None:
        self.profile = profile

    # -------------------------------------------------------------------- page
    def page(self, page_id: str) -> RouteSpec:
        route = self.profile.page(page_id)
        if route is None:
            raise ResolutionError("PAGE_NOT_FOUND", f"画像中不存在页面 {page_id}", page_id=page_id)
        return route

    def route_path(self, page_id: str) -> str:
        return self.page(page_id).path

    def requires_auth(self, page_id: str) -> bool:
        return self.page(page_id).requires_auth

    # ----------------------------------------------------------------- element
    def element(self, page_id: str, key: str) -> ElementSpec:
        el = self.profile.element(page_id, key)
        if el is None:
            raise ResolutionError(
                "MISSING_LOCATOR",
                f"页面 {page_id} 缺少元素 {key}（画像未登记，禁止猜测定位器）",
                page_id=page_id,
            )
        return el

    def find_elements(self, page_id: str, query: str) -> list[ElementSpec]:
        q = str(query or "").strip().lower()
        if not q:
            return []
        scored: list[tuple[int, ElementSpec]] = []
        for el in self.profile.elements_of(page_id):
            key = el.key.lower()
            semantic = el.semantic.lower()
            desc = el.description.lower()
            score = 0
            if semantic == q or key == q:
                score = 100
            elif q in semantic:
                score = 80
            elif key.endswith("." + q) or key.split(".")[-1] == q:
                score = 70
            elif q in desc:
                score = 50
            if score:
                scored.append((score, el))
        scored.sort(key=lambda item: (-item[0], item[1].key))
        return [el for _score, el in scored]

    def resolve(self, page_id: str, query: str) -> ResolvedElement:
        matches = self.find_elements(page_id, query)
        if not matches:
            raise ResolutionError(
                "MISSING_LOCATOR",
                f"页面 {page_id} 中找不到与 '{query}' 匹配的元素",
                page_id=page_id,
            )
        top_score = self._score(page_id, query, matches[0])
        best = [el for el in matches if self._score(page_id, query, el) == top_score]
        if len(best) > 1:
            raise ResolutionError(
                "AMBIGUOUS_ELEMENT",
                f"'{query}' 在页面 {page_id} 命中多个同优先级元素",
                candidates=[el.key for el in best],
                page_id=page_id,
            )
        return ResolvedElement(
            page_id=page_id,
            key=best[0].key,
            semantic=best[0].semantic,
            locator=self.locator(best[0]),
        )

    def _score(self, page_id: str, query: str, el: ElementSpec) -> int:  # noqa: ARG002
        q = query.strip().lower()
        if el.semantic.lower() == q or el.key.lower() == q:
            return 100
        if q in el.semantic.lower():
            return 80
        if el.key.lower().split(".")[-1] == q:
            return 70
        return 50

    # ----------------------------------------------------------------- locator
    def locator(self, el: ElementSpec) -> LocatorSpec:
        if el.strategy not in ALLOWED_GENERATED_STRATEGIES:
            raise ResolutionError(
                "UNSUPPORTED_LOCATOR_STRATEGY",
                f"元素 {el.key} 使用 {el.strategy}：自然语言编译不允许生成此类定位器",
                page_id=el.page_id,
            )
        return LocatorSpec(
            strategy=el.strategy,
            value=el.value,
            source="compiler",
            stability_score=STABILITY_BY_STRATEGY.get(el.strategy, 0.5),
        )

    # ------------------------------------------------------------------ verify
    def verify_locator(self, locator: dict[str, Any] | LocatorSpec) -> bool:
        """LLM 建议的定位器是否在画像白名单内（防止凭空造 css/xpath）。"""
        if isinstance(locator, LocatorSpec):
            strategy, value = locator.strategy, locator.value
        else:
            strategy = str((locator or {}).get("strategy") or "")
            value = str((locator or {}).get("value") or "")
        if strategy not in ALLOWED_GENERATED_STRATEGIES or not value:
            return False
        return any(
            el.strategy == strategy and el.value == value for el in self.profile.elements.values()
        )
