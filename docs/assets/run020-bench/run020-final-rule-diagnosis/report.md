# RUN-020 Benchmark：run020-final-rule

## 实验规格

- suite：`diagnosis`
- 数据集：`diagnosis-holdout@v3`（72 条，holdout=True）
- manifest SHA-256：`019952da23735e470140cea5d7b66e04be1b452bf0991d2c947cfa6227629f3e`
- arms：`rule`；repeats=1；budget=0.0 USD
- 开始：2026-11-28T00:48:34.320233+00:00；结束：2026-11-28T00:48:34.322597+00:00

## 结果概览

| arm | provenance | 状态 | 样本数 | 关键指标 |
|---|---|---|---|---|
| rule | RULE_PROVIDER | COMPLETED | 72 | macro_f1=1.0000；primary_accuracy=1.0000；false_pass_rate=0.0000；false_alarm_rate=0.0000；abstention_rate=0.0000；avg_cost_usd=0.0000 |

## 明细：rule（RULE_PROVIDER）

| 指标 | 值 |
|---|---|
| cases | 72 |
| macro_f1 | 1.0000 |
| primary_accuracy | 1.0000 |
| false_pass_rate | 0.0000 |
| false_alarm_rate | 0.0000 |
| abstention_rate | 0.0000 |
| calibration | NOT_MEASURED |
| evidence_attribution_accuracy | NOT_MEASURED |
| estimated_cost_usd | 0.0000 |

## 说明

- 只有 REAL_PROVIDER 臂可进入发布证据；RULE/FAKE 为基线或工程验证。
- 0 分母指标显示 NOT_MEASURED，不用 0 冒充。
- 报告不含 Ground Truth 正文，只含失败样本 ID。
