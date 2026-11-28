"""Repair 安全规则（纯函数，可被状态机与持久化服务共用）。

规则来源：阶段10 设计（不得削弱正式断言、不得修改 Oracle、Diff 白名单）。
抽成纯函数是为了让"内存服务"与"持久化服务"共用同一套判定，避免规则漂移。
"""

from __future__ import annotations

import re
from typing import Any

from traceguard_contracts.models import TestCaseVersion

# 允许修改的字段白名单（非业务语义）
ALLOWED_DIFF_FIELDS = {
    "steps[].target",
    "steps[].value",
    "run_config.wait_timeout",
    "test_data_refs",
    "steps[].action_config",
}

FORBIDDEN_DIFF_KEYWORDS = {
    "assertion",
    "oracle",
    "expected_behavior",
    "required",
    "product_code",
    "business",
}


def assertion_preserved(base: TestCaseVersion, candidate: TestCaseVersion) -> bool:
    """必需 Assertion 不得删除，也不得改变 kind / required / expected（严格度不可降）。"""
    base_req = [a for a in base.assertions if a.required]
    cand_req = [a for a in candidate.assertions if a.required]
    if len(cand_req) < len(base_req):
        return False
    base_map = {a.assertion_id: a for a in base_req}
    for a in cand_req:
        b = base_map.get(a.assertion_id)
        if not b:
            continue  # 新增必需断言允许（更严格）
        if a.kind != b.kind or not a.required:
            return False
        if a.expected != b.expected:
            return False
    return True


def oracle_integrity_ok(base: TestCaseVersion, candidate: TestCaseVersion) -> bool:
    """Oracle 引用不得变更（断言 → Oracle 的绑定关系保持）。"""
    base_oracles = {a.assertion_id: a.oracle_id for a in base.assertions}
    cand_oracles = {a.assertion_id: a.oracle_id for a in candidate.assertions}
    return base_oracles == cand_oracles


def diff_allowed(diff: list[dict[str, Any]]) -> bool:
    """Diff 只允许非业务语义字段；禁止触及 assertion / oracle / business。

    RUN-020 修复：真实变更路径是带下标的（``steps[3].target``），而白名单是模板
    （``steps[].target``）。旧实现用 ``startswith(a.replace("[]",""))`` 永远匹配不上
    下标路径，导致"合法的定位器修复"被误判为 `FORBIDDEN_CHANGE_PATH`。
    这里把下标归一化为 ``[]`` 再比对，模板语义不变、实际路径可用。
    """
    for d in diff:
        path = str(d.get("path", ""))
        low = path.lower()
        if any(k in low for k in FORBIDDEN_DIFF_KEYWORDS):
            return False
        normalized = re.sub(r"steps\[\d+\]", "steps[]", path)
        allowed = False
        for template in ALLOWED_DIFF_FIELDS:
            if (
                normalized == template
                or normalized.startswith(template + ".")
                or normalized.startswith(template + "[")
            ):
                allowed = True
                break
        if not allowed:
            return False
    return True
