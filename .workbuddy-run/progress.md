# 进度（RUN-021，2026-12-02）

> RUN-019/RUN-020 进度保留于各自 FINAL-REPORT 与 git 历史。本文件只记本轮实际完成。

| 工作包 | 状态 | 证据 |
|---|---|---|
| WP0 基线审计 | PARTIAL | DESIGN §0；远程 fetch BLOCKED，本地审计完成 |
| WP1.1 Ruff format | PASS | 3 文件修复；348 files formatted |
| WP1.2 Playwright CI | BLOCKED | 无 Actions 权限 |
| WP1.3 SQLite 并发 | PASS | `test_migration_concurrency_run021.py` 6 项 + v8 既有 4 项 |
| WP1.4 全量测试 | PASS | 1309 passed / 39 skipped（451s） |
| WP2.1 质量定位 | PASS | 46 条逐样本 diff，两类根因 |
| WP2.2 Plan-then-Act | PASS | `plan_then_act` mode + schema + 11 项单测 |
| WP2.3 Benchmark 对照 | PASS | `run021-compiler-plan-vs-real` 真 Provider 三臂 |
| WP2.4 +8 场景 E2E | NOT_RUN | 本轮时间限制 |
| WP2.5 安全边界 | PASS | schema/needs_context/DRAFT 边界测试 |
| WP3 Diagnosis | PARTIAL | 沿用 RUN-020 真实双根因 E2E |
| WP4 自动回滚 | PASS | `auto_rollback()` + 5 项专项 |
| WP5 Benchmark 升级 | PARTIAL | plan 臂 + 对照；前端视图未做 |
| WP6 前端 UI/axe | NOT_RUN | 本轮未扩展 |
| WP7.1 Reliability | BLOCKED | 外部权限 |
| WP7.2 安全 | PASS（本轮范围） | 主体校验 + 全量回归 |
| WP7.3 真实 LLM CI | BLOCKED | 缺 Secret |
| WP7.4 发布准入 | NO-GO | FINAL §8 |

净新增测试文件：3；净新增代码：Compiler plan mode、Repair auto_rollback、Benchmark plan arm。
全量从 RUN-020 的 1303 passed 增至 1309 passed（39 PG skip 不变）。

---

> 以下为历史台账（保留，不删除）。

# 进度（RUN-019，2026-11-27）

> RUN-018 台账保留于 `docs/RUN-018-FINAL-REPORT.md` 与 git 历史。

| 工作包 | 状态 | 证据 |
|---|---|---|
| WP0 差距分析 | DONE | `docs/RUN-019-GAP-ANALYSIS.md` |
| WP1 资产管理 | VERIFIED | `docs/RUN-019-WP1-ASSET-MANAGEMENT.md` + wp1-loop-{sqlite,pg16}.json |
| WP2 诊断升级 | VERIFIED | `docs/RUN-019-WP2-DIAGNOSIS.md` + `docs/assets/run019/wp2/`（manifest SHA-256 冻结） |
| WP3 前端完整性 | VERIFIED | `docs/assets/run019/wp3/`（a11y-summary 77/77、ui-asset-loop 8/8） |
| WP4 闭环回归 | VERIFIED | `docs/RUN-019-WP4-BUSINESS-LOOP.md` + `docs/assets/run019/wp4/` |
| WP5 质量门禁 | DONE | 全量 1131 passed；PG 专项 32；soak 62min 33/33（`docs/assets/run019/wp5/soak/soak-62min.json`） |
| WP6 文档 | DONE | README/FEATURE-STATUS/台账更新 |

## RUN-019-R2（2026-11-27）

| 工作包 | 状态 | 证据 |
|---|---|---|
| R2-1 UI E2E / StepEditor | VERIFIED | `docs/assets/run019-r2/local/ui/run017-ui-core.json`（41 PASS / 0 FAIL） |
| R2-2 compile_source 来源可信 | VERIFIED | `tests/integration/test_testcase_source_provenance_run019_r2.py`（8/8） |
| R2-3 前端权限门禁 | VERIFIED | `docs/assets/run019-r2/local/rbac/rbac-roles.json`（24/24） |
| R2-4 Workspace 范围 / 版本完整性 | VERIFIED | `test_testcase_version_integrity_run019_r2.py`（5/5） |
| R2-5 CI 门禁 | 见 blockers（PR Gate #113 / Nightly #66） | `docs/RUN-019-FINAL-REPORT.md` |
| R2-6 文档与台账 | DONE（随 CI 结论回填） | 本文件 + `.workbuddy-run/` |

## RUN-020-PREPARATION（2026-11-27）

| 工作包 | 状态 | 证据 |
|---|---|---|
| 第一阶段 最终交付审计 | DONE | `docs/RUN-020-PREPARATION-AUDIT.md`（8 项审计 + 8 项修复/提示） |
| 文档一致性回填 | DONE | README / FEATURE-STATUS / RUN-019-FINAL-REPORT / R2-GAP-CLOSURE → `#115/#68 @ 564b21c` |
| R2-B1 Reliability Gate | **NOT_RUN（外部阻塞）** | `docs/RUN-020-RELEASE-ADMISSION.md` §1（步骤 + 9 条硬条件） |
| R2-B2 真实 LLM | **本地 PASSED / CI BLOCKED** | `docs/assets/run020-prep/llm/llm-smoke-20261127.json`（11/11） |
| R2-B3 PR 材料 | DONE（未创建 PR） | `docs/RUN-020-PR-DESCRIPTION.md` |
| 第三阶段 RUN-020 设计 | DONE | `docs/RUN-020-DESIGN.md`（WP1~WP5） |
| RUN-020 工作包 | DONE | `docs/RUN-020-WORKPACKAGES.md`（30 任务卡 + 验收命令） |
