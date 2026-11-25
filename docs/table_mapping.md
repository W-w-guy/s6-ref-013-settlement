# 表结构映射（与 S3-SOP / 结算上游的对接点）

本单【依赖】写「无」，但实际数据来源会来自渠道与转介绍业务，因此把字段映射写清。

## reward_items（奖励明细）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `payee_type` | varchar(16) | 收款方类型：`channel`（渠道方）/ `referrer`（转介绍人） |
| `payee_id` | varchar(32) | 收款方业务编号 |
| `reward_no` | varchar(32) | 奖励单号，唯一 |
| `amount_fen` | bigint | 奖励金额（分），恒为正 |
| `status` | varchar(16) | `pending` / `on_hold` / `settled` |
| `earned_at` | timestamptz | 奖励产生时刻（据此判断是否进本期） |
| `settled_statement_id` | UUID | 被哪张结算单结算（`status=settled` 时非空） |
| 其余 | | `org_id` / `site_id` / `created_at` / `created_by` / `updated_at` / `deleted_at` |

## reward_adjustments（奖励调整）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `adjust_no` | varchar(32) | 调整单号，唯一 |
| `amount_fen` | bigint | 调整金额（分），**可为负**（负数冲回） |
| `status` | varchar(16) | `pending` / `approved` |
| `approved_at` | timestamptz | 审批通过时刻（只有 approved 且有该时刻的才参与） |

## settlement_statements（结算单）

列清单与工单原文逐字一致：`payee_type` / `payee_id` / `period` / `gross_fen` /
`adjustment_fen` / `carried_in_fen` / `payable_fen` / `withheld_tax_fen` / `net_fen` /
`status` / `generated_at`，另加公共字段。

`status`：`draft`（任务生成）→ `confirmed`（财务确认，重跑不动）。

## settlement_lines（结算单明细）

`line_type` 三值：

- `reward`：source_id = `reward_no`，金额为正；
- `adjustment`：source_id = `adjust_no`，金额可正可负；
- `carry_forward`：source_id = `CARRY-<period>`，金额为本期结转额（可负）。

## 对接点

- 上游把奖励写入 `reward_items`（`status=pending`），把审批通过的调整写入
  `reward_adjustments`（`status=approved` + `approved_at`）；
- 本任务只读这两张表，不改它们的状态（除了把入单奖励置 `settled`）；
- 下游读 `settlement_statements` / `settlement_lines` 出账与对账。
