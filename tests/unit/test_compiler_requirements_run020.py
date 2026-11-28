"""RUN-020 WP2-T2：需求解析（场景/实体/动作/期望/未知槽位 + source_span）。"""

from __future__ import annotations

import pytest
from traceguard_agents.compiler.nl.requirements import (
    RequirementParseError,
    RequirementParser,
)


@pytest.fixture()
def parser() -> RequirementParser:
    return RequirementParser()


@pytest.mark.parametrize(
    ("text", "scenario"),
    [
        ("用户登录成功。", "login_success"),
        ("错误密码时显示错误提示。", "login_failure"),
        ("用户可以创建订单。", "create"),
        ("未登录用户不能访问管理页面。", "authorization"),
        ("搜索结果应该与关键词匹配。", "search"),
        ("项目列表显示所有项目", "list_detail"),
        ("项目名称必填", "form_validation"),
        ("做一个测试", "generic"),
    ],
)
def test_scenario_detection(parser: RequirementParser, text: str, scenario: str) -> None:
    assert parser.parse(text).scenario == scenario


def test_login_success_extracts_page_and_expectation(parser: RequirementParser) -> None:
    graph = parser.parse("用户登录成功。")
    assert graph.page_id == "login"
    assert graph.object_name == "页面"
    assert graph.expects_success is True
    assert graph.negative is False
    assert graph.expectations, "必须有可回溯的预期条目"
    span = graph.expectations[0]
    assert 0 <= span.start < span.end <= len(graph.raw_text)


def test_login_failure_marks_negative(parser: RequirementParser) -> None:
    graph = parser.parse("错误密码时显示错误提示。")
    assert graph.negative is True
    assert graph.scenario == "login_failure"


def test_create_maps_to_object_and_unknown_page(parser: RequirementParser) -> None:
    graph = parser.parse("用户可以创建订单。")
    assert graph.object_name == "订单"
    assert graph.has_unknown("ASSUMED_CREATE_PAGE")


def test_authorization_has_no_supported_page(parser: RequirementParser) -> None:
    graph = parser.parse("未登录用户不能访问管理页面。")
    assert graph.page_id is None
    assert graph.has_unknown("UNSUPPORTED_PAGE")


def test_search_is_unsupported_by_profile(parser: RequirementParser) -> None:
    graph = parser.parse("搜索结果应该与关键词匹配。")
    assert graph.has_unknown("UNSUPPORTED_SCENARIO")


def test_missing_expectation_becomes_unknown(parser: RequirementParser) -> None:
    graph = parser.parse("打开项目列表")
    assert graph.has_unknown("MISSING_EXPECTED_RESULT")


def test_every_item_has_traceable_span(parser: RequirementParser) -> None:
    graph = parser.parse("输入用户名和密码，点击登录按钮，登录成功后显示提示。")
    for item in graph.items:
        assert item.basis, "每个条目必须有来源依据"
        assert item.confidence in {"confirmed", "inferred", "uncertain"}
        assert item.start <= item.end
        assert item.end <= len(graph.raw_text)


def test_empty_requirement_rejected(parser: RequirementParser) -> None:
    with pytest.raises(RequirementParseError) as exc:
        parser.parse("   ")
    assert exc.value.code == "EMPTY_REQUIREMENT"


def test_too_long_requirement_rejected(parser: RequirementParser) -> None:
    with pytest.raises(RequirementParseError) as exc:
        parser.parse("登录" * 1200)
    assert exc.value.code == "REQUIREMENT_TOO_LONG"
