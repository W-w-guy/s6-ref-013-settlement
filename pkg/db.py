# -*- coding: utf-8 -*-
"""真 PostgreSQL 连接与建库/灌数（不 mock、不用内存替代）。

连接来源（优先级）：SLA_DSN / DATABASE_URL / 内嵌 pgserver。
Windows 与 Ubuntu 两侧实测的都是真 PostgreSQL 16。
"""
import os
import tempfile

import engine as E
import schema
from sqlalchemy import create_engine, text


def _dsn():
    for k in ("SETTLE2967_DSN", "DATABASE_URL"):
        v = os.environ.get(k)
        if v:
            return v, "env:" + k
    import pgserver
    d = os.environ.get("SETTLE2967_PGDATA") or os.path.join(tempfile.gettempdir(), "pg2967")
    srv = pgserver.get_server(d)
    return srv.get_uri(), "pgserver(embedded PostgreSQL)"


def engine():
    dsn, how = _dsn()
    if dsn.startswith("postgresql://"):
        dsn = dsn.replace("postgresql://", "postgresql+psycopg2://", 1)
    return create_engine(dsn, future=True), how


def drop_all(eng):
    schema.Base.metadata.drop_all(eng)


def init_schema(eng):
    """建表（幂等：先 DROP 再 CREATE）。"""
    schema.Base.metadata.drop_all(eng)
    schema.Base.metadata.create_all(eng)


def load_fixtures(eng):
    """灌入虚构奖励与调整（确定性：UUID 从固定命名空间派生）。"""
    import uuid
    NS = uuid.UUID("12345678-1234-5678-1234-567812345678")
    org = uuid.UUID(E.ORG_ID)
    with eng.begin() as c:
        for no, pt, pid, amt, st, earned, note in E.REWARDS:
            c.execute(text("""
                INSERT INTO reward_items
                  (id, org_id, payee_type, payee_id, reward_no, amount_fen, status,
                   earned_at, description, created_at, updated_at)
                VALUES (:id, :org, :pt, :pid, :no, :amt, :st, :earned, :note, now(), now())
            """), {"id": uuid.uuid5(NS, "reward:" + no), "org": org, "pt": pt, "pid": pid,
                   "no": no, "amt": amt, "st": st, "earned": earned, "note": note})
        for no, pt, pid, amt, st, approved, note in E.ADJUSTMENTS:
            c.execute(text("""
                INSERT INTO reward_adjustments
                  (id, org_id, payee_type, payee_id, adjust_no, amount_fen, status,
                   approved_at, description, created_at, updated_at)
                VALUES (:id, :org, :pt, :pid, :no, :amt, :st,
                        CAST(:approved AS timestamptz), :note, now(), now())
            """), {"id": uuid.uuid5(NS, "adjust:" + no), "org": org, "pt": pt, "pid": pid,
                   "no": no, "amt": amt, "st": st, "approved": approved, "note": note})
    return len(E.REWARDS), len(E.ADJUSTMENTS)


def pg_version(eng):
    with eng.connect() as c:
        return c.execute(text("SHOW server_version")).scalar()


def statements(eng, period=None):
    sql = """SELECT payee_type, payee_id, period, gross_fen, adjustment_fen,
                    carried_in_fen, payable_fen, withheld_tax_fen, net_fen, status,
                    id::text AS stmt_id, generated_at
               FROM settlement_statements WHERE deleted_at IS NULL"""
    params = {}
    if period:
        sql += " AND period = :p"
        params["p"] = period
    sql += " ORDER BY period, payee_id"
    out = []
    with eng.connect() as c:
        for r in c.execute(text(sql), params):
            m = r._mapping
            out.append({k: m[k] for k in m.keys()})
    return out


def lines(eng, stmt_id):
    with eng.connect() as c:
        return [dict(r._mapping) for r in c.execute(text("""
            SELECT line_type, source_id, amount_fen, description
              FROM settlement_lines WHERE statement_id = CAST(:s AS uuid)
             ORDER BY line_type, source_id
        """), {"s": stmt_id})]
