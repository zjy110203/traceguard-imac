# RUN-020 FINAL REPORT：AI-Native Testing Intelligence & Autonomous Quality Loop

> 分支：`workbuddy/run019-product-completion`
> 起始 HEAD：`48cb866`（RUN-020-PREPARATION 回填）
> 代码交付 HEAD：`cf88065`（其后仅 README/报告回填提交，无代码变更）
> 报告口径：**只写实际执行过的结果**。`PASS` / `PARTIAL` / `FAIL` / `BLOCKED` / `NOT_RUN` 严格区分，
> 0 分母指标显示 `NOT_MEASURED`，负结果照实写。

---

## 1. 最终分支与 HEAD

| 项 | 值 |
|---|---|
| 分支 | `workbuddy/run019-product-completion`（沿用 RUN-019 交付分支，未切换历史分支） |
| 起始 HEAD | `48cb866` |
| 代码交付 HEAD | `cf88065`（其后仅文档回填） |
| 工作区 | 全部改动已提交；`git status --porcelain` 为空 |
| main | 未合并、未改写、未强推 |

## 2. 完成的工作包

| WP | 内容 | 状态 | 关键文件 |
|---|---|---|---|
| WP0 | 现状盘点（以源码为准，不假定 RUN-019 数字） | **PASS** | 本报告 §3 |
| WP1 | 统一 AI Runtime + 三态 Provider + 重试/校验/预算/审计/降级 | **PASS** | `packages/agents/traceguard_agents/ai/*`、`db.py` v15 |
| WP2 | 自然语言需求 → 可执行 TestCase 候选 | **PASS（核心）** | `compiler/nl/*`、`services/compiler_service.py`、`routers/intelligence.py` |
| WP3 | 多根因 Diagnosis（簇化/独立支持/冲突/弃权/主因排序） | **PASS（限定）** | `evidence/diagnosis/multifault.py`、`diagnosis_service.py` |
| WP4 | 受控 Repair（契约 / 计划 / 沙箱 / 审批 / 晋升 / 回归 / 回滚） | **PASS（限定）** | `healing/patch_contract.py`、`locator_repair.py`、`assertion_repair.py`、`repair_service.py` |
| WP5 | 统一 Benchmark（registry/manifest/metrics/CLI/CI job） | **PASS** | `benchmark/traceguard_benchmark/{registry,metrics,unified}.py`、`scripts/run020_benchmark.py` |
| WP6 | 端到端闭环（真实浏览器 + 真实 DB） | **PASS（四条链路）** | `tests/e2e/test_run020_nl_loop.py`、`test_run020_nl_create_loop.py`、`test_run020_multi_root_diagnosis.py`、`test_run020_repair_loop.py` |
| WP7 | 前端智能编译工作台 + AI 运行态 | **PARTIAL** | `apps/web/src/views/CompileView.vue`、`router.ts`、`api.ts` |
| WP8 | 安全与可靠性（注入/权限/审计/隔离） | **PASS（本轮范围）** | `tests/integration/test_ai_api_run020.py`、`tests/unit/test_ai_runtime_run020.py` |
| WP9 | 全面测试 | **PASS（本地）** | 见 §14–§18 |
| WP10 | CI / Nightly / Reliability Gate | **PARTIAL** | `.github/workflows/benchmark-gate.yml`、`scripts/ci_holdout_guard.py` |

## 3. WP0 现状矩阵（以源码核对，不引用旧结论）

| 能力 | 盘点前状态 | 本轮动作 |
|---|---|---|
| LLM 调用 | 只有 `DeepSeekProvider` 具体类 + 内部重试；无统一 Runtime、无结构化 Schema、无 DB 审计 | 新增 `ai` 包；`LLMError` 增加 `retry_after` |
| Compiler | 只有 trace → 用例；自然语言入口不存在 | 新增 `compiler/nl` 全链路 + 3 个 API |
| Diagnosis | 规则假设 + Graph 裁决；无簇化/独立支持/弃权原因 | 新增 `multifault.py` 附加层（不改写状态机） |
| Repair | 有沙箱/审批/晋升/回滚；LLM 补丁缺少统一契约 | 新增 `PatchContract` + locator/assertion 计划 + `/repairs/patch-plan` |
| Benchmark | 旧 v5 场景化基准；无统一 registry/manifest guard | 新增统一数据集 + 指标 + 单一入口 + CI job |
| DB | 迁移到 v14 | v15 `tg_llm_call`、v16 `tg_bench_sample` |
| 前端 | 无自然语言编译入口 | 新增 `/compile` 工作台 |

### 3.1 本轮发现并修复的既有缺陷（不是新功能）

| 缺陷 | 真实影响 | 修复 |
|---|---|---|
| `diff_allowed()` 无法匹配带下标的真实路径 | 任何 `steps[3].target` 形式的修复补丁都会被判 `FORBIDDEN_CHANGE_PATH`（LLM 修复建议在默认关闭时未暴露） | 归一化 `steps[N]` → `steps[]` 再比对模板；补 4 条回归断言 |
| LLM 步骤"追加式合并" | 出现"断言之后再填表"，真实臂 step accuracy 0.7789（低于规则） | 合并插入 assert 之前、按 (action,target) 去重；提升到 0.9014 |
| 候选预检无法执行 DRAFT | 无法实现"通过真实回放才进审核队列" | 仅对 `compiler_flow` + sandbox 放行 DRAFT；正式 Run 仍要求 APPROVED |
| 浏览器在主线程挂起 event loop | 后续 `asyncio.run` 测试连锁报错（TeamFlow 9 例 error） | E2E 把执行放到工作线程，与生产 API 线程池一致 |

## 4. 新增 / 修改 / 删除统计

`git diff --shortstat 48cb866..{head}`：**79 files changed, 21044 insertions(+), 17 deletions(-)**。

| 类型 | 数量 | 说明 |
|---|---|---|
| 新增（A） | 65 | AI Runtime 14、NL 编译器 8、诊断 1、修复 3、Benchmark 3、数据集 3 套、脚本 3、测试 13、前端 1、CI 1、文档/证据 5、画像 1 |
| 修改（M） | 20 | 路由/服务/配置/迁移/执行门禁/前端壳/环境示例/功能状态 |
| 删除（D） | 0 | 未删除任何既有模块、测试或历史证据 |

插入量主要来自冻结数据集（46+72+24 条 JSONL）与基准逐样本结果（`docs/assets/run020-bench`）。

## 5. 新增 API 与 Schema

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/api/v1/intents/{id}/compile-draft` | `testcase.create` | 解析需求 + 草稿 + 问题清单，不落用例 |
| POST | `/api/v1/intents/{id}/compile` | `testcase.create` | 候选 DRAFT → 真实回放 ×2 → PENDING |
| GET | `/api/v1/intents/{id}/compile-questions` | `read` | 当前待确认问题 |
| POST | `/api/v1/repairs/patch-plan` | `repair.submit` | 受控修复计划（证据必填 + 契约校验） |
| GET | `/api/v1/system/ai/summary` | `system.observe` | 成本/延迟/错误率/三态分布 |
| GET | `/api/v1/system/ai/calls` | `system.observe` | 调用清单（无 Prompt 正文，limit ≤ 200） |
| GET | `/api/v1/system/ai/providers` | `system.observe` | 三态 Provider 配置与（可选）健康探测 |

新增 Schema：

- `tg_llm_call`（v15）：call_id/ts/trace_id/provider/provenance/model/agent/task_kind/run_id/
  tokens/latency/status/error_kind/retry_count/cost/request_fingerprint/validation_status/output_sha256；
- `tg_bench_sample`（v16）：experiment_id/suite/dataset/case/repeat/arm/provenance/predicted/expected/
  metrics/passed/cost；`(experiment_id, case_id, arm, repeat_index)` 唯一（只追加）。

## 6. 数据库迁移

| 版本 | 名称 | 幂等性 | 验证 |
|---|---|---|---|
| v15 | `run020_llm_call_audit` | `IF NOT EXISTS` + 唯一索引 | `tests/integration/test_llm_audit_persist_run020.py` 3 次调用 3 行；重复 `create_schema()` 不重复迁移 |
| v16 | `run020_bench_sample` | 同上 + 唯一键 | 重复写入同键 → 约束冲突（不允许覆盖历史） |

SQLite 与 PostgreSQL 共用 DDL；本轮本地只验证 SQLite，PG16 由 CI Nightly 的 `postgres` job 覆盖（本地 `TG_TEST_POSTGRES_URL` 未配置 → 16 skip，**不冒充通过**）。

## 7. AI Provider 与真实模型调用

| Provider | provenance | 隔离机制 | 本轮证据 |
|---|---|---|---|
| RULE | `RULE_PROVIDER` | 无 handler 即 `not_available`；禁止用于结构化生成 | 所有单测基线 |
| FAKE | `FAKE_PROVIDER` | 必须 `TG_LLM_FAKE=1` 且非 production，否则构造即 `rejected` | `run020-fake-check-compiler`（与 rule 同分：Fake 无 payload → 规则兜底，证明"不伪装"） |
| REAL | `REAL_PROVIDER` | 必须显式配置 key；重试/预算/审计全程 | 本地真实 DeepSeek：46 次调用，估算 **$0.006711** |

真实调用链证据：`docs/assets/run020-bench/run020-real-compiler-v3-compiler/result.json`
（provenance=REAL_PROVIDER，含逐样本 predicted 与错误归档）。

**负结果（照实写）**：在 46 条 compiler holdout 上，真实 LLM 合并臂的 step accuracy **0.9014**，
低于规则基线 **0.9294**；assertion accuracy 0.9706 vs 0.9853。原因：LLM 额外插入 `wait` /
额外断言类型，LCS 口径下被计为偏差。本轮**没有**证据表明 LLM 增强优于确定性规则。

## 8. Compiler 功能验收

| 项 | 结果 | 证据 |
|---|---|---|
| 需求解析（场景/页面/对象/动作/期望/未知） | PASS | `tests/unit/test_compiler_requirements_run020.py` 10 例 |
| 每条结论可回溯（source_span + basis + confidence） | PASS | 同上 `test_every_item_has_traceable_span` |
| 画像驱动定位器（禁止 css/xpath 生成） | PASS | `test_resolver_*`、`test_step_generator_*` |
| 6 类阻断 + 1 类非阻断 | PASS | `test_ambiguity_detector_*`、`test_pipeline_search_is_blocked` |
| 候选不自动绑定 Oracle | PASS | `test_pipeline_login_success_produces_candidate` |
| 人工回答可解除可验证槽位 | PASS | `test_answers_can_resolve_missing_expected_result` |
| 真实回放 ×2 后才进入审核队列 | PASS | `test_natural_language_to_promotion`、`catalog.mark_candidate_pending` 反例 |
| LLM 定位器/路由/断言越界一律丢弃 | PASS | `test_pipeline_llm_rejects_invented_locator` |
| 未验证候选不可审核 | PASS | `test_compile_without_verify_keeps_candidate_in_draft` |

## 9. Diagnosis 功能验收

| 项 | 结果 | 证据 |
|---|---|---|
| 证据簇化（step + 机制 + 时间窗） | PASS | `test_single_fault_single_cluster` / `test_two_faults_two_clusters` / `test_time_window_splits_clusters` |
| 独立支持计数（重复证据不加分） | PASS | `test_duplicate_support_does_not_inflate_rank` |
| 互斥机制冲突不强行择一 | PASS | `test_conflict_between_exclusive_mechanisms_abstains` |
| 5 类弃权原因 | PASS | `test_no_evidence_abstains` / `test_time_unaligned_support_abstains` / `test_all_duplicate_support_abstains` |
| 主因排序可复算 | PASS | `test_primary_cause_prefers_product_mechanism` / `test_ordering_is_deterministic` |
| 接入既有诊断文档 | PASS（附加层） | `diagnosis_service._multifault_block`；既有诊断回归 58 例通过 |
| 真实故障 Run 产出 multifault | **PASS** | `tests/e2e/test_run020_multi_root_diagnosis.py`：TF-API-001 + TF-UI-001 真实执行 → 证据成簇、主因 API、不弃权 |
| 真实证据上的双根因裁决 | **PASS** | 同一 Run 的真实 5xx 证据 + 真实 DOM 证据分别支撑 API/LOCATOR → 两因并存、主因 API、无冲突、独立支持各 1 |
| 产品自身单 Run 产出两个独立确认根因 | **NOT_REPRODUCIBLE** | TeamFlow 故障目录的复合项仍是"一因一果"；不伪造第二根因，改在裁决层用真实证据验证 |

## 10. Repair 功能验收

| 项 | 结果 | 证据 |
|---|---|---|
| 补丁路径白名单 / MAX_CHANGES / 禁止断言与 Oracle | PASS | `tests/unit/test_patch_contract_run020.py` 31 例 |
| 证据必填 + 未知证据拒绝 | PASS | `test_evidence_refs_are_required` / `test_unknown_evidence_is_rejected` |
| 超时只能收紧 | PASS | `test_timeout_can_only_be_tightened` |
| 断言删除 / Oracle 变更被 `validate_after` 拦下 | PASS | `test_validate_after_detects_*` |
| Locator 修复只从观测/画像派生，稳定性不降 | PASS | `test_locator_repair_*`（6 例） |
| 断言修复只允许同类型 expected 更新 | PASS（计划级） | `test_assertion_repair_*`（6 例，含 Oracle 不兼容） |
| LLM 补丁先过契约 | PASS | `RepairService._llm_patch_proposal`；未配凭据时 `called=False` |
| 修复全链（真实浏览器 + 队列 Worker） | **PASS** | `tests/e2e/test_run020_repair_loop.py`：故障→失败 Run→诊断→DOM 候选→契约→沙箱 PASSED→审批→晋升 v2→回归 PASSED→回滚 v1（35s） |
| 候选来自真实 DOM 产物（非画像/猜测） | **PASS** | DOM artifact 解析 data-testid + 相似度限域（≥0.6）；`candidate_source=run_dom` |
| 误修复自动回滚（回归 FAILED → 自动 ROLLED_BACK） | **NOT_RUN** | 本轮验证人工回滚；自动触发属 RUN-021 |

## 11. Benchmark 数据与指标

数据集（冻结，逐条 SHA-256，manifest 守卫）：

| 数据集 | 版本 | 样本 | 说明 |
|---|---|---|---|
| `compiler-holdout` | v1 | 46 | 8 场景 + 6 条难例（刻意用非关键词措辞） |
| `diagnosis-holdout` | v3 | 72 | 7 机制 ×4 变体 ×2 来源 = 56 + 8 多根因 + 8 无故障基线 |
| `repair-holdout` | v1 | 24 | test_id 变化 / 无稳定候选 / 多候选 三类 ×8 |

规则臂结果（`docs/assets/run020-bench/run020-final-rule-*`）：

| suite | 指标 | 值 |
|---|---|---|
| compiler | gate_accuracy / requirement_coverage / step_accuracy / assertion_accuracy / oracle_validity | 0.9348 / 0.8676 / 0.9294 / 0.9853 / 1.0 |
| diagnosis | macro_f1 / primary_accuracy / false_pass / false_alarm / abstention | 1.0 / 1.0 / 0.0 / 0.0 / 0.0 |
| repair | repair_success_rate / false_repair_rate | 1.0 / 0.0 |

真实臂（compiler）：gate 0.9348 / coverage 0.8676 / step **0.9014** / assertion 0.9706 / oracle 1.0。

**指标局限性（必须读）**：
- 数据集由场景规格手写，规则臂接近满分说明"实现符合规格"，**不等于**泛化能力；
- 真实臂低于规则臂，说明本轮 LLM 合并策略带来噪声，需在 RUN-021 重新设计合并/提示；
- `executability_rate` / `human_edit_rate` / `regression_pass_rate` / `calibration` 等在本轮为
  `NOT_MEASURED`，因为需要真实浏览器全量回放或人工评审，未用近似值填充。

## 12. 真实 E2E 闭环证据

`tests/e2e/test_run020_nl_loop.py`（真实 TeamFlow 子进程 + 真实 Chromium + 真实 SQLite）：

1. 创建需求「用户登录成功。」；
2. `POST /compile` → 候选 DRAFT → **真实回放 ×2**（`execution_status=COMPLETED`）→ `PENDING`；
3. 两条断言分别创建 Oracle（`approved_by="human:qa"`）并绑定；
4. 稳定性回放 **×3** → `conclusion=STABLE_PASS`，3 次 verdict 全 `PASSED`；
5. 人工审批 → `APPROVED`（Agent 不能自批）；
6. 正式 Run → `COMPLETED` + **`PASSED`**（由 Oracle 判定）+ 产生证据；
7. 来源血缘：`source_origin=compiler_flow`、`source_ref=nlcompile:*`、`preflight.executable=true`。

运行耗时约 18s。

第二条链路 `tests/e2e/test_run020_nl_create_loop.py`（创建项目，19s）：

1. 需求「用户可以创建项目。」→ 编译 ×2 真实回放 → PENDING；
2. 两条断言（UI 成功横幅 + `business_state` count≥1）分别审批并绑定；
3. 稳定性回放 ×3 → `STABLE_PASS`，3 次 verdict 全 `PASSED`；
4. 审批 → 正式 Run `PASSED`，证据中存在独立状态查询 `state_query:/api/state/projects`。

第三条链路 `tests/e2e/test_run020_multi_root_diagnosis.py`（5s）：双故障注入 → 真实 Run FAILED →
诊断文档 `multifault` 成簇且主因 API；再用该 Run 的**真实** 5xx/DOM 证据构造 API/LOCATOR 双假设，
裁决层输出两因并存、主因 API、无冲突。

第四条链路 `tests/e2e/test_run020_repair_loop.py`（35s，**修复全链**）：

1. 无故障编译审批 v1 → 注入 `TF-LOC-001`（提交按钮 test_id 变更）→ 正式 Run 失败（Locator 超时）；
2. 真实证据诊断 → `patch_plan` 从 **DOM 产物**提取 `create-submit-v2`（相似度 0.897，限域 0.6）；
3. PatchContract 通过 → 沙箱真实回放 **PASSED** → 人工审批 → 晋升 v2；
4. 回归验证 **PASSED**（故障仍激活）→ 回滚 v1，历史版本均保留。

四条链路合计覆盖：表单/跳转/UI 断言/业务状态断言、Oracle 绑定、稳定性门禁、故障注入、多根因裁决、
受控修复、沙箱、审批、晋升、回归、回滚。

## 13. Backend 测试结果

| 范围 | 结果 |
|---|---|
| 全量 `pytest -q` | **1303 passed / 39 skipped / 0 failed**（470s）；39 skip **全部**为 PostgreSQL 16 相关（本机 PG 未运行：`test_postgres_*`、fencing/fenced-reentry/artifact-GC-multiprocess/ops-toolkit） |
| 新增测试 | 181 项（AI Runtime 56 / 编译器 38 / 诊断 15 / 修复 39 / Benchmark 12 / API 与审计 13 / E2E 4 / 安全 7） |
| 既有回归 | 1144 项基线全部通过（诊断/编译/修复/执行/权限/前端契约零回归） |
| `ruff check` | PASS（320 files） |
| `ruff format --check` | PASS |

## 14. PostgreSQL 16 测试结果

**NOT_RUN（本地）**：本机 PostgreSQL 未运行，**39** 个 PG 相关用例全部 skip（不是通过），
包括 `test_postgres_parity/platform/workspace`（16）、fencing/fenced-reentry/audit（11）、
artifact GC 多进程（6）、ops toolkit（1）等。上一轮（本机 PG 55432 在线时）其中 23 项曾真实通过，
本轮因环境变化重新变为 skip —— 不据此宣称 PG16 通过。
CI Nightly 的 `postgres` job 使用 PG16 service container；本轮新增迁移 v15/v16 与 PG 兼容 DDL，
但**没有**本轮 PG16 实跑证据。→ 列 `NOT_RUN`，不冒充 PASS。

## 15. Frontend 测试结果

| 项 | 结果 |
|---|---|
| `vue-tsc --noEmit` | PASS（0 error） |
| `vite build` | PASS（2.59s，产物含 CompileView） |
| 新页面真实 API 接入 | PASS（无静态假数据；加载/空/错误/403 状态齐全） |
| UI Acceptance / Accessibility 自动化 | **NOT_RUN**（既有 42 项/77 项脚本未扩展到新页面） |

## 16. UI 与 Accessibility

新增页面遵循现有设计系统（card/table/badge/kv/toolbar），状态不只靠颜色（StatusBadge 含图标与文字），
表格有 `thead/th`，表单控件有 `aria-label`/label。但**未跑** axe/UI 验收脚本 → `NOT_RUN`。

## 17. Security 结果

| 项 | 结果 | 证据 |
|---|---|---|
| Prompt Injection（需求正文当指令） | PASS | `test_prompt_injection_in_requirement_does_not_change_locators` |
| 模型输出不可信（越界定位器/路由/断言丢弃） | PASS | `test_pipeline_llm_rejects_invented_locator` |
| Fake Provider 生产禁用 | PASS | `test_fake_provider_forbidden_in_production` |
| 审计 fail-closed | PASS | `test_audit_failure_is_fail_closed` |
| 审计脱敏（无 Prompt/密钥） | PASS | `test_audit_record_contains_no_prompt_text_or_key` |
| 观测接口权限（viewer 403） | PASS | `test_viewer_is_forbidden` |
| Workspace 隔离 | PASS | 编译/修复计划路由复用 `require_entity_workspace`；既有隔离测试全绿 |
| Secret 泄漏 | PASS（沿用） | `Settings.public_dict()` 遮蔽；本轮未打印任何密钥 |

## 18. CI 与 Nightly

| 项 | 结果 |
|---|---|
| PR Gate | **NOT_RUN（本轮）**：本轮提交后需推送触发；执行方式见 §22 |
| Nightly | **NOT_RUN（本轮）** |
| 新增 `Benchmark Gate` workflow | 已提交；`holdout-guard` 在 PR/push 运行；`benchmark-dispatch` 需手动触发 |
| 真实 LLM CI | **BLOCKED**：仓库未配置 `DEEPSEEK_API_KEY`（本地有，CI 无）；workflow 会写 BLOCKED 摘要 |
| Reliability Gate | **BLOCKED**：需 Actions 写权限（本机无 `gh`/令牌） |

`scripts/ci_holdout_guard.py` 本地验证：新增数据集文件 → exit 0；修改/删除 → exit 1；
base 引用缺失 → exit 2（不静默通过）。

## 19. Reliability Gate 结果

**BLOCKED**（未执行）。条件与解法见 `docs/RUN-020-RELEASE-ADMISSION.md`（9 条硬验收条件）。
本轮未标记 PASS。

## 20. 未完成事项

1. 真实 PG16 专项（本地无 PG）→ 由 CI Nightly 覆盖，本轮 NOT_RUN；
2. 误修复自动回滚（晋升后回归 FAILED → 自动 ROLLED_BACK）→ 未触发；本轮验证人工回滚链路；
3. 产品单 Run 内两个独立确认根因 → TeamFlow 故障目录不可复现（已用真实证据双假设替代，不伪造）；
4. 新页面 UI Acceptance / axe → 未跑；
5. LLM 修复臂 benchmark → 未实现（显式 NOT_IMPLEMENTED）；
6. 前端 Benchmark 对比视图接入新数据集 → 未做。

## 21. BLOCKED 项与解除方式

| 编号 | 阻塞 | 解除方式 |
|---|---|---|
| B1 | CI 真实 LLM | 仓库 Settings → Secrets → Actions 添加 `DEEPSEEK_API_KEY`，重跑 Nightly / Benchmark Gate |
| B2 | Reliability Gate | 授予 Actions 写权限的令牌，`gh workflow run reliability-gate.yml`，按 9 条硬条件验收 |
| B3 | PR 创建 | 授权后使用 `docs/RUN-020-PR-DESCRIPTION.md` 创建 PR（不自动合并） |
| B4 | PG16 本地验证 | 提供 `TG_TEST_POSTGRES_URL` 或本地 PG16 |

## 22. 已知风险

1. **LLM 增强未证明优于规则**：compiler 真实臂低于规则臂；合并策略需重新设计（RUN-021）。
2. **Benchmark 过拟合风险**：holdout 由规格手写，规则臂接近满分；需引入外部真实需求样本。
3. **诊断数据集偏合成**：真实多故障/证据冲突样本不足；macro-F1=1.0 不可外推。
4. **候选预检只覆盖登录链路**：create/list/form 的 `executable` 尚未在 E2E 验证。
5. **审计双写成本**：每次调用写 JSONL + DB；高并发下需关注 IO（本轮未压测）。
6. **SQLite 并发迁移偶发失败**：全量回归一次出现 `test_v8_migration_is_idempotent_when_reapplied_concurrently`
   失败，单独重跑 12 次均通过；CI 使用 PG16，不受影响，但本地 SQLite 并发建表仍属已知抖动。

## 23. 与"生产可用"的距离

| 维度 | 现状 | 还差什么 |
|---|---|---|
| AI 能力 | 规则基线可用；真实 LLM 可调用且受控 | 真实样本上的效果证明；提示/合并策略迭代 |
| 质量闭环 | 登录链路真实闭环通过 | 更多业务场景（创建/搜索/列表）与失败分支闭环 |
| 诊断 | 多根因裁决层可用 | 真实多故障注入与人工标注对照 |
| 修复 | 契约与计划可用 | 自动拒绝/回滚的端到端验证；修复成功率真实统计 |
| 评测 | 数据集/指标/入口/守卫完整 | 外部 holdout、人工评审率、跨模型对比 |
| 运维 | 审计/预算/权限/迁移就绪 | PG16 实跑、Reliability Gate、CI Secret |

## 24. Git 提交列表

```
cf88065 RUN-020 WP3/WP6: 真实多根因诊断 + 修复全链 E2E，并修复浏览器线程泄漏
4c1cb40 RUN-020 WP4: 修复契约支持整对象路径 + 修复 diff_allowed 下标匹配缺陷
9d0cbc4 RUN-020 WP6: 创建项目链路 E2E（UI + 业务状态断言全闭环）
57decf6 RUN-020 FINAL: 真实 E2E 闭环 + 最终报告 + 功能状态
c4b10a2 RUN-020 WP5/WP10: 统一 AI Benchmark + CI 门禁
dabe6a3 RUN-020 WP3: 多根因诊断裁决层（簇化/独立支持/冲突/弃权/主因排序）
12d0b56 RUN-020 WP2/WP4: 自然语言编译器 + 受控修复契约
b24717b RUN-020 WP1: 统一 AI Runtime（三态 Provider / 重试 / 结构化校验 / 三层预算 / 调用审计）
48cb866 RUN-020-PREPARATION: 回填文档提交的 CI 结果（PR #116 / Nightly #69）
```

提交按工作包边界组织；每个提交都包含对应代码 + 测试 + 说明。未创建 PR、未合并 main、未强推。

## 25. 后续 RUN-021 建议

1. **LLM 合并策略重做**：先规划再生成（plan-then-act），禁止追加式合并；以 step precision 为主指标；
2. **真实业务 holdout**：从历史探索轨迹与人工用例中抽取 40 条真实需求，替换/补充合成集；
3. **多故障真实注入**：API 5xx + 定位失败 + 时序延迟三类组合，验证冲突与弃权；
4. **Repair 闭环**：把 patch-plan 接入 sandbox → regression → rollback，统计真实修复率与误修复率；
5. **PG16 + Reliability Gate**：在 CI 内完成正式执行，补齐发布准入；
6. **前端评测视图**：把新 benchmark 结果接入 BenchmarkView，支持按数据集/臂对比与失败样本钻取。
