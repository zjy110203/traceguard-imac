# RUN-021 FINAL REPORT：智能能力效果提升与生产准入收口

> 分支：`workbuddy/run021-intelligence-quality`；基线 HEAD：`156e72e`（RUN-020 FINAL，工作区干净）。
> 状态口径：PASS / PARTIAL / BLOCKED / NOT_RUN 严格区分；只写实际执行过的结果。

## 1. 本轮总体完成情况

**RUN-021 状态：PARTIAL**

在可用时间内完成了 WP0 基线审计、WP1 的 Ruff format 与 SQLite 并发迁移修复、
WP2 的 Plan-then-Act 生成策略升级与真实 Benchmark 对照、WP4 的 Repair 自动回滚闭环，
并完成 WP5 的基准臂升级与 WP7 的本轮安全边界验证。
受外部权限（GitHub 凭据 / Actions 写权限 / 仓库 Secret）限制的项目如实标记 BLOCKED，
未新增的 UI/a11y 验收与真实业务场景 E2E 标记 NOT_RUN。
**不把 PARTIAL 写成 COMPLETE，不把本地结果冒充 CI 结果。**

## 2. 代码交付

| 项 | 值 |
|---|---|
| 分支 | `workbuddy/run021-intelligence-quality` |
| 基线 HEAD | `156e72e8e12ffbe7df3a09d4b4fec200e235ced2` |
| 提交 | 见本文件末尾"提交历史"（按工作包边界） |
| main | 未合并、未改写、未强推 |
| PR | 未创建（无 gh CLI / 凭据） |
| 远程 | `git fetch` 因凭据缺失失败 → 未刷新远程状态（ACCESS/INFRA_BLOCKER） |

核心文件变化：

| 文件 | 变化 |
|---|---|
| `packages/persistence/traceguard_persistence/db.py` | `_apply_migrations()` 移入 `create_schema()` 重试循环（SQLite 并发锁修复） |
| `packages/agents/traceguard_agents/ai/schemas.py` | 新增 `CompilePlan` 严格 Schema（语义标签白名单，拒绝 locator/URL/expected） |
| `packages/agents/traceguard_agents/compiler/nl/pipeline.py` | 新增 `plan_then_act` 模式与 `_plan_generation()` |
| `apps/api/traceguard_api/services/repair_service.py` | 新增 `auto_rollback()` / `_settle_auto_rolled_back()` / `_verify_rollback_restored()` / `_mark_manual_rollback()` |
| `benchmark/traceguard_benchmark/unified.py` | 新增 `plan` 臂与 compiler mode 映射 |
| `scripts/run020_benchmark.py` | `plan` 臂复用真实 Provider |
| `benchmark/traceguard_benchmark/{metrics,registry,unified}.py` | Ruff format 修复（PR Gate 失败文件） |
| 新增测试 3 项 | `test_compiler_plan_then_act_run021.py` / `test_migration_concurrency_run021.py` / `test_repair_auto_rollback_run021.py` |

## 3. 功能完成情况

| 能力 | 状态 | 说明 |
|---|---|---|
| Compiler | PASS（本轮范围） | Plan-then-Act 真实闭环：语义规划 → 确定性绑定真实对象 → DRAFT 候选；安全边界 11 项测试 |
| Diagnosis | PARTIAL | 沿用 RUN-020 真实双根因注入 E2E（真实证据、非合成 JSON），本轮未新增故障机制 |
| Repair | PASS（本轮范围） | 确定性自动回滚：真实 FAILED 触发 → CAS → 版本恢复验证 → ROLLED_BACK；5 项专项测试 |
| Benchmark | PARTIAL | Rule / Real / Plan 三臂真实对照可复现；前端对比视图本轮未做 |
| 前端 | NOT_RUN（本轮） | 无新增页面；Compile 页面 UI/axe 未扩展 |
| Execution / Reliability | BLOCKED | CI 120 分钟门禁需 Actions 权限 |
| CI / 门禁 | PARTIAL | 本地全绿；PR/Nightly/Reliability CI 因无凭据 NOT_RUN/BLOCKED |

## 4. 测试情况

| 范围 | 结果 | 证据 |
|---|---|---|
| Ruff check / format | PASS | `ruff check` 全绿；`format --check` 348 files |
| Backend 全量 | **1309 passed / 39 skipped / 0 failed**（451s） | `pytest -q --basetemp=.pytest-tmp/run021-full` |
| PostgreSQL 16 | **NOT_RUN** | 本地无 PG，39 项 skip（不等于通过） |
| Plan-then-Act 单测 | 32 passed（含编译器回归） | `test_compiler_plan_then_act_run021.py` + `test_compiler_nl_run020.py` |
| 并发迁移 | 10 passed | `test_migration_concurrency_run021.py` + `test_migration_v8.py` |
| 自动回滚 | 15 passed（含 Repair 回归） | `test_repair_auto_rollback_run021.py` + `test_repair_crash_recovery.py` |
| UI / axe | **NOT_RUN** | 本轮未扩展验收脚本 |
| 真实 LLM | 本地 PASS（46 条 ×2 臂真调用） | `run021-compiler-plan-vs-real`；CI BLOCKED（缺 Secret） |
| Benchmark | PASS（可复现三臂） | `docs/assets/run021-bench/.../result.json` |
| Reliability 120 分钟 | **BLOCKED** | 见 RELIABILITY-REPORT |

详见 `RUN-021-TEST-REPORT.md`。

## 5. 关键指标（真实数据）

### 5.1 Compiler Benchmark（46 条冻结 Holdout，真 DeepSeek）

| arm | step_accuracy | assertion_accuracy | gate_accuracy | 成本 |
|---|---|---|---|---|
| Rule 基线 | 0.9294 | 0.9853 | 0.9348 | $0 |
| Real（RUN-020 直接生成） | 0.9011 | 0.9853 | 0.9348 | $0.004699 |
| Plan（RUN-021） | **0.9294** | 0.9853 | 0.9348 | $0.005472 |

- Plan 臂 medium 难例 step_accuracy 0.9125 → **1.0**；hard 难例三臂同为 0.8286（未伪造提升）；
- Plan 臂失败样本 7（与规则臂相同），real 臂 9；
- 结论：Plan **达到**规则基线、**优于**直接 LLM；未声称在 hard 难例上超过基线；46 条小样本不做显著性宣称。

### 5.2 稳定性 / 回滚

- SQLite 并发迁移：10 项专项全绿（含 4 进程、10 轮 ×4 线程压力、瞬时锁恢复）；
- 自动回滚：CAS 回滚后逐字段验证恢复 base 快照；重复事件版本数不增；CAS 冲突进入人工状态。

## 6. 真实闭环

1. **Plan-then-Act 生成闭环**（单测级真实链路）：改写措辞需求 → `compile_plan` 语义规划 →
   确定性 StepGenerator 绑定真实 locator → DRAFT 候选（不自动绑定 Oracle）。证据：
   `test_plan_fixes_paraphrased_scenario_misclassification` + `llm_meta.plan`。
2. **真实 Benchmark 闭环**：46 条 Holdout ×3 臂真 DeepSeek 调用，逐样本 predicted/expected 落盘，
   manifest SHA-256 冻结，命令可复现。证据：`run021-compiler-plan-vs-real-compiler/result.json`。
3. **Repair 自动回滚闭环**（集成测试级真实 DB + CAS）：PROMOTED 提案 → 真实 FAILED 终态 Run 触发 →
   `rollback_version_cas` 晋升回滚版本 → 版本恢复逐字段验证 → ROLLED_BACK + 证据链；重复触发幂等。
   证据：`test_repair_auto_rollback_run021.py` 5 项。
4. **SQLite 并发迁移闭环**：多进程/多线程冷启动 → 幂等迁移 → 版本记录唯一。证据：10 项专项测试。

> 注：第 1、3 条为真实代码调用链 + 真实 DB/Provider 的测试级闭环；
> RUN-020 的四条浏览器 E2E（登录/创建/多根因/修复全链）仍在仓库中且全量回归通过，
> 但本轮未新增浏览器 E2E，不冒充本轮新证据。

## 7. 未解决问题

| # | 问题 | 根因 | 影响 | 下一步 | 负责人 |
|---|---|---|---|---|---|
| 1 | 远程状态无法刷新 | 本机无 GitHub 凭据 / `gh` CLI | 无法核实最新远程 HEAD、PR、Actions | 维护者配置凭据后 `git fetch` 并核对 | 仓库维护者 |
| 2 | PR Gate / Nightly CI 未跑 | 同上 | 无本轮 CI 绿证据 | 推送分支触发；修复实际失败 Job | 仓库维护者 |
| 3 | Playwright Chromium CI 安装问题 | 需 CI 环境诊断 | Nightly UI 验收受阻 | 有 Actions 权限后按 WP1.2 检查版本/缓存/依赖 | 仓库维护者 |
| 4 | Reliability 120 分钟 | 需 workflow_dispatch + 写权限 | 生产准入不满足 | 维护者 `gh workflow run reliability-gate.yml` | 仓库维护者 |
| 5 | 真实 LLM CI | 仓库缺 `DEEPSEEK_API_KEY` Secret | CI 真实调用 BLOCKED | Settings → Secrets 配置后重跑 | 仓库维护者 |
| 6 | Compile 页面 UI/axe | 本轮未扩展验收脚本 | 前端验收不完整 | 纳入 UI Acceptance + axe 脚本 | 下一轮开发 |
| 7 | +8 条真实业务场景 E2E | 本轮时间限制 | 泛化覆盖不足 | 按 DESIGN §2.4 补自然语言 E2E | 下一轮开发 |
| 8 | Diagnosis 新故障机制 | 本轮未新增 | 复杂故障泛化证据有限 | 按 WP3 注入 5 组故障（含 2 组双故障） | 下一轮开发 |
| 9 | Benchmark 前端视图 | 本轮未做 | 用户无法查看三臂对比 | 接入 `result.json` 真实数据 | 下一轮开发 |
| 10 | hard 难例 4 条仍失败 | 关键词/画像映射局限 | step_accuracy hard 0.8286 | 扩展画像对象同义词与规划标签 | 下一轮开发 |
| 11 | PostgreSQL 16 专项 | 本地无 PG | 39 项 skip | CI Nightly PG16 job 或提供 `TG_TEST_POSTGRES_URL` | 仓库维护者 |

## 8. 生产准入：NO-GO

| 门禁 | 状态 |
|---|---|
| 基线审计 | PARTIAL（本地完成，远程 BLOCKED） |
| 本地 Backend / 静态门禁 | PASS |
| PR Gate / Nightly Gate | NOT_RUN（CI 权限） |
| PostgreSQL 16 | NOT_RUN |
| UI / a11y | NOT_RUN |
| Compiler 真实闭环 | PASS（Benchmark + 测试级） |
| Diagnosis / Repair | PARTIAL / PASS（本轮范围） |
| Benchmark 三臂可复现 | PASS |
| Reliability 120 分钟 | BLOCKED |
| 真实 LLM CI | BLOCKED |
| 安全（本轮范围） | PASS |
| 文档一致性 | PASS |

**NO-GO**：关键门禁（PR/Nightly CI、PG16、UI/a11y、Reliability 120 分钟、真实 LLM CI）
未在本轮完成，任一项缺失都不足以宣称正式生产准入通过。

## 9. 下一阶段建议

只列真正未完成的工作：① 配置 GitHub 凭据并跑通 PR/Nightly；② 在 CI 侧修复 Chromium 安装并完成 UI/axe；
③ `gh workflow run reliability-gate.yml` 跑满 120 分钟；④ 配置 `DEEPSEEK_API_KEY` Secret 跑真实 LLM CI；
⑤ 补 +8 条真实业务自然语言 E2E 与 5 组故障注入；⑥ Benchmark 前端真实数据视图；
⑦ 扩展 hard 难例画像映射；⑧ PG16 专项证据。不重复本轮已完成的 Ruff/SQLite/Plan-then-Act/自动回滚。

## 10. 提交历史

（按工作包边界独立提交；本文件为收口提交，最终 HEAD 以 `git log -1` 为准。）
