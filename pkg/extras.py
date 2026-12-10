# -*- coding: utf-8 -*-
"""本单特有产物：结算口径说明、结算单快照 CSV（由真库导出）、表结构映射。

结算单快照由 pkg/settlement 真跑一遍后从数据库读出来落盘，是「跑过」的物证之一。
"""
import csv
import os
from datetime import timedelta, timezone

import engine as E

# ★ 2026-12-10 修（真缺陷，Ubuntu 侧实测抓出）：generated_at 是 timestamptz，
#   psycopg2 按**会话时区**返回带偏移的 datetime —— Windows 内嵌 PG 给 +00:00、
#   Linux docker(PG 默认 UTC) 给 +00:00，而 pgserver 在 Linux 上给 +08:00。
#   同一时刻三种写法 → 这份 CSV 进了 SHA256SUMS，换个环境重跑 gen 就 FAILED。
#   修法：序列化前统一 astimezone 到固定 +08:00（不依赖系统 tzdata），
#   让字节只由代码决定，与连哪个库无关。
_TZ8 = timezone(timedelta(hours=8))


def _iso8(dt):
    """把 timestamptz 统一成 +08:00 的 ISO 8601 字符串（naive 按 +08:00 解释）。"""
    if dt is None:
        return ""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_TZ8).isoformat()
    return dt.astimezone(_TZ8).isoformat()


RULES = "docs/rules.md"
SNAPSHOT = "data/statements_snapshot.csv"
LAYOUT = "docs/table_mapping.md"


def _rules_md():
    L = ["# 结算口径（工单未写死处在此定死）", "",
         "## 生成时点", "",
         "每月 1 日 03:00（固定偏移 `+08:00`）生成**上一自然月**的结算单。",
         "`generated_at` 由 `period` 算出而不是取 `now()`：period=2026-10 → 2026-11-01 03:00+08:00。",
         "这样做的好处是同一批数据重跑产出完全一致，便于比对与复核。", "",
         "（时区用固定偏移而非 `AT TIME ZONE 'Asia/Shanghai'`：后者依赖 tzdata，",
         "嵌入式 PostgreSQL 不带头该数据会报 `time zone not recognized`；",
         "Asia/Shanghai 自 1991 年起无夏令时，固定 +08:00 等价。）", "",
         "## 统计边界", "",
         "- `reward_items.earned_at <= 期末时刻`（期末 = 最后一天 23:59:59）；",
         "- `reward_adjustments.approved_at <= 期末时刻` 且 `status = 'approved'`。", "",
         "## 收入池", "",
         "- 只有 `status = 'pending'` 的奖励入单；`on_hold` 不入；已被别的结算单 settle 的也不再入；",
         "- 调整允许为负（负数冲回），只有 `approved` 的参与；",
         "- **同一笔调整只被一张结算单使用**：若它已出现在「期次早于本期」的结算单明细里，",
         "  本期不再计入。奖励靠 `status = settled` 判重，调整没有状态位，所以用明细行引用判重。", "",
         "## 上期结转", "",
         "`carried_in_fen` = 同一收款方「期次早于本期」的**最新一张**结算单的结转额。",
         "结转额 = `gross + adjustment + carried_in - payable`（正负都可能）。",
         "取最新一期而不区分 draft/confirmed，是为了让「同批数据重跑」结果一致。", "",
         "## 付款判定", "",
         "`payable = gross + adjustment + carried_in`：", "",
         "- `payable < %d`（起付线）**或** `payable < 0` → 本期不付款，`payable_fen = 0`，"
         "全额结转，并生成一条 `line_type = carry_forward` 的明细行记录结转额；" % E.MIN_PAYOUT_FEN,
         "- 否则照付，结转额为 0。", "",
         "税费 `withheld_tax_fen` 初始 0（由财务后录），`net_fen = payable_fen - withheld_tax_fen`。", "",
         "## 开单条件", "",
         "本期既没有新奖励、也没有新调整的收款方**不生成结算单** —— 只有上期结转不构成开单理由，",
         "否则会期期生成金额为 0 的空单。", "",
         "## 重跑语义", "",
         "同一 `period` 重跑（`--period 2026-11`）：", "",
         "1. 该期 `status = 'draft'` 的结算单**删除重建**；删除时把它占用的奖励释放回 `pending`",
         "   （否则奖励会被永久吃掉 —— 这是最容易漏的一步）；",
         "2. `status = 'confirmed'` 的结算单一律不碰：既不删、也不改金额、明细行保留；",
         "3. 因此「重跑两次金额不变」在 draft 上成立，confirmed 则是「完全不受影响」。", "",
         "## 唯一性", "",
         "`settlement_statements` 上有 `(payee_type, payee_id, period)` 唯一约束，",
         "数据库层面保证每个收款方每期最多一张结算单。", ""]
    return "\n".join(L)


def _layout_md():
    L = ["# 表结构映射（与 S3-SOP / 结算上游的对接点）", "",
         "本单【依赖】写「无」，但实际数据来源会来自渠道与转介绍业务，因此把字段映射写清。", "",
         "## reward_items（奖励明细）", "",
         "| 列 | 类型 | 说明 |", "| --- | --- | --- |",
         "| `id` | UUID | 主键 |",
         "| `payee_type` | varchar(16) | 收款方类型：`channel`（渠道方）/ `referrer`（转介绍人） |",
         "| `payee_id` | varchar(32) | 收款方业务编号 |",
         "| `reward_no` | varchar(32) | 奖励单号，唯一 |",
         "| `amount_fen` | bigint | 奖励金额（分），恒为正 |",
         "| `status` | varchar(16) | `pending` / `on_hold` / `settled` |",
         "| `earned_at` | timestamptz | 奖励产生时刻（据此判断是否进本期） |",
         "| `settled_statement_id` | UUID | 被哪张结算单结算（`status=settled` 时非空） |",
         "| 其余 | | `org_id` / `site_id` / `created_at` / `created_by` / `updated_at` / `deleted_at` |",
         "", "## reward_adjustments（奖励调整）", "",
         "| 列 | 类型 | 说明 |", "| --- | --- | --- |",
         "| `adjust_no` | varchar(32) | 调整单号，唯一 |",
         "| `amount_fen` | bigint | 调整金额（分），**可为负**（负数冲回） |",
         "| `status` | varchar(16) | `pending` / `approved` |",
         "| `approved_at` | timestamptz | 审批通过时刻（只有 approved 且有该时刻的才参与） |",
         "", "## settlement_statements（结算单）", "",
         "列清单与工单原文逐字一致：`payee_type` / `payee_id` / `period` / `gross_fen` /",
         "`adjustment_fen` / `carried_in_fen` / `payable_fen` / `withheld_tax_fen` / `net_fen` /",
         "`status` / `generated_at`，另加公共字段。", "",
         "`status`：`draft`（任务生成）→ `confirmed`（财务确认，重跑不动）。", "",
         "## settlement_lines（结算单明细）", "",
         "`line_type` 三值：", "",
         "- `reward`：source_id = `reward_no`，金额为正；",
         "- `adjustment`：source_id = `adjust_no`，金额可正可负；",
         "- `carry_forward`：source_id = `CARRY-<period>`，金额为本期结转额（可负）。", "",
         "## 对接点", "",
         "- 上游把奖励写入 `reward_items`（`status=pending`），把审批通过的调整写入",
         "  `reward_adjustments`（`status=approved` + `approved_at`）；",
         "- 本任务只读这两张表，不改它们的状态（除了把入单奖励置 `settled`）；",
         "- 下游读 `settlement_statements` / `settlement_lines` 出账与对账。", ""]
    return "\n".join(L)


def write_extras(docs_dir):
    root = os.path.dirname(os.path.abspath(docs_dir))
    out = []
    for rel, body in ((RULES, _rules_md()), (LAYOUT, _layout_md())):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(body if body.endswith("\n") else body + "\n")
        out.append(p)

    # 快照：真跑一遍再落盘（这是「跑过」的物证）
    import db
    import settlement as S
    eng, _how = db.engine()
    db.init_schema(eng)
    db.load_fixtures(eng)
    for p in E.PERIODS:
        S.generate(eng, p)
    rows = []
    for s in db.statements(eng):
        carry_out = (s["gross_fen"] + s["adjustment_fen"] + s["carried_in_fen"]
                     - s["payable_fen"])
        rows.append([s["period"], s["payee_type"], s["payee_id"], s["gross_fen"],
                     s["adjustment_fen"], s["carried_in_fen"], s["payable_fen"],
                     s["withheld_tax_fen"], s["net_fen"], carry_out,
                     s["status"], _iso8(s["generated_at"])])
    p = os.path.join(root, SNAPSHOT)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["period", "payee_type", "payee_id", "gross_fen", "adjustment_fen",
                    "carried_in_fen", "payable_fen", "withheld_tax_fen", "net_fen",
                    "carry_out_fen", "status", "generated_at"])
        w.writerows(rows)
    out.append(p)
    return out
