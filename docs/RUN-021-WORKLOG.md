# RUN-021 工作日志

> 分支 `workbuddy/run021-intelligence-quality`，基线 `156e72e`。

## 阶段 1：WP0 基线审计
- 读取远程/本地 Git：本地干净 @ `156e72e`，分支 `workbuddy/run019-product-completion`。
- `git fetch` 因 GitHub 凭据缺失失败；无 `gh` → 记为 BLOCKER，不冒充已核对远程。
- 阅读 RUN-020 FINAL/DESIGN/WORKPACKAGES + `.workbuddy-run/` 台账，核对 10 项已知问题现状。
- 创建 RUN-021 独立分支，保留 RUN-020 全部历史。

## 阶段 2：WP1 CI/测试门禁
- 复现 `ruff format --check` 失败：3 个 benchmark 文件；统一 ruff 0.17.6 重排，全仓复检通过。
- 定位 SQLite 偶发失败根因：`_apply_migrations()` 在重试循环外；移入循环整体重试。
- 新增 6 项并发迁移测试（多线程/多进程/重复/失败恢复/非重试错误/压力）；10 项专项全绿。
- 全量 `pytest -q`：1309 passed / 39 skipped（PG 未配置，如实 skip）。

## 阶段 3：WP2 Compiler 质量
- 逐样本分析 46 条 holdout：改写措辞误判 + LLM 追加 wait/多余断言两类根因。
- 新增 `compile_plan` Schema 与 `plan_then_act` 模式：模型只规划语义标签，确定性规则绑定真实对象。
- 11 项 Plan-then-Act 单测 + 边界测试；与编译器既有 21 项回归合计 32 passed。
- 真实 DeepSeek 三臂 benchmark：rule 0.9294 / real 0.9011 / plan 0.9294（step accuracy）。

## 阶段 4：WP4 Repair 自动回滚
- 新增 `auto_rollback()`：真实 FAILED 终态 Run 触发 → CAS → 版本恢复验证 → ROLLED_BACK。
- 5 项破坏性测试（成功/幂等/非失败拒绝/CAS 冲突人工态/人类主体校验）；含既有回归 15 passed。

## 阶段 5：文档与收口
- 生成 8 份 RUN-021 文档 + 4 份 `.workbuddy-run/` 台账；统一口径为实际命令证据。
- 对外阻塞项（远程凭据/CI/PG16/Reliability/Secret）逐项 BLOCKED/NOT_RUN，不伪造通过。
