# -*- coding: utf-8 -*-
"""结算单生成：口径常量 + 场景定义 + 手算期望（全部虚构数据）。

★ 所有口径常量集中在本文件：变异测试只改 engine_rel 指向的文件，
  结算逻辑在 pkg/settlement.py 里读这些常量，所以改常量 = 真改行为。

口径（工单给了骨架，未写死处在此定死并写入 README）
----------------------------------------------------
1) 生成时间：period 的下一个月 1 日 03:00（固定偏移 +08:00，不用 Asia/Shanghai 命名时区，
   避免依赖数据库/系统的 tzdata）。generated_at 由 period 算出而非 now()，保证可复现。
2) 统计边界：截至 period 最后一天 23:59:59（含）之前「已产生」的数据。
   reward_items.earned_at <= 期末时刻；reward_adjustments.approved_at <= 期末时刻。
3) 收入池：status = 'pending' 的 reward_items（on_hold 不入单）；已 approved 的 reward_adjustments
   （含负数冲回）。已被其它结算单 settle 的奖励不再进池。
4) 上期结转 carried_in：同一收款方「期次早于本期」的最新一张结算单的结转额
   （结转额 = gross + adjustment + carried_in - payable，见下）。draft 与 confirmed 都算——
   因为 draft 也会被重跑重建，取「最新一期」保证同批数据重跑结果一致。
5) payable = gross + adjustment + carried_in。
   - 若 payable < min_payout_fen：本期不付款，payable_fen = 0，全部结转下期
     （生成 line_type = 'carry_forward' 的负数行表示「本期未付、留下期」）。
   - 否则 payable_fen = payable，结转额为 0。
   - 注意：**「payable 为负」不需要单独判**，因为起付线为正数，负数必然 < 起付线，
     会落进同一分支。早先版本写过一个 `CARRY_ON_NEGATIVE` 开关，实测发现它是死代码
     （关掉它任何断言都不变），已删除——留一个改不出差别的开关会污染变异测试。
6) withheld_tax_fen 初始 0（财务后录）；net_fen = payable_fen - withheld_tax_fen。
7) 每个收款方每期最多一张结算单（唯一约束）。
8) 重跑：draft 结算单删除重建（其占用的奖励释放回 pending），已 confirmed 的不受影响。
9) 进入结算单的奖励状态改为 settled 并记录 statement_id。
10) **调整只被使用一次**：某笔 adjustment 若已出现在「期次早于本期」的结算单明细里，
    本期不再计入（否则同一笔冲回会期期重复冲）。奖励靠 status=settled 判重，调整无状态位，
    所以用明细行引用判重。
11) 本期既无新奖励、也无新调整的收款方不生成结算单 —— 只有上期结转不构成开单理由，
    否则会期期生成空单。
"""
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------- 口径常量（变异锚点）
TZ_OFFSET_HOURS = 8                  # 固定偏移 +08:00
GEN_HOUR = 3                         # 每月 1 日 03:00 生成
MIN_PAYOUT_FEN = 10000               # 起付线：低于此值不付款、全额结转
EXCLUDE_ON_HOLD = True               # on_hold 奖励不入单
REBUILD_DRAFT_ON_RERUN = True        # 重跑时删除重建 draft（否则跳过不重建）
CARRY_IN_FROM_ANY_STATUS = True      # 上期结转取自「最新一期结算单」，不区分 draft/confirmed
TAX_INITIAL_FEN = 0                  # 税费初始值（财务后录）
MARK_REWARD_SETTLED = True           # 入单后把奖励状态改成 settled 并记 statement_id
INCLUDE_NEGATIVE_ADJUSTMENT = True   # 负数调整参与冲回
ADJUSTMENT_CONSUMED_ONCE = True      # 调整只能被一张结算单使用（用明细行引用判重）
SKIP_NO_ACTIVITY = True              # 本期无新奖励且无新调整的收款方不生成结算单
CARRY_LINE_POSITIVE_ONLY = False     # 只在结转额为正时才写 carry_forward 行（False = 非零就写）

PERIOD_TZ = timezone(timedelta(hours=TZ_OFFSET_HOURS))
MIN_PAYOUT = MIN_PAYOUT_FEN

# ---------------------------------------------------------------- 收款方（虚构）
PAYEES = [
    ("channel", "CH-001", "杭州云栖渠道服务有限公司"),
    ("channel", "CH-002", "苏州明远商务咨询有限公司"),
    ("referrer", "RF-101", "转介绍人 A（虚构）"),
    ("referrer", "RF-102", "转介绍人 B（虚构）"),
    ("channel", "CH-003", "宁波港盛企业服务有限公司"),
]

ORG_ID = "aaaaaaaa-0000-0000-0000-000000000001"


def _dt(s):
    return datetime.fromisoformat(s)


# ---------------------------------------------------------------- 奖励与调整（虚构）
# (id, payee_type, payee_id, amount_fen, status, earned_at, note)
REWARDS = [
    # CH-001：2026-10 有 5000（低于起付线 10000）→ 结转；2026-11 有 6000 → 合并付 11000
    ("RW-001", "channel", "CH-001", 5000, "pending", "2026-10-05T10:00:00+08:00",
     "10 月一笔，单笔低于起付线"),
    ("RW-002", "channel", "CH-001", 6000, "pending", "2026-11-08T10:00:00+08:00",
     "11 月一笔，与 10 月结转合并后达标"),
    # CH-002：2026-10 一次足额 15000 → 直接付；2026-11 一笔 3000 低于起付线 → 结转
    ("RW-003", "channel", "CH-002", 15000, "pending", "2026-10-12T10:00:00+08:00",
     "10 月足额，直接付款"),
    ("RW-004", "channel", "CH-002", 3000, "pending", "2026-11-20T10:00:00+08:00",
     "11 月不足起付线，结转"),
    # RF-101：2026-11 on_hold，不入单
    ("RW-005", "referrer", "RF-101", 20000, "on_hold", "2026-11-15T10:00:00+08:00",
     "on_hold，不入单"),
    # RF-102：2026-11 奖励 5000 + 负数调整 -8000 → payable -3000 → 付 0，结转 -3000
    ("RW-006", "referrer", "RF-102", 5000, "pending", "2026-11-06T10:00:00+08:00",
     "奖励 5000，但被 -8000 冲回"),
    # CH-003：2026-10 已 confirmed 的结算是另一批：这里放 12 月数据，用于「重跑不影响已确认」
    ("RW-007", "channel", "CH-003", 12000, "pending", "2026-10-18T10:00:00+08:00",
     "10 月足额，之后被 confirmed，11 月重跑不得改动它"),
    ("RW-008", "channel", "CH-003", 4000, "pending", "2026-11-25T10:00:00+08:00",
     "11 月不足起付线，结转"),
    # 2026-12 的数据：证明「期末之后产生的不进本期」
    ("RW-009", "channel", "CH-001", 30000, "pending", "2026-12-02T10:00:00+08:00",
     "12 月产生，不得进 11 月结算单"),
]

# (id, payee_type, payee_id, amount_fen, status, approved_at, note)
ADJUSTMENTS = [
    ("AJ-001", "referrer", "RF-102", -8000, "approved", "2026-11-10T10:00:00+08:00",
     "负数冲回，金额大于当期奖励"),
    ("AJ-003", "channel", "CH-002", 2000, "approved", "2026-11-05T10:00:00+08:00",
     "11 月正向补发"),
    ("AJ-004", "channel", "CH-002", -99999, "pending", "2026-11-06T10:00:00+08:00",
     "未审批，不参与"),
]

PERIODS = ["2026-10", "2026-11", "2026-12"]

# ---------------------------------------------------------------- 手算期望
# 结构：{(period, payee_id): dict(gross, adjustment, carried_in, payable, carry_out, status_hint)}
# CH-001 2026-10: gross 5000, adj 0, carried_in 0 → payable 5000 < 10000 → 付 0，结转 5000
# CH-001 2026-11: gross 6000, adj 0, carried_in 5000 → payable 11000 ≥ 10000 → 付 11000，结转 0
#   AC1 守恒：两期已付之和 0 + 11000 = 11000 = 该收款方奖励合计（5000+6000）
# CH-002 2026-10: gross 15000, adj 0, carried_in 0 → 付 15000
# CH-002 2026-11: gross 3000, adj 2000, carried_in 0 → payable 5000 < 10000 → 付 0，结转 5000
# RF-101 2026-11: on_hold 不入单 → 无结算单
# RF-102 2026-11: gross 5000, adj -8000, carried_in 0 → payable -3000 < 0 → 付 0，结转 -3000
# CH-003 2026-10: gross 12000 → 付 12000（之后 confirmed）
# CH-003 2026-11: gross 4000, adj 0, carried_in 0 → 付 0，结转 4000
EXPECT = {
    ("2026-10", "CH-001"): dict(gross=5000, adjustment=0, carried_in=0,
                                payable=0, carry_out=5000),
    ("2026-11", "CH-001"): dict(gross=6000, adjustment=0, carried_in=5000,
                                payable=11000, carry_out=0),
    ("2026-10", "CH-002"): dict(gross=15000, adjustment=0, carried_in=0,
                                payable=15000, carry_out=0),
    ("2026-11", "CH-002"): dict(gross=3000, adjustment=2000, carried_in=0,
                                payable=0, carry_out=5000),
    ("2026-11", "RF-102"): dict(gross=5000, adjustment=-8000, carried_in=0,
                                payable=0, carry_out=-3000),
    ("2026-10", "CH-003"): dict(gross=12000, adjustment=0, carried_in=0,
                                payable=12000, carry_out=0),
    ("2026-11", "CH-003"): dict(gross=4000, adjustment=0, carried_in=0,
                                payable=0, carry_out=4000),
}
EXPECT_NO_STATEMENT = {("2026-11", "RF-101")}      # on_hold，不该有结算单
EXPECT_N_STATEMENTS_2026_10 = 3                    # CH-001 / CH-002 / CH-003
EXPECT_N_STATEMENTS_2026_11 = 4                    # CH-001 / CH-002 / CH-003 / RF-102
EXPECT_TOTAL_REWARDS = sum(r[3] for r in REWARDS)  # 所有奖励金额之和（用于 AC1 守恒断言）
# AC1 守恒断言：CH-001 两期「已付金额」之和 == 该收款方奖励合计
EXPECT_AC1_TWO_PERIODS = {"CH-001": {"periods": ("2026-10", "2026-11"),
                                    "payable_sum": 11000,
                                    "reward_total": 11000}}

# ---------------------------------------------------------------- rule_kit 契约
CASES = [{"case_id": "%s|%s" % (p, pid), "period": p, "payee_id": pid,
          "payee_type": pt, "payee_name": nm,
          "exp": EXPECT[(p, pid)]}
         for (pt, pid, nm) in PAYEES
         for p in PERIODS if (p, pid) in EXPECT]

CATS = [
    ("C01", "低于起付线：全额结转到下期"),
    ("C02", "跨两期合并后达标：两期金额之和等于奖励合计"),
    ("C03", "负调整大于当期奖励：本期付 0、差额结转（负结转）"),
    ("C04", "on_hold 奖励不入单"),
    ("C05", "重跑幂等：draft 重建后数量与金额不变，confirmed 不受影响"),
    ("C06", "同一笔奖励只出现在一张结算单里"),
    ("C07", "期末之后产生的奖励不进本期"),
]

CAT_MAP = {
    ("2026-10", "CH-001"): ["C01"],
    ("2026-11", "CH-001"): ["C02"],
    ("2026-10", "CH-002"): ["C02"],
    ("2026-11", "CH-002"): ["C01"],
    ("2026-11", "RF-102"): ["C03"],
    ("2026-10", "CH-003"): ["C05"],
    ("2026-11", "CH-003"): ["C01", "C05"],
}
for _c in CASES:
    _c["cats"] = CAT_MAP.get((_c["period"], _c["payee_id"]), ["C07"])

COLS = ["case_id", "period", "payee_type", "payee_id", "payee_name",
        "gross_fen", "adjustment_fen", "carried_in_fen", "expected_payable_fen",
        "expected_carry_out_fen", "expected_has_statement"]


def case_id(c):
    return c["case_id"]


def cats_of(c):
    return c["cats"]


def row_of(c):
    e = c["exp"]
    return {
        "case_id": c["case_id"], "period": c["period"],
        "payee_type": c["payee_type"], "payee_id": c["payee_id"],
        "payee_name": c["payee_name"],
        "gross_fen": e["gross"], "adjustment_fen": e["adjustment"],
        "carried_in_fen": e["carried_in"],
        "expected_payable_fen": e["payable"],
        "expected_carry_out_fen": e["carry_out"],
        "expected_has_statement": "true",
    }


def period_bounds(period):
    """返回 (期初, 期末, generated_at)，全部带 +08:00 固定偏移。期末 = 最后一天 23:59:59。"""
    y, m = int(period[:4]), int(period[5:7])
    start = datetime(y, m, 1, 0, 0, 0, tzinfo=PERIOD_TZ)
    if m == 12:
        nxt = datetime(y + 1, 1, 1, 0, 0, 0, tzinfo=PERIOD_TZ)
    else:
        nxt = datetime(y, m + 1, 1, 0, 0, 0, tzinfo=PERIOD_TZ)
    end = nxt - timedelta(seconds=1)
    generated_at = nxt + timedelta(hours=GEN_HOUR)
    return start, end, generated_at
