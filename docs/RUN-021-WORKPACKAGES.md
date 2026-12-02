# RUN-021 工作包

> 分支：`workbuddy/run021-intelligence-quality`；基线 HEAD `156e72e`。
> 状态口径：PASS / PARTIAL / BLOCKED / NOT_RUN 严格区分；本文件与 TEST/FINAL 报告同源。

| 工作包 | 内容 | 状态 | 证据 |
|---|---|---|---|
| WP0 | 基线审计（远程/本地/run020 报告/实际代码） | PARTIAL | 远程 fetch 因无凭据失败 → BLOCKER；本地审计完成，见 DESIGN §0 |
| WP1.1 | PR Gate Ruff format | PASS | 3 文件 reformatted；全仓 `ruff check` + `format --check` 全绿（348 files） |
| WP1.2 | Playwright Chromium 安装 | BLOCKED | CI 需 Actions 权限；本地浏览器在 macOS 缓存路径，非 CI 证据 |
| WP1.3 | SQLite 并发迁移稳定性 | PASS | `db.py` 重试修复 + `test_migration_concurrency_run021.py` 6 项；全量 1309 passed |
| WP1.4 | 全量测试（本地） | PASS | `pytest -q` 1309 passed / 39 skipped（PG 未配置，如实 skip） |
| WP2.1 | 生成质量逐层定位 | PASS | 46 条 holdout 逐样本 diff；两类根因见 DESIGN §2.1 |
| WP2.2 | Plan-then-Act | PASS | `compile_plan` schema + `plan_then_act` mode；11 项单测；11 项 bounds 测试 |
| WP2.3 | 真实 Benchmark 对比 | PASS | `run021-compiler-plan-vs-real` 真 DeepSeek 三臂；见 BENCHMARK-REPORT |
| WP2.4 | +8 条真实业务场景自然语言 E2E | NOT_RUN | 本轮未新增；RUN-020 已有登录/创建两条真实闭环，见 FINAL §未解决 |
| WP2.5 | Compiler 安全边界 | PASS | schema 拒绝 locator/expected；needs_context/conflicts 不生成；DRAFT+无自批 |
| WP3 | Diagnosis 真实复杂故障泛化 | PARTIAL | 沿用 RUN-020 真实双根因注入 E2E（5s，真实证据）；本轮未新增故障机制 |
| WP4 | Repair 自动回滚 | PASS | `auto_rollback()` + 5 项破坏性/幂等测试（15 passed 含既有回归） |
| WP5 | Benchmark 统一评测升级 | PARTIAL | 新增 `plan` 臂与三臂对照；Rule/LLM/Plan 前端视图本轮未做 |
| WP6 | 前端产品化与全链路 E2E | NOT_RUN | Compile 页面 UI/axe 未扩展；本轮无新增前端页面 |
| WP7.1 | Reliability 120 分钟 | BLOCKED | 需 CI workflow_dispatch + Actions 写权限（本机无 gh/令牌） |
| WP7.2 | 安全与权限 | PASS（本轮范围） | 人工回滚人类主体测试 + 既有 RBAC/注入/Workspace 全套回归 |
| WP7.3 | 真实 LLM CI | BLOCKED | 本地真实 DeepSeek PASS；CI 缺 DEEPSEEK_API_KEY Secret |
| WP7.4 | 发布准入 GO/NO-GO | PARTIAL | 见 FINAL-REPORT §8：NO-GO（关键外部门禁未完成） |

## 依赖与顺序

WP0 → WP1（Ruff/SQLite 修复）→ WP2（Plan-then-Act + Benchmark）→ WP4（自动回滚）→ 文档收口。
WP3/WP5/WP6/WP7 中受外部权限或本轮时间限制的部分如实标注，不以"通过"字样掩盖。

## 提交规划

按工作包边界独立提交：
1. `fix(ci): stabilize ruff format and sqlite concurrent migration`
2. `feat(compiler): plan-then-act generation with real benchmark comparison`
3. `feat(repair): deterministic auto-rollback with verification`
4. `docs(run021): design, workpackages, test/benchmark/final reports and ledgers`

不合并 main、不创建 PR（无权限）、不部署生产、不删除任何已有资产。
