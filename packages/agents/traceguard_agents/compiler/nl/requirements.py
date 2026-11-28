"""需求解析（WP2-T2）：自然语言 → 结构化需求图（实体 / 动作 / 期望 / 未知槽位）。

规则优先，LLM 不参与业务事实抽取：
- 每个条目都带 ``source_span``，可回溯到原文；
- 未知槽位必须显式列出（缺预期、缺测试数据、实体不支持）；
- 不产生"未标注来源"的实体或断言。

``confidence`` 三档：
- ``confirmed``：原文直接陈述（关键词命中且有明确主语/宾语）；
- ``inferred``：由应用画像与常识补全（例如登录需要用户名密码）；
- ``uncertain``：原文未说清，必须交由歧义检测决定是否阻断。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

CONFIDENCE_LEVELS = ("confirmed", "inferred", "uncertain")

#: 场景规则（有序：先匹配到的优先，避免"登录失败"被当成"登录"）。
SCENARIO_RULES: list[tuple[str, tuple[str, ...]]] = [
    (
        "authorization",
        (
            "未登录",
            "未授权",
            "无权限",
            "越权",
            "不能访问",
            "不允许访问",
            "拒绝访问",
            "unauthorized",
        ),
    ),
    (
        "login_failure",
        (
            "错误密码",
            "密码错误",
            "错误的密码",
            "登录失败",
            "登录不成功",
            "登录被拒",
            "wrong password",
        ),
    ),
    (
        "login_success",
        ("登录成功", "成功登录", "可以登录", "能登录", "正常登录", "login successfully"),
    ),
    ("form_validation", ("必填", "校验", "格式错误", "不能为空", "validation")),
    ("create", ("创建", "新建", "新增", "添加", "提交表单", "create project")),
    ("search", ("搜索", "查询", "检索", "筛选", "search")),
    ("list_detail", ("列表", "详情", "查看", "list", "detail")),
]

#: 页面关键词 → (page_id, 语义名)。page_id 为 None 表示画像中不存在（需阻断）。
PAGE_KEYWORDS: list[tuple[tuple[str, ...], str | None, str]] = [
    (("新建项目", "创建项目页", "新建项目页"), "project_new", "新建项目页"),
    (("项目详情", "详情页", "项目详情页"), "project_detail", "项目详情页"),
    (("登录页", "登录页面", "登录"), "login", "登录页"),
    (("项目列表", "项目列表页", "项目页"), "projects", "项目列表页"),
    (("管理页面", "管理页", "后台", "admin"), None, "管理页面"),
    (("订单", "order"), None, "订单"),
    (("搜索页", "搜索结果", "搜索"), None, "搜索页"),
]

#: 业务对象（用于歧义与冲突判断）。
OBJECT_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("项目", "project"), "项目"),
    (("订单", "order"), "订单"),
    (("管理页面", "后台", "admin"), "管理页面"),
]

ACTION_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("输入", "填写", "填入", "录入", "fill"), "fill"),
    (("点击", "按下", "单击", "click"), "click"),
    (("打开", "访问", "进入", "navigate", "跳转"), "navigate"),
    (("提交", "保存", "submit"), "submit"),
    (("断言", "验证", "确认", "assert"), "assert"),
]

EXPECTATION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"(?:显示|出现|弹出|提示)([^。；;，,\n]{0,30}?)(?:提示|信息|文案|消息)"),
        "ui_text",
    ),
    (re.compile(r"(?:应该|应当|必须|需要|要)([^。；;，,\n]{0,40})"), "should"),
    (re.compile(r"(成功|失败|错误|匹配|一致|不一致|生效)"), "state"),
    (re.compile(r"(必填|不能为空|必填项|格式错误)"), "validation"),
    (re.compile(r"(?:不能|不可|不允许|禁止)([^。；;，,\n]{0,40})"), "forbidden"),
]

#: 判定"负面用例"的关键词（期望失败/拒绝）。
NEGATIVE_KEYWORDS = ("错误", "失败", "不能", "不可", "不允许", "拒绝", "越权", "无权限")

#: 明确陈述"成功"的关键词。
SUCCESS_KEYWORDS = ("成功", "可以", "能", "正常")


class RequirementParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RequirementItem:
    kind: str
    text: str
    start: int
    end: int
    confidence: str
    basis: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "span": [self.start, self.end],
            "confidence": self.confidence,
            "basis": self.basis,
        }


@dataclass
class RequirementGraph:
    raw_text: str
    scenario: str
    page_id: str | None
    page_label: str
    object_name: str
    negative: bool
    expects_success: bool
    items: list[RequirementItem] = field(default_factory=list)
    unknowns: list[RequirementItem] = field(default_factory=list)

    # ------------------------------------------------------------------ views
    def of_kind(self, kind: str) -> list[RequirementItem]:
        return [i for i in self.items if i.kind == kind]

    @property
    def actions(self) -> list[RequirementItem]:
        return self.of_kind("action")

    @property
    def expectations(self) -> list[RequirementItem]:
        return self.of_kind("expectation")

    @property
    def entities(self) -> list[RequirementItem]:
        return self.of_kind("entity")

    @property
    def action_kinds(self) -> list[str]:
        return sorted({i.text for i in self.actions})

    @property
    def unknown_codes(self) -> list[str]:
        return [i.basis.split(":", 1)[-1] for i in self.unknowns]

    def has_unknown(self, code: str) -> bool:
        return any(code in i.basis for i in self.unknowns)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "scenario": self.scenario,
            "page_id": self.page_id,
            "page_label": self.page_label,
            "object_name": self.object_name,
            "negative": self.negative,
            "expects_success": self.expects_success,
            "items": [i.to_dict() for i in self.items],
            "unknowns": [i.to_dict() for i in self.unknowns],
            "action_kinds": self.action_kinds,
        }


def _find_all(text: str, keywords: tuple[str, ...]) -> list[tuple[int, int, str]]:
    hits: list[tuple[int, int, str]] = []
    lowered = text.lower()
    for kw in keywords:
        target = kw.lower()
        start = 0
        while True:
            idx = lowered.find(target, start)
            if idx < 0:
                break
            hits.append((idx, idx + len(kw), kw))
            start = idx + max(1, len(kw))
    return sorted(hits, key=lambda h: (h[0], h[1]))


def _detect_scenario(text: str) -> tuple[str, str]:
    lowered = text.lower()
    for scenario, keywords in SCENARIO_RULES:
        for kw in keywords:
            if kw.lower() in lowered:
                return scenario, kw
    return "generic", ""


def _resolve_page(text: str) -> tuple[str | None, str, str]:
    """返回 (page_id, page_label, matched_keyword)；多个命中取"最长关键词"以避免歧义。"""
    best: tuple[int, str | None, str, str] | None = None
    for keywords, page_id, label in PAGE_KEYWORDS:
        for _idx, _end, kw in _find_all(text, keywords):
            score = len(kw)
            if best is None or score > best[0]:
                best = (score, page_id, label, kw)
    if best is None:
        return None, "", ""
    return best[1], best[2], best[3]


def _resolve_object(text: str) -> str:
    for keywords, name in OBJECT_KEYWORDS:
        if any(kw in text for kw in keywords):
            return name
    return "页面"


class RequirementParser:
    """规则解析器：确定、可复现、每个结论都有 span 依据。"""

    def parse(self, text: str) -> RequirementGraph:
        raw = str(text or "")
        normalized = raw.strip()
        if not normalized:
            raise RequirementParseError("EMPTY_REQUIREMENT", "需求文本为空")
        if len(normalized) > 2000:
            raise RequirementParseError("REQUIREMENT_TOO_LONG", "需求超过 2000 字符，请拆分")

        scenario, scenario_kw = _detect_scenario(normalized)
        page_id, page_label, page_kw = _resolve_page(normalized)
        object_name = _resolve_object(normalized)
        lowered = normalized.lower()
        negative = any(kw in normalized for kw in NEGATIVE_KEYWORDS)
        expects_success = (not negative) and any(kw in normalized for kw in SUCCESS_KEYWORDS)

        items: list[RequirementItem] = []
        unknowns: list[RequirementItem] = []

        # ---- 实体
        if page_kw:
            idx = lowered.find(page_kw.lower())
            items.append(
                RequirementItem(
                    kind="entity",
                    text=page_label,
                    start=idx,
                    end=idx + len(page_kw),
                    confidence="confirmed" if page_id else "uncertain",
                    basis=f"page_keyword:{page_kw}",
                )
            )
        if object_name != "页面":
            idx = lowered.find(object_name.lower())
            items.append(
                RequirementItem(
                    kind="entity",
                    text=object_name,
                    start=max(0, idx),
                    end=max(0, idx) + len(object_name),
                    confidence="confirmed",
                    basis=f"object_keyword:{object_name}",
                )
            )

        # ---- 动作
        seen_actions: set[str] = set()
        for keywords, action in ACTION_KEYWORDS:
            for start, end, kw in _find_all(normalized, keywords):
                if action in seen_actions:
                    continue
                seen_actions.add(action)
                items.append(
                    RequirementItem(
                        kind="action",
                        text=action,
                        start=start,
                        end=end,
                        confidence="confirmed",
                        basis=f"action_keyword:{kw}",
                    )
                )
        if not seen_actions and scenario in {"login_success", "login_failure"}:
            items.append(
                RequirementItem(
                    kind="action",
                    text="submit",
                    start=0,
                    end=min(len(normalized), 20),
                    confidence="inferred",
                    basis="scenario_default:login_submit",
                )
            )

        # ---- 期望
        expectation_hits: list[RequirementItem] = []
        for pattern, kind in EXPECTATION_PATTERNS:
            for m in pattern.finditer(normalized):
                expectation_hits.append(
                    RequirementItem(
                        kind="expectation",
                        text=m.group(0).strip()[:80],
                        start=m.start(),
                        end=m.end(),
                        confidence="confirmed" if m.group(0).strip() else "uncertain",
                        basis=f"expectation_pattern:{kind}",
                    )
                )
        # 去重（同一 span 只留第一条）
        dedup: dict[tuple[int, int], RequirementItem] = {}
        for item in expectation_hits:
            dedup.setdefault((item.start, item.end), item)
        items.extend(dedup.values())

        # ---- 前置条件（登录类隐含"已打开登录页"）
        if scenario in {"login_success", "login_failure"}:
            items.append(
                RequirementItem(
                    kind="precondition",
                    text="已打开登录页",
                    start=0,
                    end=0,
                    confidence="inferred",
                    basis="scenario_default:login_page_open",
                )
            )

        # ---- 未知槽位
        if not dedup:
            if expects_success:
                # "用户可以的做 X" 已蕴含正向结果：记为**推断**而不是判为缺失，
                # 但仍标注 confidence=inferred，供人工确认具体断言强度。
                items.append(
                    RequirementItem(
                        kind="expectation",
                        text="操作成功（由肯定语气推断）",
                        start=0,
                        end=min(len(normalized), 40),
                        confidence="inferred",
                        basis="inferred:success_keyword",
                    )
                )
            else:
                unknowns.append(
                    RequirementItem(
                        kind="unknown",
                        text="缺少可观察的预期结果",
                        start=0,
                        end=len(normalized),
                        confidence="uncertain",
                        basis="unknown:MISSING_EXPECTED_RESULT",
                    )
                )
        if scenario in {"login_success", "login_failure"} and not any(
            i.kind == "entity" and i.text == "登录页" for i in items
        ):
            unknowns.append(
                RequirementItem(
                    kind="unknown",
                    text="未指明登录页面，按应用画像默认 /login",
                    start=0,
                    end=0,
                    confidence="inferred",
                    basis="unknown:ASSUMED_LOGIN_PAGE",
                )
            )
        if page_id is None and page_kw:
            unknowns.append(
                RequirementItem(
                    kind="unknown",
                    text=f"应用画像中不存在页面：{page_label}",
                    start=lowered.find(page_kw.lower()),
                    end=lowered.find(page_kw.lower()) + len(page_kw),
                    confidence="uncertain",
                    basis="unknown:UNSUPPORTED_PAGE",
                )
            )
        if scenario == "search" and page_id is None:
            unknowns.append(
                RequirementItem(
                    kind="unknown",
                    text="应用画像中不存在搜索页面/元素",
                    start=0,
                    end=len(normalized),
                    confidence="uncertain",
                    basis="unknown:UNSUPPORTED_SCENARIO",
                )
            )
        if scenario == "create" and page_id is None:
            # 创建类需求可回落到"新建项目"页，但必须标记为推断
            unknowns.append(
                RequirementItem(
                    kind="unknown",
                    text="未指明创建入口，按应用画像推断为新建项目页",
                    start=0,
                    end=len(normalized),
                    confidence="inferred",
                    basis="unknown:ASSUMED_CREATE_PAGE",
                )
            )

        return RequirementGraph(
            raw_text=normalized,
            scenario=scenario,
            page_id=page_id,
            page_label=page_label or ("登录页" if scenario.startswith("login") else ""),
            object_name=object_name,
            negative=negative,
            expects_success=expects_success,
            items=items,
            unknowns=unknowns,
        )
