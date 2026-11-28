"""RUN-020 WP2：自然语言需求 → 可执行 TestCase 候选。

入口：
- ``NLCompiler.analyze(text)``：只解析需求与歧义，不产用例；
- ``NLCompiler.draft(text, ...)``：产候选（有阻断问题时不产候选）。
"""

from .ambiguity import BLOCKING_CODES, AmbiguityDetector, AmbiguityReport, CompileQuestion
from .app_profile import (
    AppProfile,
    AppProfileError,
    ElementSpec,
    RouteSpec,
    default_profile,
    load_profile,
    reset_profile_cache,
)
from .page_objects import PageObjectResolver, ResolutionError, ResolvedElement
from .pipeline import COMPILER_VERSION, MODES, CompileDraft, NLCompiler
from .requirements import RequirementGraph, RequirementItem, RequirementParser
from .step_generator import GenerationOutput, StepGenerator

__all__ = [
    "BLOCKING_CODES",
    "COMPILER_VERSION",
    "MODES",
    "AmbiguityDetector",
    "AmbiguityReport",
    "AppProfile",
    "AppProfileError",
    "CompileDraft",
    "CompileQuestion",
    "ElementSpec",
    "GenerationOutput",
    "NLCompiler",
    "PageObjectResolver",
    "RequirementGraph",
    "RequirementItem",
    "RequirementParser",
    "ResolutionError",
    "ResolvedElement",
    "RouteSpec",
    "StepGenerator",
    "default_profile",
    "load_profile",
    "reset_profile_cache",
]
