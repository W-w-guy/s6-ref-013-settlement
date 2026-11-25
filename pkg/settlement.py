# -*- coding: utf-8 -*-
"""结算单生成任务（每月 1 日 03:00 跑上一自然月，也可用 --period 手动重跑）。

流程（工单【本单范围】）：
  1. 算 period 边界（期末 = 最后一天 23:59:59 +08:00）与 generated_at；
  2. 若该 period 已有 draft 结算单：按 REBUILD_DRAFT_ON_RERUN 决定是否删除重建；
     删除时必须把它占用的奖励释放回 pending（否则奖励会被永久吃掉）；
     已 confirmed 的结算单一律不碰；
  3. 汇总每个收款方的 pending 奖励（on_hold 排除）与 approved 调整；
  4. 取上期结转（同一收款方期次更早的最新一张结算单的 carry_out）；
  5. payable = gross + adjustment + carried_in；
     低于起付线或为负 → payable_fen=0、全额结转；否则照付；
  6. 写结算单 + 明细行（reward / adjustment / carry_forward）；
  7. 把入单奖励标记 settled 并记录 statement_id。

所有口径常量从 engine.py 取，读常量即读口径。
"""
import uuid

from sqlalchemy import text

import engine as E

NS = uuid.UUID("12345678-1234-5678-1234-567812345678")


def _uid(*parts):
    return uuid.uuid5(NS, "|".join(str(p) for p in parts))


def carry_out_of(stmt):
    """结转额 = gross + adjustment + carried_in - payable（正负都可能）。"""
    return (stmt["gross_fen"] + stmt["adjustment_fen"] + stmt["carried_in_fen"]
            - stmt["payable_fen"])


def prior_carry_in(conn, payee_type, payee_id, period):
    """上期结转：同一收款方期次更早的最新一张结算单的 carry_out。"""
    sql = """SELECT gross_fen, adjustment_fen, carried_in_fen, payable_fen, period, status
               FROM settlement_statements
              WHERE payee_type = :pt AND payee_id = :pid AND deleted_at IS NULL
                AND period < :p"""
    if not E.CARRY_IN_FROM_ANY_STATUS:
        sql += " AND status = 'confirmed'"
    sql += " ORDER BY period DESC LIMIT 1"
    row = conn.execute(text(sql), {"pt": payee_type, "pid": payee_id, "p": period}).fetchone()
    if row is None:
        return 0
    m = row._mapping
    return carry_out_of({"gross_fen": m["gross_fen"], "adjustment_fen": m["adjustment_fen"],
                         "carried_in_fen": m["carried_in_fen"],
                         "payable_fen": m["payable_fen"]})


def delete_drafts(conn, period):
    """删除该 period 的 draft 结算单，并把它们占用的奖励释放回 pending。"""
    rows = conn.execute(text("""
        SELECT id::text AS sid FROM settlement_statements
         WHERE period = :p AND status = 'draft' AND deleted_at IS NULL
    """), {"p": period}).fetchall()
    released = 0
    for r in rows:
        sid = r._mapping["sid"]
        n = conn.execute(text("""
            UPDATE reward_items SET status = 'pending', settled_statement_id = NULL,
                   updated_at = now()
             WHERE settled_statement_id = CAST(:s AS uuid)
        """), {"s": sid}).rowcount
        released += n
        conn.execute(text("DELETE FROM settlement_lines WHERE statement_id = CAST(:s AS uuid)"),
                     {"s": sid})
        conn.execute(text("DELETE FROM settlement_statements WHERE id = CAST(:s AS uuid)"),
                     {"s": sid})
    return len(rows), released


def _pool(conn, period_end, period):
    """取本期可入单的奖励与调整。返回 {(pt,pid): {"rewards": [...], "adjustments": [...]}}。"""
    pool = {}
    rsql = """SELECT reward_no, payee_type, payee_id, amount_fen
                FROM reward_items
               WHERE deleted_at IS NULL
                 AND earned_at <= CAST(:end AS timestamptz)"""
    if E.EXCLUDE_ON_HOLD:
        rsql += " AND status = 'pending'"
    else:
        rsql += " AND status IN ('pending', 'on_hold')"
    for r in conn.execute(text(rsql), {"end": period_end}):
        m = r._mapping
        key = (m["payee_type"], m["payee_id"])
        pool.setdefault(key, {"rewards": [], "adjustments": []})
        pool[key]["rewards"].append(dict(m))

    asql = """SELECT adjust_no, payee_type, payee_id, amount_fen
                FROM reward_adjustments
               WHERE deleted_at IS NULL AND status = 'approved'
                 AND approved_at IS NOT NULL
                 AND approved_at <= CAST(:end AS timestamptz)"""
    if E.ADJUSTMENT_CONSUMED_ONCE:
        # 已被「更早期次」的结算单用过的调整不再计入（用明细行引用判重）
        asql += """
                 AND adjust_no NOT IN (
                     SELECT l.source_id FROM settlement_lines l
                       JOIN settlement_statements s ON s.id = l.statement_id
                      WHERE l.line_type = 'adjustment'
                        AND s.period < :p AND s.deleted_at IS NULL)"""
    for r in conn.execute(text(asql), {"end": period_end, "p": period}):
        m = r._mapping
        key = (m["payee_type"], m["payee_id"])
        pool.setdefault(key, {"rewards": [], "adjustments": []})
        pool[key]["adjustments"].append(dict(m))
    return pool


def generate(eng, period, as_of=None):
    """生成（或重跑）某期结算单。返回统计 dict。"""
    start, end, generated_at = E.period_bounds(period)
    end_s = end.isoformat()
    stat = {"period": period, "deleted_drafts": 0, "released_rewards": 0,
            "created": 0, "skipped_confirmed": 0, "carried_out_payees": 0}
    with eng.begin() as conn:
        # 已 confirmed 的收款方：本期不再生成
        confirmed = {(r._mapping["payee_type"], r._mapping["payee_id"])
                     for r in conn.execute(text("""
                        SELECT payee_type, payee_id FROM settlement_statements
                         WHERE period = :p AND status = 'confirmed' AND deleted_at IS NULL
                     """), {"p": period})}
        if E.REBUILD_DRAFT_ON_RERUN:
            stat["deleted_drafts"], stat["released_rewards"] = delete_drafts(conn, period)
        stat["skipped_confirmed"] = len(confirmed)

        pool = _pool(conn, end_s, period)
        for (pt, pid), grp in sorted(pool.items()):
            if (pt, pid) in confirmed:
                continue
            if E.SKIP_NO_ACTIVITY and not grp["rewards"] and not grp["adjustments"]:
                continue          # 本期无新活动：只有上期结转不足以开单
            gross = sum(x["amount_fen"] for x in grp["rewards"])
            adj = sum(x["amount_fen"] for x in grp["adjustments"])
            if not E.INCLUDE_NEGATIVE_ADJUSTMENT:
                adj = sum(x["amount_fen"] for x in grp["adjustments"] if x["amount_fen"] > 0)
            carry_in = prior_carry_in(conn, pt, pid, period)
            payable = gross + adj + carry_in
            pay_out = payable
            # 负数必然 < 起付线（起付线为正），所以一个条件就够，不需要单独判 payable < 0
            if payable < E.MIN_PAYOUT_FEN:
                pay_out = 0
            if pay_out == 0 and payable != 0:
                stat["carried_out_payees"] += 1
            sid = _uid("stmt", period, pt, pid)
            tax = E.TAX_INITIAL_FEN
            conn.execute(text("""
                INSERT INTO settlement_statements
                  (id, org_id, payee_type, payee_id, period, gross_fen, adjustment_fen,
                   carried_in_fen, payable_fen, withheld_tax_fen, net_fen, status,
                   generated_at, created_at, updated_at)
                VALUES (CAST(:id AS uuid), CAST(:org AS uuid), :pt, :pid, :p, :gross, :adj,
                        :carry_in, :payable, :tax, :net, 'draft',
                        CAST(:gen AS timestamptz), now(), now())
            """), {"id": sid, "org": E.ORG_ID, "pt": pt, "pid": pid, "p": period,
                   "gross": gross, "adj": adj, "carry_in": carry_in,
                   "payable": pay_out, "tax": tax, "net": pay_out - tax,
                   "gen": generated_at.isoformat()})
            # 明细行
            for x in grp["rewards"]:
                _line(conn, sid, "reward", x["reward_no"], x["amount_fen"],
                      "奖励 %s" % x["reward_no"])
            for x in grp["adjustments"]:
                _line(conn, sid, "adjustment", x["adjust_no"], x["amount_fen"],
                      "调整 %s" % x["adjust_no"])
            carry_out = gross + adj + carry_in - pay_out
            emit = (carry_out > 0) if E.CARRY_LINE_POSITIVE_ONLY else (carry_out != 0)
            if emit:
                _line(conn, sid, "carry_forward", "CARRY-%s" % period, carry_out,
                      "本期未付，结转下期 %d 分" % carry_out)
            # 奖励置 settled
            if E.MARK_REWARD_SETTLED:
                for x in grp["rewards"]:
                    conn.execute(text("""
                        UPDATE reward_items
                           SET status = 'settled', settled_statement_id = CAST(:s AS uuid),
                               updated_at = now()
                         WHERE reward_no = :no
                    """), {"s": sid, "no": x["reward_no"]})
            stat["created"] += 1
    return stat


def _line(conn, sid, ltype, source_id, amount, desc):
    conn.execute(text("""
        INSERT INTO settlement_lines
          (id, org_id, statement_id, line_type, source_id, amount_fen, description,
           created_at, updated_at)
        VALUES (CAST(:id AS uuid), CAST(:org AS uuid), CAST(:sid AS uuid),
                :t, :src, :amt, :desc, now(), now())
    """), {"id": _uid("line", sid, ltype, source_id), "org": E.ORG_ID, "sid": sid,
           "t": ltype, "src": source_id, "amt": amount, "desc": desc})


if __name__ == "__main__":
    import sys
    import db
    e, _how = db.engine()
    periods = []
    if "--period" in sys.argv:
        periods = [sys.argv[sys.argv.index("--period") + 1]]
    else:
        periods = E.PERIODS
    for p in periods:
        print(generate(e, p))
