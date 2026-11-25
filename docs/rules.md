# 结算口径（工单未写死处在此定死）

## 生成时点

每月 1 日 03:00（固定偏移 `+08:00`）生成**上一自然月**的结算单。
`generated_at` 由 `period` 算出而不是取 `now()`：period=2026-10 → 2026-11-01 03:00+08:00。
这样做的好处是同一批数据重跑产出完全一致，便于比对与复核。

（时区用固定偏移而非 `AT TIME ZONE 'Asia/Shanghai'`：后者依赖 tzdata，
嵌入式 PostgreSQL 不带头该数据会报 `time zone not recognized`；
Asia/Shanghai 自 1991 年起无夏令时，固定 +08:00 等价。）

## 统计边界

- `reward_items.earned_at <= 期末时刻`（期末 = 最后一天 23:59:59）；
- `reward_adjustments.approved_at <= 期末时刻` 且 `status = 'approved'`。

## 收入池

- 只有 `status = 'pending'` 的奖励入单；`on_hold` 不入；已被别的结算单 settle 的也不再入；
- 调整允许为负（负数冲回），只有 `approved` 的参与；
- **同一笔调整只被一张结算单使用**：若它已出现在「期次早于本期」的结算单明细里，
  本期不再计入。奖励靠 `status = settled` 判重，调整没有状态位，所以用明细行引用判重。

## 上期结转

`carried_in_fen` = 同一收款方「期次早于本期」的**最新一张**结算单的结转额。
结转额 = `gross + adjustment + carried_in - payable`（正负都可能）。
取最新一期而不区分 draft/confirmed，是为了让「同批数据重跑」结果一致。

## 付款判定

`payable = gross + adjustment + carried_in`：

- `payable < 10000`（起付线）**或** `payable < 0` → 本期不付款，`payable_fen = 0`，全额结转，并生成一条 `line_type = carry_forward` 的明细行记录结转额；
- 否则照付，结转额为 0。

税费 `withheld_tax_fen` 初始 0（由财务后录），`net_fen = payable_fen - withheld_tax_fen`。

## 开单条件

本期既没有新奖励、也没有新调整的收款方**不生成结算单** —— 只有上期结转不构成开单理由，
否则会期期生成金额为 0 的空单。

## 重跑语义

同一 `period` 重跑（`--period 2026-11`）：

1. 该期 `status = 'draft'` 的结算单**删除重建**；删除时把它占用的奖励释放回 `pending`
   （否则奖励会被永久吃掉 —— 这是最容易漏的一步）；
2. `status = 'confirmed'` 的结算单一律不碰：既不删、也不改金额、明细行保留；
3. 因此「重跑两次金额不变」在 draft 上成立，confirmed 则是「完全不受影响」。

## 唯一性

`settlement_statements` 上有 `(payee_type, payee_id, period)` 唯一约束，
数据库层面保证每个收款方每期最多一张结算单。
