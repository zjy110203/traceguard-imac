"""RUN-020 WP1-T3：重试策略（分类 / Retry-After / 全抖动 / 上限）。"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest
from traceguard_agents.ai.retry import RetryPolicy, classify_error, parse_retry_after
from traceguard_agents.gateway.llm_gateway import LLMError


def _policy(**kw: object) -> RetryPolicy:
    return RetryPolicy(rng=random.Random(7), **kw)


def test_classify_reads_kind_attribute_and_dict() -> None:
    assert classify_error(LLMError("rate_limit", "x")) == "rate_limit"
    assert classify_error({"kind": "server"}) == "server"
    assert classify_error(RuntimeError("boom")) == "unknown"


def test_rejected_is_never_retried() -> None:
    decision = _policy().decide("rejected", attempt=1)
    assert decision.retry is False
    assert decision.reason.startswith("terminal")


def test_budget_exhausted_is_terminal() -> None:
    assert _policy().decide("budget_exhausted", attempt=1).retry is False


def test_timeout_retries_at_most_once() -> None:
    policy = _policy(timeout_retries=1)
    assert policy.decide("timeout", attempt=1).retry is True
    assert policy.decide("timeout", attempt=2).retry is False


def test_server_retry_is_bounded() -> None:
    policy = _policy(max_attempts=3)
    assert policy.decide("server", attempt=1).retry is True
    assert policy.decide("server", attempt=2).retry is True
    assert policy.decide("server", attempt=3).retry is False


def test_backoff_is_full_jitter_within_cap() -> None:
    """全抖动：延迟在 [0, min(cap, base*2^(n-1))] 内，且上界随尝试次数放大。"""
    policy = _policy(max_attempts=5, base_delay_s=0.5, cap_delay_s=8.0)
    ceilings = [min(8.0, 0.5 * 2 ** (i - 1)) for i in range(1, 5)]
    for attempt, ceiling in zip(range(1, 5), ceilings, strict=True):
        decision = policy.decide("network", attempt=attempt)
        assert decision.retry is True
        assert 0.0 <= decision.delay_s <= ceiling
    assert ceilings == sorted(ceilings)


@pytest.mark.parametrize("raw", ["3", "0", "120.5"])
def test_retry_after_seconds(raw: str) -> None:
    parsed = parse_retry_after(raw)
    assert parsed is not None
    assert parsed >= 0


def test_retry_after_http_date() -> None:
    now = datetime(2026, 11, 28, 0, 0, 0, tzinfo=UTC)
    target = (now + timedelta(seconds=5)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    parsed = parse_retry_after(target, now=now)
    assert parsed is not None
    assert 4.0 <= parsed <= 6.0


def test_retry_after_invalid_is_ignored() -> None:
    assert parse_retry_after("not-a-date") is None
    assert parse_retry_after("-5") is None
    assert parse_retry_after(None) is None


def test_retry_after_takes_priority_over_jitter() -> None:
    decision = _policy().decide("rate_limit", attempt=1, retry_after="2")
    assert decision.retry is True
    assert decision.delay_s == 2.0
    assert decision.reason.startswith("retry_after")


def test_retry_after_capped() -> None:
    decision = _policy(cap_delay_s=8.0).decide("rate_limit", attempt=1, retry_after="999")
    assert decision.delay_s == 8.0


def test_unknown_kind_does_not_retry() -> None:
    assert _policy().decide("something_weird", attempt=1).retry is False
