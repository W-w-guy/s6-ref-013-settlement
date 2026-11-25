# -*- coding: utf-8 -*-
"""pytest 夹具：一个会话建一次库、灌一次数据。

★ 刻意不在 teardown 里 drop：verify.py 用子进程跑 pytest，若子进程退出时把表删掉，
  主进程后续断言就会遇到「表不存在」。每个会话开始时 init_schema 自带 DROP，幂等。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pkg"))

import db  # noqa: E402
import engine as E  # noqa: E402
import settlement as S  # noqa: E402


@pytest.fixture(scope="session")
def eng():
    e, _how = db.engine()
    db.init_schema(e)
    db.load_fixtures(e)
    return e


@pytest.fixture()
def fresh(eng):
    """每个用例一份干净数据：清空四张表后重新灌夹具。

    ★ 必须「重新灌」而不是「把 settled 改回 pending」：后者会把 on_hold 也一起改成
      pending，于是 on_hold 不入单这条口径就被测试自己破坏掉了（实测踩到）。
    """
    from sqlalchemy import text
    with eng.begin() as c:
        c.execute(text("DELETE FROM settlement_lines"))
        c.execute(text("DELETE FROM settlement_statements"))
        c.execute(text("DELETE FROM reward_items"))
        c.execute(text("DELETE FROM reward_adjustments"))
    db.load_fixtures(eng)
    return eng


def run_all(e, periods=("2026-10", "2026-11")):
    return [S.generate(e, p) for p in periods]
