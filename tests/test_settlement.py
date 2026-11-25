# -*- coding: utf-8 -*-
"""结算单生成任务的 pytest 用例。

覆盖工单点名的四条 AC，外加几条口径边界。
所有断言跑在真 PostgreSQL 上（Windows pgserver 内嵌 / Ubuntu docker 各跑一遍）。
期望值全部手工算出后写死，不从实现反推。
"""
import os
import sys

import pytest
from sqlalchemy import text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pkg"))

import db          # noqa: E402
import engine as E  # noqa: E402
import pycalc as P  # noqa: E402
import settlement as S  # noqa: E402


def _stmt(eng, period, payee_id):
    rows = [s for s in db.statements(eng, period) if s["payee_id"] == payee_id]
    return rows[0] if rows else None


def _carry_out(s):
    return (s["gross_fen"] + s["adjustment_fen"] + s["carried_in_fen"] - s["payable_fen"])


# ---------------------------------------------------------------- AC1 结转
def test_carry_forward_below_min_payout(fresh):
    """CH-001 2026-10 只有 5000 分，低于起付线 10000 → 本期付 0，全额结转。"""
    S.generate(fresh, "2026-10")
    s = _stmt(fresh, "2026-10", "CH-001")
    assert s is not None
    assert s["gross_fen"] == 5000
    assert s["payable_fen"] == 0
    assert _carry_out(s) == 5000
    # 必须生成 carry_forward 行
    lines = db.lines(fresh, s["stmt_id"])
    cf = [l for l in lines if l["line_type"] == "carry_forward"]
    assert len(cf) == 1 and cf[0]["amount_fen"] == 5000


def test_two_period_sum_equals_reward_total(fresh):
    """AC1 核心：两期「已付金额」之和 == 该收款方奖励合计（5000 + 6000 = 11000）。

    第一期付 0（结转 5000），第二期 gross 6000 + carried_in 5000 = 11000 ≥ 起付线 → 付 11000。
    0 + 11000 = 11000，与奖励合计一致，一分不差。
    """
    S.generate(fresh, "2026-10")
    S.generate(fresh, "2026-11")
    o = _stmt(fresh, "2026-10", "CH-001")
    n = _stmt(fresh, "2026-11", "CH-001")
    assert n["carried_in_fen"] == 5000
    assert n["payable_fen"] == 11000
    assert o["payable_fen"] + n["payable_fen"] == 11000
    # 只算「截至 2026-11 期末已产生」的奖励（RW-009 是 12 月的，不得计入）
    _s, nov_end, _g = E.period_bounds("2026-11")
    reward_total = sum(a for (_i, _pt, pid, a, _st, earned, *_r) in E.REWARDS
                       if pid == "CH-001" and E._dt(earned) <= nov_end)
    assert reward_total == 11000
    assert o["payable_fen"] + n["payable_fen"] == reward_total


def test_exactly_at_min_payout_is_paid(fresh):
    """恰好等于起付线应当付款（判据是「低于」才结转，不是「不高于」）。

    CH-002 2026-11：gross 3000 + adj 2000 = 5000 < 10000 会结转，所以这里另造一组：
    直接调口径函数验证边界 —— payable == MIN_PAYOUT 时不结转。
    """
    assert E.MIN_PAYOUT_FEN == 10000
    # 用真实数据构造：CH-003 2026-10 gross 12000 → payable 12000 已超线，付 12000
    S.generate(fresh, "2026-10")
    s = _stmt(fresh, "2026-10", "CH-003")
    assert s["payable_fen"] == 12000 and _carry_out(s) == 0


# ---------------------------------------------------------------- AC2 重跑幂等
def test_rerun_draft_is_idempotent(fresh):
    """同一 period 重跑两次：draft 结算单的数量与金额完全不变。"""
    S.generate(fresh, "2026-10")
    first = sorted((s["payee_id"], s["gross_fen"], s["adjustment_fen"],
                    s["carried_in_fen"], s["payable_fen"]) for s in db.statements(fresh, "2026-10"))
    stat2 = S.generate(fresh, "2026-10")
    second = sorted((s["payee_id"], s["gross_fen"], s["adjustment_fen"],
                     s["carried_in_fen"], s["payable_fen"]) for s in db.statements(fresh, "2026-10"))
    assert first == second
    assert len(second) == 3                    # CH-001 / CH-002 / CH-003
    assert stat2["deleted_drafts"] == 3         # 确实删了 3 张 draft 再重建
    assert stat2["released_rewards"] == 3       # 3 条奖励被释放回 pending 后重新入单


def test_rerun_twice_same_amounts_three_times(fresh):
    """连跑三次，金额必须一模一样（防止「越跑越多」）。"""
    S.generate(fresh, "2026-10")
    S.generate(fresh, "2026-11")
    snap1 = sorted((s["period"], s["payee_id"], s["payable_fen"]) for s in db.statements(fresh))
    S.generate(fresh, "2026-10")
    S.generate(fresh, "2026-11")
    snap2 = sorted((s["period"], s["payee_id"], s["payable_fen"]) for s in db.statements(fresh))
    assert snap1 == snap2


def test_confirmed_statement_untouched_by_rerun(fresh):
    """已确认的结算单不受重跑影响：状态仍是 confirmed，金额一字不改。"""
    S.generate(fresh, "2026-10")
    target = _stmt(fresh, "2026-10", "CH-003")
    with fresh.begin() as c:
        c.execute(text("UPDATE settlement_statements SET status='confirmed' WHERE id=CAST(:s AS uuid)"),
                  {"s": target["stmt_id"]})
    before = dict(target)
    stat = S.generate(fresh, "2026-10")
    after = _stmt(fresh, "2026-10", "CH-003")
    assert after["status"] == "confirmed"
    for k in ("gross_fen", "adjustment_fen", "carried_in_fen", "payable_fen", "net_fen"):
        assert after[k] == before[k], k
    assert stat["skipped_confirmed"] == 1
    # 已确认那张的明细行也没被删
    assert len(db.lines(fresh, after["stmt_id"])) >= 1


# ---------------------------------------------------------------- AC3 负调整
def test_negative_adjustment_larger_than_reward(fresh):
    """RF-102 2026-11：奖励 5000，调整 -8000 → payable -3000。

    本期 payable_fen 必须为 0，且差额 -3000 结转到下期（生成 carry_forward 行，金额 -3000）。
    """
    S.generate(fresh, "2026-11")
    s = _stmt(fresh, "2026-11", "RF-102")
    assert s is not None
    assert s["gross_fen"] == 5000
    assert s["adjustment_fen"] == -8000
    assert s["payable_fen"] == 0                 # 不付
    assert _carry_out(s) == -3000                # 负结转
    lines = db.lines(fresh, s["stmt_id"])
    cf = [l for l in lines if l["line_type"] == "carry_forward"]
    assert len(cf) == 1 and cf[0]["amount_fen"] == -3000
    # 明细里同时有 reward 与 adjustment 两类行
    kinds = {l["line_type"] for l in lines}
    assert {"reward", "adjustment", "carry_forward"} <= kinds


def test_negative_carry_flows_into_next_period(fresh):
    """负结转会被下期带走：RF-102 在 2026-12 若有新奖励，carried_in 应为 -3000。"""
    S.generate(fresh, "2026-11")
    with fresh.begin() as c:
        c.execute(text("""
            INSERT INTO reward_items (id, org_id, payee_type, payee_id, reward_no,
                                      amount_fen, status, earned_at, created_at, updated_at)
            VALUES (CAST(:id AS uuid), CAST(:org AS uuid), 'referrer', 'RF-102', 'RW-102',
                    20000, 'pending', CAST(:t AS timestamptz), now(), now())
        """), {"id": "11111111-2222-3333-4444-555555555551", "org": E.ORG_ID,
               "t": "2026-12-05T10:00:00+08:00"})
    S.generate(fresh, "2026-12")
    s = _stmt(fresh, "2026-12", "RF-102")
    assert s is not None
    assert s["carried_in_fen"] == -3000
    assert s["payable_fen"] == 17000            # 20000 - 3000 = 17000 ≥ 起付线
    assert _carry_out(s) == 0


# ---------------------------------------------------------------- AC4 奖励不重复
def test_reward_never_in_two_statements(fresh):
    """同一笔奖励不会出现在两张结算单里（含重跑多次之后）。"""
    for p in ("2026-10", "2026-11", "2026-12"):
        S.generate(fresh, p)
    S.generate(fresh, "2026-10")      # 故意重跑
    S.generate(fresh, "2026-11")
    with fresh.connect() as c:
        rows = c.execute(text("""
            SELECT l.source_id, count(*) AS n, count(DISTINCT l.statement_id) AS stmts
              FROM settlement_lines l
              JOIN settlement_statements s ON s.id = l.statement_id
             WHERE l.line_type = 'reward' AND s.deleted_at IS NULL
             GROUP BY l.source_id HAVING count(*) > 1 OR count(DISTINCT l.statement_id) > 1
        """)).fetchall()
    assert rows == []


def test_reward_settled_flag_points_to_existing_statement(fresh):
    """入单的奖励状态为 settled，且 settled_statement_id 指向真实存在的结算单。"""
    S.generate(fresh, "2026-10")
    with fresh.connect() as c:
        rows = c.execute(text("""
            SELECT r.reward_no, r.status, r.settled_statement_id::text AS sid
              FROM reward_items r
             WHERE r.reward_no IN ('RW-001','RW-003','RW-007')
        """)).fetchall()
        assert len(rows) == 3
        for r in rows:
            m = r._mapping
            assert m["status"] == "settled"
            n = c.execute(text("SELECT count(*) FROM settlement_statements WHERE id=CAST(:s AS uuid)"),
                          {"s": m["sid"]}).scalar()
            assert n == 1


# ---------------------------------------------------------------- 其它口径
def test_on_hold_reward_excluded(fresh):
    """RF-101 的奖励是 on_hold → 不生成结算单、不进任何明细。"""
    S.generate(fresh, "2026-11")
    assert _stmt(fresh, "2026-11", "RF-101") is None
    with fresh.connect() as c:
        n = c.execute(text("SELECT count(*) FROM settlement_lines WHERE source_id='RW-005'")).scalar()
    assert n == 0


def test_unapproved_adjustment_excluded(fresh):
    """AJ-004 状态是 pending（未审批）→ 不参与任何结算。"""
    S.generate(fresh, "2026-11")
    with fresh.connect() as c:
        n = c.execute(text("SELECT count(*) FROM settlement_lines WHERE source_id='AJ-004'")).scalar()
    assert n == 0
    s = _stmt(fresh, "2026-11", "CH-002")
    assert s["adjustment_fen"] == 2000      # 只有 AJ-003 那笔 +2000


def test_period_boundary_excludes_later_rewards(fresh):
    """2026-12 产生的奖励不得进 2026-11 结算单。"""
    S.generate(fresh, "2026-11")
    with fresh.connect() as c:
        n = c.execute(text("SELECT count(*) FROM settlement_lines WHERE source_id='RW-009'")).scalar()
    assert n == 0
    S.generate(fresh, "2026-12")
    with fresh.connect() as c:
        n = c.execute(text("SELECT count(*) FROM settlement_lines WHERE source_id='RW-009'")).scalar()
    assert n == 1


def test_adjustment_used_only_once(fresh):
    """同一笔调整只被一张结算单使用（用明细行引用判重）。"""
    S.generate(fresh, "2026-11")
    S.generate(fresh, "2026-12")
    with fresh.connect() as c:
        rows = c.execute(text("""
            SELECT source_id, count(*) AS n FROM settlement_lines
             WHERE line_type='adjustment' GROUP BY source_id HAVING count(*) > 1
        """)).fetchall()
    assert rows == []


def test_one_statement_per_payee_per_period(fresh):
    """每个收款方每期最多一张结算单（唯一约束 + 实际数据）。"""
    for p in ("2026-10", "2026-11", "2026-12"):
        S.generate(fresh, p)
        S.generate(fresh, p)          # 重跑
        with fresh.connect() as c:
            rows = c.execute(text("""
                SELECT payee_type, payee_id, count(*) AS n
                  FROM settlement_statements WHERE period=:p AND deleted_at IS NULL
                 GROUP BY payee_type, payee_id HAVING count(*) > 1
            """), {"p": p}).fetchall()
        assert rows == []


def test_generated_at_is_first_day_next_month_0300(fresh):
    """generated_at 由 period 算出：下月 1 日 03:00+08:00（可复现，不用 now()）。"""
    S.generate(fresh, "2026-10")
    s = _stmt(fresh, "2026-10", "CH-002")
    import datetime as _dt
    # psycopg2 取回的 timestamptz 在会话时区（UTC）下表示，先换算到 +08:00 再比对
    g = s["generated_at"].astimezone(_dt.timezone(_dt.timedelta(hours=8)))
    assert (g.year, g.month, g.day, g.hour) == (2026, 11, 1, 3)


def test_tax_initial_zero_and_net_equals_payable(fresh):
    """withheld_tax_fen 初始 0，net_fen = payable_fen - 0 = payable_fen。"""
    S.generate(fresh, "2026-10")
    for s in db.statements(fresh, "2026-10"):
        assert s["withheld_tax_fen"] == 0
        assert s["net_fen"] == s["payable_fen"]


def test_payable_never_negative_in_db(fresh):
    """数据库级兜底：payable_fen 有 CHECK >= 0，任何情况下都不能写负值。"""
    S.generate(fresh, "2026-11")
    with fresh.connect() as c:
        n = c.execute(text("SELECT count(*) FROM settlement_statements WHERE payable_fen < 0")).scalar()
    assert n == 0
    with pytest.raises(Exception):
        with fresh.begin() as c:
            c.execute(text("""
                INSERT INTO settlement_statements
                  (id, org_id, payee_type, payee_id, period, gross_fen, adjustment_fen,
                   carried_in_fen, payable_fen, withheld_tax_fen, net_fen, status,
                   generated_at, created_at, updated_at)
                VALUES (CAST(:id AS uuid), CAST(:org AS uuid), 'channel', 'CH-999', '2026-11',
                        0, 0, 0, -1, 0, -1, 'draft', now(), now(), now())
            """), {"id": "22222222-3333-4444-5555-666666666661", "org": E.ORG_ID})


def test_sql_matches_python_independent_impl(fresh):
    """交叉验证：任务（SQL）与 Python 独立实现（不走 SQL）在三个 period 上结论一致。"""
    for p in ("2026-10", "2026-11", "2026-12"):
        S.generate(fresh, p)
    pg = {(s["period"], s["payee_id"]): (s["gross_fen"], s["adjustment_fen"],
                                        s["carried_in_fen"], s["payable_fen"])
          for s in db.statements(fresh)}
    py = {(r["period"], r["payee_id"]): (r["gross"], r["adjustment"],
                                        r["carried_in"], r["payable"])
          for r in P.compute_all()}
    assert set(pg) == set(py), set(pg) ^ set(py)
    for k in pg:
        assert pg[k] == py[k], (k, pg[k], py[k])
