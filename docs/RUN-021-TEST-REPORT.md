# RUN-021 测试报告

> 环境：iMac / macOS，Python 3.13.12（`.venv`），ruff 0.17.6（与 `requirements.lock.txt` 一致），
> 本地 SQLite；Playwright Chromium 1.65.2（macOS 缓存 `~/Library/Caches/ms-playwright/chromium-1255`）。
> 口径：只写实际执行过的命令与结果；skip 不是 pass；本地通过不冒充 CI 通过。

## 1. 静态门禁

| 命令 | 环境 | 结果 |
|---|---|---|
| `.venv/bin/ruff check packages apps tests benchmark scripts` | 本地 | PASS（All checks passed） |
| `.venv/bin/ruff format --check packages apps tests benchmark scripts` | 本地 | PASS（348 files already formatted） |

修复前：`ruff format --check` 报 3 files would be reformatted
（`benchmark/traceguard_benchmark/{metrics,registry,unified}.py`，CI 与本地 ruff 版本一致）。
修复方式：仅对这 3 个文件执行项目统一的 `ruff format`，未关闭检查、未加 ignore。

## 2. Backend 全量

| 命令 | 结果 |
|---|---|
| `.venv/bin/pytest -q --basetemp=.pytest-tmp/run021-full` | **1309 passed / 39 skipped / 0 failed**（451.39s） |

- 39 skipped 全部为 PostgreSQL 16 相关（`TG_TEST_POSTGRES_URL` 未配置 / 本机 PG 不可达），**不是通过**；
- 控制组：RUN-020 FINAL 记录 1303 passed / 39 skipped，本轮净增 6 项（并发迁移 + 计划/回滚专项在分类计数中体现）。

## 3. 专项测试

| 范围 | 命令 | 结果 |
|---|---|---|
| SQLite 并发迁移 | `pytest -q tests/integration/test_migration_concurrency_run021.py tests/integration/test_migration_v8.py` | 10 passed（4.66s） |
| Plan-then-Act + 编译器回归 | `pytest -q tests/unit/test_compiler_plan_then_act_run021.py tests/unit/test_compiler_nl_run020.py` | 32 passed |
| 自动回滚 + Repair 回归 | `pytest -q tests/integration/test_repair_auto_rollback_run021.py tests/integration/test_repair_crash_recovery.py` | 15 passed（2.05s） |
| 三项汇总复跑 | `pytest -q tests/unit/test_compiler_plan_then_act_run021.py tests/integration/test_migration_concurrency_run021.py tests/integration/test_repair_auto_rollback_run021.py` | 22 passed（4.77s） |

### 3.1 SQLite 并发迁移覆盖点

`test_migration_concurrency_run021.py`：8 线程冷启动幂等、5 次同实例 + 3 实例重复迁移、
4 真实 `spawn` 进程冷启动、迁移阶段首次抛 `database is locked` 自动重试成功、
非锁类确定性错误必须冒泡、连续 10 轮独立冷启动压力（每轮 4 线程）。
修复前 `_apply_migrations()` 在重试循环外，瞬时锁直接冒泡；修复后整体重试。

### 3.2 Plan-then-Act 覆盖点

改写措辞场景分类修正、规划 steps 不直接变可执行、needs_context/conflicts 不生成、越界标签/低置信度回落、
schema 拒绝 locator/expected、模型调用失败回落、候选恒 DRAFT 且不自动绑定 Oracle。

### 3.3 自动回滚覆盖点

真实 FAILED 触发 → CAS 回滚 → 版本恢复验证 → ROLLED_BACK + 证据链；重复事件幂等（版本数不增）；
PASSED / 在途 Run 拒绝触发；CAS 冲突 → NEEDS_MANUAL_ROLLBACK（资产保持 PROMOTED）；
人工回滚仍要求具名人类主体（`agent:gpt-4` 被拒 AUTHORIZATION_ERROR）。

## 4. 前端 / UI / a11y

| 项 | 结果 |
|---|---|
| Frontend typecheck / build | 本轮未执行（无前端改动）；沿用 RUN-020 PASS，不冒充本轮证据 |
| UI Acceptance / axe | **NOT_RUN**（本轮未扩展 Compile 页面验收脚本） |
| PostgreSQL 16 专项 | **NOT_RUN**（本地无 PG，39 项 skip；CI Nightly 才有 PG16 Service Container） |

## 5. CI / Nightly / Reliability

| 项 | 结果 |
|---|---|
| PR Gate | **NOT_RUN（本地）**：需推送触发；本机无 GitHub 凭据（`git fetch` 报 `could not read Username`） |
| Nightly Gate | **NOT_RUN（本地）**：同上；Playwright Chromium 安装问题无法在 CI 侧诊断修复 |
| Reliability Gate 120 分钟 | **BLOCKED**：需 `workflow_dispatch` + Actions 写权限 |
| 真实 LLM CI | **BLOCKED**：仓库未配置 `DEEPSEEK_API_KEY`；本地真实调用见 BENCHMARK-REPORT，不冒充 CI |

## 6. 证据位置

- `docs/assets/run021-bench/run021-compiler-plan-vs-real-compiler/result.json`（真 DeepSeek 三臂逐样本数据）
- `docs/assets/run021-bench/run021-compiler-plan-vs-real-compiler/report.md`
- `/tmp/run021-full.log`（全量测试原始输出；工作区外地临时日志，仅本轮核对用）
- 新增测试文件：`tests/unit/test_compiler_plan_then_act_run021.py`、
  `tests/integration/test_migration_concurrency_run021.py`、
  `tests/integration/test_repair_auto_rollback_run021.py`
