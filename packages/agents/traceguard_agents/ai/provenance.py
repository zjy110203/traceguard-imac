"""三态 provenance：任何 AI 产物都必须能回答"这是谁产生的"。

约束：
- 三态互斥，不可由调用方自由伪造（REAL 只能由真实适配器产生）；
- ``FAKE`` 产物永远不进入发布证据（过滤逻辑见 ``CallAudit.summary``）；
- ``RULE`` 表示确定性规则结果，**不是** AI 成功。
"""

from __future__ import annotations

from enum import Enum


class Provenance(str, Enum):
    RULE = "RULE_PROVIDER"
    FAKE = "FAKE_PROVIDER"
    REAL = "REAL_PROVIDER"

    @property
    def is_ai(self) -> bool:
        """只有 REAL 才算真实模型能力；FAKE 只算工程验证。"""
        return self is Provenance.REAL

    @property
    def release_eligible(self) -> bool:
        """发布证据只接受 REAL；RULE/FAKE 一律排除。"""
        return self is Provenance.REAL


_ALLOWED = {p.value for p in Provenance}
_ALIASES = {
    "rule": Provenance.RULE,
    "rule_provider": Provenance.RULE,
    "fake": Provenance.FAKE,
    "fake_provider": Provenance.FAKE,
    "real": Provenance.REAL,
    "real_provider": Provenance.REAL,
    "llm": Provenance.REAL,
    "deepseek": Provenance.REAL,
}


def normalize_provenance(value: object, *, default: Provenance = Provenance.RULE) -> Provenance:
    """把历史字符串（旧代码里的 rule/llm）收敛为三态枚举。未知值 → 默认值。"""
    if isinstance(value, Provenance):
        return value
    raw = str(value or "").strip()
    if not raw:
        return default
    if raw in _ALLOWED:
        return Provenance(raw)
    return _ALIASES.get(raw.lower(), default)
