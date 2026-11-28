# RUN-020 Benchmark：run020-real-compiler-v3

## 实验规格

- suite：`compiler`
- 数据集：`compiler-holdout@v1`（46 条，holdout=True）
- manifest SHA-256：`4c9d3facf5b1ea4c933090ddfa4462d62ebe4691dc35aa7adeab263c91aa8e74`
- arms：`rule, real`；repeats=1；budget=0.2 USD
- 开始：2026-11-28T00:55:36.324658+00:00；结束：2026-11-28T00:58:55.302097+00:00

## 结果概览

| arm | provenance | 状态 | 样本数 | 关键指标 |
|---|---|---|---|---|
| rule | RULE_PROVIDER | COMPLETED | 46 | gate_accuracy=0.9348；requirement_coverage=0.8676；step_accuracy=0.9294；assertion_accuracy=0.9853；oracle_validity=1.0000；avg_cost_usd=NOT_MEASURED |
| real | REAL_PROVIDER | COMPLETED | 46 | gate_accuracy=0.9348；requirement_coverage=0.8676；step_accuracy=0.9014；assertion_accuracy=0.9706；oracle_validity=1.0000；avg_cost_usd=NOT_MEASURED |

## 明细：rule（RULE_PROVIDER）

| 指标 | 值 |
|---|---|
| cases | 46 |
| gate_accuracy | 0.9348 |
| requirement_coverage | 0.8676 |
| step_accuracy | 0.9294 |
| assertion_accuracy | 0.9853 |
| oracle_validity | 1.0000 |
| executability_rate | NOT_MEASURED |
| human_edit_rate | NOT_MEASURED |
| failure_count | 7 |
| errors | 0 |

按难度分层：
- easy: 1.0000
- hard: 0.8286
- medium: 1.0000

失败样本（前 10）：
- `{'case_id': 'cmp-hard-01', 'kind': 'STEP_MISMATCH', 'score': 0.4}`
- `{'case_id': 'cmp-hard-02', 'kind': 'GATE_MISMATCH', 'expected_blocking': False, 'predicted_blocking': True, 'predicted_codes': ['MISSING_EXPECTED_RESULT']}`
- `{'case_id': 'cmp-hard-02', 'kind': 'STEP_MISMATCH', 'score': 0.4}`
- `{'case_id': 'cmp-hard-03', 'kind': 'GATE_MISMATCH', 'expected_blocking': False, 'predicted_blocking': True, 'predicted_codes': ['MISSING_EXPECTED_RESULT']}`
- `{'case_id': 'cmp-hard-03', 'kind': 'STEP_MISMATCH', 'score': 0.4}`
- `{'case_id': 'cmp-hard-04', 'kind': 'GATE_MISMATCH', 'expected_blocking': False, 'predicted_blocking': True, 'predicted_codes': ['MISSING_EXPECTED_RESULT']}`
- `{'case_id': 'cmp-hard-04', 'kind': 'STEP_MISMATCH', 'score': 0.4}`

## 明细：real（REAL_PROVIDER）

| 指标 | 值 |
|---|---|
| cases | 46 |
| gate_accuracy | 0.9348 |
| requirement_coverage | 0.8676 |
| step_accuracy | 0.9014 |
| assertion_accuracy | 0.9706 |
| oracle_validity | 1.0000 |
| executability_rate | NOT_MEASURED |
| human_edit_rate | NOT_MEASURED |
| failure_count | 8 |
| errors | 0 |

按难度分层：
- easy: 0.9312
- hard: 0.8167
- medium: 0.9848

失败样本（前 10）：
- `{'case_id': 'cmp-login-ok-02', 'kind': 'STEP_MISMATCH', 'score': 0.7143}`
- `{'case_id': 'cmp-hard-01', 'kind': 'STEP_MISMATCH', 'score': 0.4}`
- `{'case_id': 'cmp-hard-02', 'kind': 'GATE_MISMATCH', 'expected_blocking': False, 'predicted_blocking': True, 'predicted_codes': ['MISSING_EXPECTED_RESULT']}`
- `{'case_id': 'cmp-hard-02', 'kind': 'STEP_MISMATCH', 'score': 0.4}`
- `{'case_id': 'cmp-hard-03', 'kind': 'GATE_MISMATCH', 'expected_blocking': False, 'predicted_blocking': True, 'predicted_codes': ['MISSING_EXPECTED_RESULT']}`
- `{'case_id': 'cmp-hard-03', 'kind': 'STEP_MISMATCH', 'score': 0.4}`
- `{'case_id': 'cmp-hard-04', 'kind': 'GATE_MISMATCH', 'expected_blocking': False, 'predicted_blocking': True, 'predicted_codes': ['MISSING_EXPECTED_RESULT']}`
- `{'case_id': 'cmp-hard-04', 'kind': 'STEP_MISMATCH', 'score': 0.4}`

## 说明

- 只有 REAL_PROVIDER 臂可进入发布证据；RULE/FAKE 为基线或工程验证。
- 0 分母指标显示 NOT_MEASURED，不用 0 冒充。
- 报告不含 Ground Truth 正文，只含失败样本 ID。
