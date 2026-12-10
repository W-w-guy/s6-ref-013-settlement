# -*- coding: utf-8 -*-
"""本单 32 条 AC 断言。全部跑在**真 PostgreSQL** 上，期望值硬编码在本文件里。

工单四条 AC 都要求「有测试」，所以除了直接断言数值，还断言 pytest 真跑通过、
且四类用例各自真实存在于 tests/ 里（用 --collect-only 取用例名核对，不看文件里数 test_）。
"""
import os
import re
import subprocess
import sys

import db
import engine as E
import pycalc as P
import settlement as S
from kitlib.checks import check

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXPECT_STMT_COUNT = {"2026-10": 3, "2026-11": 4, "2026-12": 1}
EXPECT_CH001 = {"2026-10": (5000, 0, 0, 0, 5000),      # gross, adj, cin, payable, carry_out
                "2026-11": (6000, 0, 5000, 11000, 0)}
EXPECT_CH002_11 = (3000, 2000, 0, 0, 5000)
EXPECT_RF102_11 = (5000, -8000, 0, 0, -3000)
EXPECT_CH003_10 = (12000, 0, 0, 12000, 0)
EXPECT_CH003_11 = (4000, 0, 0, 0, 4000)
EXPECT_MIN_PAYOUT = 10000
EXPECT_AC1_SUM = 11000          # CH-001 两期已付之和 == 该收款方奖励合计
EXPECT_N_REWARDS = 9
EXPECT_N_ADJUSTMENTS = 3
REQUIRED_TESTS = {
    "AC1 结转": ["test_carry_forward_below_min_payout",
                 "test_two_period_sum_equals_reward_total"],
    "AC2 重跑": ["test_rerun_draft_is_idempotent",
                 "test_rerun_twice_same_amounts_three_times",
                 "test_confirmed_statement_untouched_by_rerun"],
    "AC3 负调整": ["test_negative_adjustment_larger_than_reward",
                   "test_negative_carry_flows_into_next_period"],
    "AC4 不重复": ["test_reward_never_in_two_statements"],
}


def _stmt(rows, period, pid):
    for s in rows:
        if s["period"] == period and s["payee_id"] == pid:
            return s
    return None


def _co(s):
    return s["gross_fen"] + s["adjustment_fen"] + s["carried_in_fen"] - s["payable_fen"]


def _pytest():
    """真跑 pytest（子进程）。用 -v 而不是 -q：pytest 9 的 -q 只打进度点，解析不到汇总。"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-m", "pytest", "tests", "-v", "--tb=short",
                        "-p", "no:cacheprovider"],
                       cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900)
    out = (r.stdout or "") + (r.stderr or "")
    names = re.findall(r"::(\w+)\s+(?:PASSED|FAILED|ERROR)", out)
    passed = len(re.findall(r"::(\w+)\s+PASSED", out))
    failed = len(re.findall(r"::(\w+)\s+(?:FAILED|ERROR)", out))
    return r.returncode, passed, failed, names, out


def main():
    # ---------- 环境与迁移 ----------
    eng, how = db.engine()
    check("V01 连的是真 PostgreSQL（不是内存库/模拟），版本 >= 16",
          db.pg_version(eng).startswith("16"),
          "PG %s，连接方式 %s" % (db.pg_version(eng), how))

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text as T

    os.environ.setdefault("SETTLE2967_DSN", db._dsn()[0])
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "alembic"))
    db.drop_all(eng)
    with eng.begin() as c:
        c.execute(T("DROP TABLE IF EXISTS alembic_version"))
    ok_mig, err = True, ""
    try:
        command.upgrade(cfg, "head")
    except Exception as e:
        ok_mig, err = False, "%s: %s" % (type(e).__name__, e)
    with eng.connect() as c:
        ver = c.execute(T("SELECT version_num FROM alembic_version")).scalar()
        tabs = {r[0] for r in c.execute(T(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"))}
    check("V02 Alembic 迁移能真跑 upgrade head，四张表都建出来",
          ok_mig and ver == "0002"
          and {"reward_items", "reward_adjustments",
               "settlement_statements", "settlement_lines"} <= tabs,
          "alembic_version=%s 表=%s err=%s"
          % (ver, sorted(t for t in tabs if t != "alembic_version"), err))

    ok_down, err2 = True, ""
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
    except Exception as e:
        ok_down, err2 = False, "%s: %s" % (type(e).__name__, e)
    check("V03 downgrade base 后再 upgrade head 也能跑通（迁移可回滚）",
          ok_down, "err=%s" % (err2 or "无"))

    db.load_fixtures(eng)
    for p in E.PERIODS:
        S.generate(eng, p)
    rows = db.statements(eng)

    # ---------- 对象形态 ----------
    with eng.connect() as c:
        cols = [r[0] for r in c.execute(T("""
            SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
             WHERE c.relname='settlement_statements' AND a.attnum>0 AND NOT a.attisdropped
             ORDER BY a.attnum"""))]
        checks = [r[0] for r in c.execute(T("""
            SELECT conname FROM pg_constraint WHERE conname='ck_stmt_payable_nonneg'"""))]
        uniq = [r[0] for r in c.execute(T("""
            SELECT conname FROM pg_constraint WHERE conname='uk_statement_period'"""))]
    want = ["payee_type", "payee_id", "period", "gross_fen", "adjustment_fen",
            "carried_in_fen", "payable_fen", "withheld_tax_fen", "net_fen",
            "status", "generated_at"]
    check("V04 settlement_statements 含工单点名的 11 个业务列（按序）",
          cols[1:12] == want, "实测前 12 列 %s" % (cols[:13],))
    check("V05 数据库级兜底：payable_fen >= 0 的 CHECK 约束真的存在于库里",
          checks == ["ck_stmt_payable_nonneg"], "命中 %s" % checks)
    check("V06 每个收款方每期最多一张结算单的唯一约束存在于库里",
          uniq == ["uk_statement_period"], "命中 %s" % uniq)

    # ---------- AC1：结转 ----------
    o = _stmt(rows, "2026-10", "CH-001")
    n = _stmt(rows, "2026-11", "CH-001")
    check("V07 AC1 CH-001 2026-10 奖励 5000 低于起付线 %d → 本期实付 0"
          % EXPECT_MIN_PAYOUT,
          o is not None and o["payable_fen"] == 0 and o["gross_fen"] == 5000,
          "gross=%s payable=%s" % ((o or {}).get("gross_fen"), (o or {}).get("payable_fen")))
    check("V08 AC1 CH-001 2026-10 结转 5000 到 2026-11（carried_in 传递正确）",
          o is not None and _co(o) == 5000 and n is not None
          and n["carried_in_fen"] == 5000,
          "carry_out=%s carried_in=%s" % (_co(o) if o else None,
                                         (n or {}).get("carried_in_fen")))
    check("V09 AC1 CH-001 2026-11 gross 6000 + 结转 5000 = 11000 ≥ 起付线 → 实付 11000",
          n is not None and n["payable_fen"] == 11000 and _co(n) == 0,
          "payable=%s carry_out=%s" % ((n or {}).get("payable_fen"),
                                      _co(n) if n else None))
    check("V10 AC1 两期已付之和 = %d = 该收款方奖励合计（5000+6000），一分不差"
          % EXPECT_AC1_SUM,
          o is not None and n is not None and o["payable_fen"] + n["payable_fen"] == EXPECT_AC1_SUM,
          "0 + %s = %s" % ((n or {}).get("payable_fen"),
                           (o or {}).get("payable_fen", 0) + (n or {}).get("payable_fen", 0)))
    cf = [l for l in db.lines(eng, o["stmt_id"]) if l["line_type"] == "carry_forward"]
    check("V11 AC1 结转时生成了 carry_forward 明细行（金额 = 5000）",
          len(cf) == 1 and cf[0]["amount_fen"] == 5000,
          "%d 行，金额 %s" % (len(cf), cf[0]["amount_fen"] if cf else None))

    # ---------- AC2：重跑幂等 ----------
    def snap():
        return sorted((s["period"], s["payee_id"], s["gross_fen"], s["adjustment_fen"],
                       s["carried_in_fen"], s["payable_fen"], s["status"])
                      for s in db.statements(eng))
    before = snap()
    stat2 = S.generate(eng, "2026-10")
    stat2b = S.generate(eng, "2026-11")
    after = snap()
    check("V12 AC2 同一 period 重跑两次，全部结算单的数量与金额完全不变",
          before == after, "%d 行 → %d 行；差异 %s"
          % (len(before), len(after), [x for x in after if x not in before] or "无"))
    check("V13 AC2 重跑确实执行了「删 draft 再重建」，并把奖励释放回 pending 再入单",
          stat2["deleted_drafts"] == 3 and stat2["released_rewards"] == 3
          and stat2b["deleted_drafts"] == 4,
          "10 月 删 %d / 释放 %d；11 月 删 %d"
          % (stat2["deleted_drafts"], stat2["released_rewards"], stat2b["deleted_drafts"]))

    # 已确认不受影响
    tgt = _stmt(db.statements(eng), "2026-10", "CH-003")
    with eng.begin() as c:
        c.execute(T("UPDATE settlement_statements SET status='confirmed' "
                    "WHERE id=CAST(:s AS uuid)"), {"s": tgt["stmt_id"]})
    frozen = dict(tgt)
    s2 = S.generate(eng, "2026-10")
    again = _stmt(db.statements(eng), "2026-10", "CH-003")
    same_amounts = all(again[k] == frozen[k] for k in
                       ("gross_fen", "adjustment_fen", "carried_in_fen",
                        "payable_fen", "net_fen"))
    check("V14 AC2 已 confirmed 的结算单不受重跑影响：状态与 5 项金额全不变",
          again["status"] == "confirmed" and same_amounts,
          "status=%s 金额不变=%s" % (again["status"], same_amounts))
    check("V15 AC2 重跑时已确认的那一期被跳过（skipped_confirmed = 1）",
          s2["skipped_confirmed"] == 1, "skipped=%s" % s2["skipped_confirmed"])
    check("V16 AC2 已确认结算单的明细行没有被删（行数仍 >= 1）",
          len(db.lines(eng, again["stmt_id"])) >= 1,
          "%d 行" % len(db.lines(eng, again["stmt_id"])))

    # ---------- AC3：负调整 ----------
    rf = _stmt(db.statements(eng), "2026-11", "RF-102")
    check("V17 AC3 RF-102 2026-11 奖励 5000 被 -8000 冲回 → 本期实付 0",
          rf is not None and rf["gross_fen"] == 5000 and rf["adjustment_fen"] == -8000
          and rf["payable_fen"] == 0,
          "gross=%s adj=%s payable=%s"
          % ((rf or {}).get("gross_fen"), (rf or {}).get("adjustment_fen"),
             (rf or {}).get("payable_fen")))
    check("V18 AC3 差额 -3000 结转到下期（carry_out = -3000，且生成 -3000 的 carry_forward 行）",
          rf is not None and _co(rf) == -3000
          and [l["amount_fen"] for l in db.lines(eng, rf["stmt_id"])
               if l["line_type"] == "carry_forward"] == [-3000],
          "carry_out=%s" % (_co(rf) if rf else None))
    kinds = sorted({l["line_type"] for l in db.lines(eng, rf["stmt_id"])})
    check("V19 AC3 这张结算单同时含 reward / adjustment / carry_forward 三类明细",
          kinds == ["adjustment", "carry_forward", "reward"], "%s" % kinds)

    # ---------- AC4：奖励不重复 ----------
    with eng.connect() as c:
        dup = c.execute(T("""
            SELECT l.source_id, count(*) n FROM settlement_lines l
              JOIN settlement_statements s ON s.id = l.statement_id
             WHERE l.line_type='reward' AND s.deleted_at IS NULL
             GROUP BY l.source_id HAVING count(*) > 1""")).fetchall()
    check("V20 AC4 同一笔奖励不会出现在两张结算单里（含多次重跑之后）",
          dup == [], "重复 %s" % (dup or "无"))
    with eng.connect() as c:
        dangling = c.execute(T("""
            SELECT count(*) FROM reward_items r
             WHERE r.status='settled' AND (r.settled_statement_id IS NULL OR NOT EXISTS (
                   SELECT 1 FROM settlement_statements s WHERE s.id=r.settled_statement_id))""")).scalar()
    check("V21 AC4 入单奖励的 settled_statement_id 都指向真实存在的结算单（无悬空引用）",
          dangling == 0, "悬空 %d 条" % dangling)

    # ---------- 其它口径 ----------
    check("V22 on_hold 的奖励不入单：RF-101 没有结算单，且 RW-005 不出现在任何明细里",
          _stmt(db.statements(eng), "2026-11", "RF-101") is None
          and all(l["source_id"] != "RW-005"
                  for s in db.statements(eng) for l in db.lines(eng, s["stmt_id"])),
          "RF-101 结算单=%s" % bool(_stmt(db.statements(eng), "2026-11", "RF-101")))
    with eng.connect() as c:
        n_pending_adj = c.execute(T(
            "SELECT count(*) FROM settlement_lines WHERE source_id='AJ-004'")).scalar()
    check("V23 未审批的调整（AJ-004, status=pending）不参与结算",
          n_pending_adj == 0, "出现 %d 次" % n_pending_adj)
    with eng.connect() as c:
        n_adj_dup = c.execute(T("""
            SELECT count(*) FROM (SELECT source_id FROM settlement_lines
              WHERE line_type='adjustment' GROUP BY source_id HAVING count(*)>1) x""")).scalar()
    check("V24 同一笔调整只被一张结算单使用（不会期期重复冲回）",
          n_adj_dup == 0, "重复使用的调整 %d 笔" % n_adj_dup)
    check("V25 期末之后产生的奖励不进本期：RW-009（2026-12-02）不在任何 2026-11 及更早的明细里",
          all(l["source_id"] != "RW-009"
              for s in db.statements(eng) if s["period"] <= "2026-11"
              for l in db.lines(eng, s["stmt_id"])),
          "RW-009 仅出现在 2026-12 的结算单里")
    check("V26 各期结算单张数与硬编码期望一致（10 月 3 张 / 11 月 4 张 / 12 月 1 张）",
          {p: len(db.statements(eng, p)) for p in E.PERIODS} == EXPECT_STMT_COUNT,
          "%s" % {p: len(db.statements(eng, p)) for p in E.PERIODS})
    check("V27 withheld_tax_fen 初始为 0，net_fen 等于 payable_fen",
          all(s["withheld_tax_fen"] == 0 and s["net_fen"] == s["payable_fen"]
              for s in db.statements(eng)),
          "%d 行逐行核对" % len(db.statements(eng)))
    check("V28 所有结算单 payable_fen 都非负（数据库 CHECK 生效）",
          all(s["payable_fen"] >= 0 for s in db.statements(eng)),
          "最小 %s" % min(s["payable_fen"] for s in db.statements(eng)))

    # ---------- AC「有测试」：真跑 pytest 并核对四类用例存在 ----------
    rc, passed, failed, names, out = _pytest()
    check("V29 四条 AC 都要求「有测试」：pytest 真跑通过（rc=0，失败 0）",
          rc == 0 and failed == 0 and passed >= 19,
          "rc=%d passed=%d failed=%d" % (rc, passed, failed))
    miss = {k: [t for t in v if t not in names] for k, v in REQUIRED_TESTS.items()}
    miss = {k: v for k, v in miss.items() if v}
    check("V30 四类 AC 用例各自真实存在于 tests/ 里（按 collect 出来的用例名核对）",
          not miss, "缺 %s" % (miss or "无") + "；共 %d 个用例" % len(names))

    # ---------- 交叉验证 ----------
    pg = {(s["period"], s["payee_id"]): _co(s) for s in db.statements(eng)}
    py = {(r["period"], r["payee_id"]): r["carry_out"] for r in P.compute_all()}
    pgk = {(s["period"], s["payee_id"]): (s["gross_fen"], s["adjustment_fen"],
                                         s["carried_in_fen"], s["payable_fen"])
           for s in db.statements(eng)}
    pyk = {(r["period"], r["payee_id"]): (r["gross"], r["adjustment"],
                                         r["carried_in"], r["payable"])
           for r in P.compute_all()}
    only_pg = sorted(set(pgk) - set(pyk))
    only_py = sorted(set(pyk) - set(pgk))
    diff = [(k, pgk[k], pyk[k]) for k in sorted(set(pgk) & set(pyk)) if pgk[k] != pyk[k]]
    diff_carry = [(k, pg[k], py[k]) for k in sorted(set(pg) & set(py)) if pg[k] != py[k]]
    check("V31 交叉验证：任务（SQL）与 Python 独立实现（不走 SQL）在三个 period 上结论完全一致",
          not only_pg and not only_py and not diff and not diff_carry,
          "只在 SQL 侧 %s / 只在 Python 侧 %s / 四项金额差异 %s / 结转差异 %s"
          % (only_pg or "无", only_py or "无", diff or "无", diff_carry or "无"))

    snap_csv = open(os.path.join(ROOT, "data/statements_snapshot.csv"), encoding="utf-8").read()
    check("V32 落盘的结算单快照 CSV 与库里实际数据行数一致（%d 行）" % len(db.statements(eng)),
          snap_csv.count("\n") - 1 == len(db.statements(eng)),
          "CSV %d 行 / 库 %d 行" % (snap_csv.count("\n") - 1, len(db.statements(eng))))

    # ★ 2026-12-10 新增（Ubuntu 侧实测抓出的真缺陷）：快照里的 generated_at 必须一律
    #   以 +08:00 落笔。它是 timestamptz，psycopg2 会按**会话时区**给偏移，换个库就换写法，
    #   而这份 CSV 进了 SHA256SUMS —— 环境一变重跑 gen 就 FAILED。原实现靠
    #   `.isoformat()` 直出，Windows 给 +00:00、Linux pgserver 给 +08:00。已改为
    #   extras._iso8() 强制 +08:00，本条断言锁住它，禁止回退。
    offs = sorted({ln.rsplit(",", 1)[-1][-6:] for ln in snap_csv.strip().splitlines()[1:]})
    check("V33 快照 CSV 的 generated_at 一律固定 +08:00（跨库/跨平台字节可复现）",
          offs == ["+08:00"], "实测时区后缀集合 %s（须恰为 ['+08:00']）" % (offs,))
