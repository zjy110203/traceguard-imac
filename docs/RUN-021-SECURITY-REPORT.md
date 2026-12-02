# RUN-021 安全与权限报告

> 范围：本轮新增代码的权限边界 + 既有安全套件的全量回归。
> 口径：本轮未新增前端页面/路由，未扩大任何主体权限；真实 CI 权限项如实 BLOCKED。

## 1. 本轮新增代码的安全不变量

| 检查项 | 结果 | 证据 |
|---|---|---|
| Compiler 模型不能输出 locator / css / xpath / URL / expected | PASS | `CompilePlan` schema `extra=forbid` + 枚举白名单；`test_plan_cannot_invent_locator_or_expected` |
| 规划 steps 不直接变可执行步骤（防 wait/多余断言注入） | PASS | `_plan_generation()` 只把 steps 写入 `llm_meta.plan`；`test_plan_steps_never_become_executable_directly` |
| needs_context / conflicts 不强行生成、不把不确定当事实 | PASS | 回落规则 + 显式警告；2 项专项测试 |
| 越界标签 / 低置信度回落规则 | PASS | `test_plan_out_of_whitelist_falls_back` + schema 枚举拒绝测试 |
| 候选恒 DRAFT、不自动绑定 Oracle、不自动审批 | PASS | `test_plan_does_not_auto_approve_or_bind_oracle` |
| AI / 系统主体不能走人工回滚接口 | PASS | `svc.rollback(pid, "agent:gpt-4", ...)` → AUTHORIZATION_ERROR |
| 自动回滚主体固定为内部 `system:auto-rollback`，人工路径仍 `require_human_actor` | PASS | 独立 `_settle_auto_rolled_back()`；未修改 `rollback()` 的人类主体校验 |
| 自动回滚只有真实 FAILED 终态 Run 可触发 | PASS | `test_auto_rollback_rejects_non_failed_trigger`（PASSED/在途均拒绝） |
| 自动回滚 CAS 冲突不覆盖他人成果 → NEEDS_MANUAL_ROLLBACK | PASS | `test_auto_rollback_cas_conflict_enters_manual_state` |
| 密钥不进入代码 / 报告 / 审计正文 | PASS | benchmark 脚本只读 `.env`；报告仅记录成本与 provenance，不写密钥 |

## 2. 既有安全套件（全量回归内）

`pytest -q` 全量 1309 passed 覆盖既有：Prompt Injection、模型输出不可信丢弃、Fake Provider 生产禁用、
审计 fail-closed 与脱敏、观测接口 RBAC、Workspace 隔离、Repair 审批门禁、Oracle 绑定门等。
本轮未削弱任何断言、未删除任何测试、未降低门禁标准。

## 3. BLOCKED / 未覆盖

| 项 | 状态 | 原因 |
|---|---|---|
| GitHub Actions 侧 Secret 保护验证 | BLOCKED | 无仓库权限/凭据，无法在 CI 侧核实 Secret 使用 |
| 真实 LLM CI（DEEPSEEK_API_KEY） | BLOCKED | 仓库未配置 Secret；本地真实调用不冒充 CI |
| 前端 403 / SSE 授权专项（本轮新增页面） | NOT_RUN | 本轮无新增页面；沿用 RUN-020 证据 |
| Prompt Injection 对 plan prompt 的专项红队 | NOT_RUN | schema 从结构上拒绝夹带字段，但未做独立红队数据集 |

## 4. 结论

本轮新增能力的安全边界有专项测试与代码级不变量支撑；**未扩大 Repair 审批权限、未让 AI 绕过人工审核**。
生产准入层面的安全门禁仍受外部权限限制，见 FINAL-REPORT §8。
