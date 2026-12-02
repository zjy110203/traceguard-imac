# RUN-021 Benchmark 报告：Compiler Plan-then-Act 对照实验

> 实验 ID：`run021-compiler-plan-vs-real`；证据：
> `docs/assets/run021-bench/run021-compiler-plan-vs-real-compiler/{result.json,report.md}`。
> 口径：冻结 Holdout、逐样本、同口径、真实 Provider；不删困难样本、不改 Ground Truth。

## 1. 实验规格

| 项 | 值 |
|---|---|
| Suite | compiler |
| 数据集 | `compiler-holdout@v1`，46 条，holdout=true，8 场景 + 6 条改写难例 |
| manifest SHA-256 | `4c9d3facf5b1ea4c933090ddfa4462d62ebe4691dc35aa7adeab263c91aa8e74` |
| arms | `rule`（确定性基线）/ `real`（RUN-020 直接生成）/ `plan`（RUN-021 Plan-then-Act） |
| repeats | 1 |
| seed | 20261128 |
| budget | 0.5 USD |
| Provider | 本地真实 DeepSeek（`REAL_PROVIDER`，密钥不写入任何报告或代码） |
| 命令 | `set -a && source .env && set +a && .venv/bin/python scripts/run020_benchmark.py --suite compiler --arms rule,real,plan --budget-usd 0.5 --experiment-id run021-compiler-plan-vs-real --out docs/assets/run021-bench` |
| 退出码 | 0 |

## 2. 核心结果（46/46 样本，无分母裁剪）

| arm | provenance | step_accuracy | assertion_accuracy | gate_accuracy | requirement_coverage | oracle_validity | 失败样本 | 估算成本 |
|---|---|---|---|---|---|---|---|---|
| rule | RULE_PROVIDER | **0.9294** | 0.9853 | 0.9348 | 0.8676 | 1.0 | 7 | $0 |
| real（直接生成） | REAL_PROVIDER | 0.9011 | 0.9853 | 0.9348 | 0.8676 | 1.0 | 9 | $0.004699 |
| **plan（本轮）** | REAL_PROVIDER | **0.9294** | 0.9853 | 0.9348 | 0.8676 | 1.0 | 7 | $0.005472 |

## 3. 分层指标（step_accuracy by difficulty）

| arm | easy | medium | hard |
|---|---|---|---|
| rule | 1.0 | 1.0 | 0.8286 |
| real | 1.0 | 0.9125 | 0.8286 |
| plan | 1.0 | **1.0** | 0.8286 |

- plan 臂在 medium 难例上从 0.9125 恢复到 1.0；
- hard 难例三臂同为 0.8286（6 条改写难例仍有 4 条受限于关键词/画像映射），
  **未伪造提升**。

## 4. 结论（如实）

1. RUN-021 Plan-then-Act 在核心生成质量上**达到规则基线**（step 0.9294 = 0.9294），
   高于本轮同环境 real 直接生成臂 0.9011（+0.0283）；达到任务"达到或超过规则基线"目标的下界。
2. plan 臂 assertion / gate / coverage / oracle_validity 与规则基线一致；成本 $0.005472（46 次调用），
   高于 real 臂（规划 prompt 更长）。**没有证据声称 plan 在 hard 难例上超过基线**。
3. 失败样本仍为 7（与规则臂相同：`cmp-hard-01`~`04`、`cmp-authz-02`~`04` 的 gate/step 组合）。
4. 置信区间/样本量限制：46 条为冻结小样本，step_accuracy 差异分辨率有限（单条约 0.0217），
   本轮只报告点估计；不宣称统计显著性。
5. 数据隔离：实验使用 RUN-020 冻结 manifest，未修改 `cases.jsonl` / Ground Truth；
   未使用训练样本替代 Holdout；失败样本未从分母剔除。
6. 可复现：同一 `.env` 密钥与 seed 重跑同一命令可复现三臂结果（真实模型存在少量采样抖动）。

## 5. 与 RUN-020 对照

RUN-020 报告：`run020-real-compiler-v3-compiler/result.json`，real 臂 step 0.9014、assertion 0.9706。
本轮同环境 real 臂 step 0.9011、assertion 0.9853；plan 臂 step 0.9294、assertion 0.9853。
两轮 real 臂 step 基本一致（0.9014 vs 0.9011），说明 RUN-020 的"LLM 低于规则"结论可复现，
本轮提升来自生成策略而非评分口径变化。
