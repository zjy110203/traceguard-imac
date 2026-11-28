# RUN-020 Benchmark：run020-final-rule

## 实验规格

- suite：`repair`
- 数据集：`repair-holdout@v1`（24 条，holdout=True）
- manifest SHA-256：`3d4e5b091d146fb1aadde7ff7ae2b9842a2fa7c2addeb88eabff538b7a0364f6`
- arms：`rule`；repeats=1；budget=0.0 USD
- 开始：2026-11-28T00:48:34.364550+00:00；结束：2026-11-28T00:48:34.365597+00:00

## 结果概览

| arm | provenance | 状态 | 样本数 | 关键指标 |
|---|---|---|---|---|
| rule | RULE_PROVIDER | COMPLETED | 24 | repair_success_rate=1.0000；false_repair_rate=0.0000；avg_cost_usd=NOT_MEASURED |

## 明细：rule（RULE_PROVIDER）

| 指标 | 值 |
|---|---|
| cases | 24 |
| repair_success_rate | 1.0000 |
| false_repair_rate | 0.0000 |
| regression_pass_rate | NOT_MEASURED |
| rollback_rate | NOT_MEASURED |
| human_acceptance_rate | NOT_MEASURED |
| stability | NOT_MEASURED |

## 说明

- 只有 REAL_PROVIDER 臂可进入发布证据；RULE/FAKE 为基线或工程验证。
- 0 分母指标显示 NOT_MEASURED，不用 0 冒充。
- 报告不含 Ground Truth 正文，只含失败样本 ID。
