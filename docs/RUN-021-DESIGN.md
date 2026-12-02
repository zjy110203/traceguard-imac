# RUN-021 设计：智能能力效果提升、真实场景泛化与生产准入收口

> 分支：`workbuddy/run021-intelligence-quality`；基线 HEAD：`156e72e`（RUN-020 FINAL，工作区干净）。
> 本文件描述本轮方案设计与取舍。**所有"通过"结论以 `RUN-021-TEST-REPORT.md` 的真实命令与证据为准。**

## 0. 审计结论（WP0）

重新读取远程与本地：本地 HEAD `156e72e`，分支 `workbuddy/run019-product-completion`，工作区干净。
`git fetch --all` 因 GitHub 凭据缺失失败（`could not read Username`），无 `gh` CLI → **远程状态无法刷新**，
记为 ACCESS/INFRA_BLOCKER，不冒充"已核对最新远程 HEAD"。远程跟踪分支仍为 RUN-020 基线 `156e72e`。

从该基线创建 `workbuddy/run021-intelligence-quality`，完整保留 RUN-020 历史，未从旧 main 重开。

RUN-020 暴露的 10 项问题中，本轮实际处置：

| # | RUN-020 问题 | 本轮结论 |
|---|---|---|
| 1 | PR Gate Ruff format 失败 | **修复**：`benchmark/traceguard_benchmark/{metrics,registry,unified}.py` 3 文件按项目统一 ruff 0.17.6 重排 |
| 2 | Nightly Playwright Chromium 安装 | 本地浏览器在 macOS 缓存路径；CI 证据需 Actions 权限 → BLOCKED（如实） |
| 3 | SQLite 并发迁移偶发失败 | **修复**：`_apply_migrations()` 移入重试循环；新增 6 项多线程/多进程/压力/失败恢复测试 |
| 4 | Compile 页面未进 UI/axe | 本轮未扩展验收脚本 → NOT_RUN（如实，见 TEST-REPORT） |
| 5 | CI 真实 LLM 受 Secret 限制 | 本地真实 DeepSeek 可用；CI Secret 仍缺 → BLOCKED（如实） |
| 6 | LLM Compiler 指标低于规则基线 | **修复**：实现 Plan-then-Act；真实 holdout 上 step accuracy 从 0.9011 提升到 0.9294（=规则基线） |
| 7 | Diagnosis 复杂真实多故障不足 | RUN-020 已有真实注入双根因 E2E；本轮未新增 → 保留证据、如实标注 |
| 8 | Repair 自动回滚未闭环 | **修复**：新增 `auto_rollback()` 确定性回滚 + 5 项破坏性测试 |
| 9 | Reliability Gate 未 CI 验证 | 需 workflow_dispatch + Actions 权限 → BLOCKED（如实） |
| 10 | 台账与报告不一致 | 本轮统一以实际命令证据回填 |

## 1. WP1：CI / 测试门禁收口

- Ruff：只 reformat 真正失败的 3 个文件，不关闭 format 检查、不加忽略规则；本地与 CI 均用 `requirements.lock.txt` 锁定的 ruff 0.17.6。
- SQLite 并发：`Database.create_schema()` 原重试循环只包住 `Base.metadata.create_all()`，`_apply_migrations()` 在外层调用；
  迁移 DDL / 版本 INSERT 的瞬时锁错误 `database is locked` 会直接冒泡。因 `create_all` 与迁移都幂等，
  把两者作为整体放入重试循环（指数退避，不加大量 sleep）。新增测试覆盖并发初始化、重复迁移、真实多进程、
  瞬时锁失败恢复、非重试错误不吞、连续压力。

## 2. WP2：AI Compiler 生成质量（核心）

### 2.1 根因（不是改评分标准）

对 46 条冻结合集逐层分析，真实臂低于规则基线的根因有两类：

1. **关键词解析对改写措辞失效**：`凭证有效即可完成身份认证` / `录错密码会看到红字提示` / `把项目建出来并确认落库`
   被规则解析为 `generic`，step accuracy 只有 0.4；
2. **直接 LLM 生成引入噪声**：RUN-020 的 `llm_plus_rule_validation` 把模型步骤追加进规则步骤，
   模型插入 `wait` / 多余断言，LCS 口径下 step accuracy 从 0.9294 掉到 0.9011。

### 2.2 方案：Plan-then-Act

新增严格结构化 Schema `compile_plan`（`extra=forbid`，枚举白名单）：

- 模型**只输出语义标签**：goal / scenario / page / steps(intent+semantic_object) / expected_kinds /
  needs_context / conflicts / confidence。**结构上不能输出 locator / URL / expected 值**；
- 规划标签必须在画像白名单内，低置信度 / needs_context / conflicts 一律不采信并回落规则；
- 采信时用规划标签重建 `RequirementGraph`（修正 scenario/page，把由改写措辞造成的
  `MISSING_EXPECTED_RESULT` 标记为"推断期望"而非阻断），再由**确定性 StepGenerator 绑定真实页面对象**生成步骤。
  模型 steps 只作为审计证据写入 `llm_meta.plan`，**绝不直接变成可执行步骤**。

不变量：候选恒 DRAFT；不自动绑定 Oracle；不绕过 Replay；不绕过人工审核；来源可审计。

### 2.3 质量目标（见 BENCHMARK-REPORT）

保留 46 条冻结 Holdout 与规则基线；新增 `plan` 臂与 `real`（直接生成）臂对照。
目标：改进后 LLM 核心指标**达到或超过**规则基线。实测 plan 臂 step accuracy 0.9294 = 规则基线，
高于 real 臂 0.9011；**未伪造"超过基线"的结论**。

## 3. WP4：Repair 自动回滚

新增 `RepairService.auto_rollback()`：只有**真实 FAILED 终态 Run**可触发（校验 verdict + execution_status），
复用 `catalog.rollback_version_cas`（CAS + 幂等回执 + 版本快照）；回滚后逐字段验证正式版本恢复到 base
（steps/assertions/data_bindings）；重复事件命中回执直接返回；CAS 冲突/验证失败 → `NEEDS_MANUAL_ROLLBACK`
明确人工状态，状态保持 PROMOTED（资产未被破坏）。人工 `rollback()` 仍强制 `require_human_actor`，
系统主体 `system:auto-rollback` 只在内部 `auto_rollback()` 路径使用，**不扩大 AI 权限**。

## 4. 范围与诚实的边界

本轮在可用时间内完成 WP0/WP1/WP2/WP4 及 WP5 基准臂升级，并记录真实数据。
WP3 沿用 RUN-020 的真实双根因注入 E2E（未新增故障机制）；WP6 未扩展 Compile 页面 UI/axe；
WP7 的 120 分钟 Reliability、CI 真实 LLM、远程 PR/Actions 因外部权限为 BLOCKED/NOT_RUN。
所有未完成项在 FINAL-REPORT 中逐项列出，不以文档或本地结果冒充 CI/生产准入通过。
