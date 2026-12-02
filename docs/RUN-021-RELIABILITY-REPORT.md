# RUN-021 Reliability 报告

> 结论：**BLOCKED / NOT_RUN（CI 级 120 分钟门禁）**。本文件如实记录阻塞原因与已有替代证据，
> **不把本地短测或 RUN-020 证据冒充本轮 120 分钟验证**。

## 1. 目标与状态

| 要求 | 状态 | 说明 |
|---|---|---|
| 至少 120 分钟长时间运行 | BLOCKED | Reliability Gate 仅 `workflow_dispatch`，需 Actions 写权限 |
| 多 Worker / Worker 重启 / Lease 过期 / Fencing | NOT_RUN（本轮） | 沿用 RUN-020 既有测试，非本轮新证据 |
| SSE 断连恢复 / DB 连接恢复 / Artifact GC / 队列积压 | NOT_RUN（本轮） | 同上 |
| CI 级验证 | BLOCKED | 本机无 `gh` CLI；`git fetch` 因 GitHub 凭据缺失失败 |

## 2. 阻塞链路（具体动作）

- 现象：`git fetch --all --prune` → `fatal: could not read Username for 'https://github.com': terminal prompts disabled`；
  `gh: command not found`。
- 需要的外部动作：由有仓库 Actions 写权限的维护者执行
  `gh workflow run reliability-gate.yml`，按 `.github/workflows/reliability-gate.yml` 与
  `docs/RUN-020-RELEASE-ADMISSION.md` §1 的 9 条硬条件验收，并把 run URL / Job Summary 回填本文件。
- 本轮不得伪造：不用 Fake Provider 冒充真实 LLM；不把本地通过写成 CI 通过；不把部分 Job 写成 Gate 通过。

## 3. 本轮可复用的稳定性证据（明确标注来源）

| 证据 | 来源 | 说明 |
|---|---|---|
| SQLite 并发迁移 10 项（含 4 进程、10 轮压力） | 本轮新增，`test_migration_concurrency_run021.py` | 秒级专项，**不是** 120 分钟长稳 |
| 全量 1309 passed / 39 skipped | 本轮 `pytest -q` | 451 秒全量回归，**不是** Reliability Gate |
| 62 分钟 soak 33/33 | RUN-019/RUN-020 历史证据 | 历史轮次，非本轮 |

## 4. 未解决异常

无本轮实测的长稳异常（因未执行 120 分钟门禁）。SQLite 偶发迁移问题已修复并有针对性压力测试；
但"修复后长稳中不再复现"仍需 CI Reliability Gate 确认。

## 5. 结论

Reliability 维度**不满足生产准入**。在 CI 门禁真实跑满 120 分钟并产出证据前，不得把该维度写成 PASS。
