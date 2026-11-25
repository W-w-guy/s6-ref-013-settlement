# -*- coding: utf-8 -*-
"""Python 侧独立实现（交叉验证的第二条路径）。

**不执行任何 SQL**：直接从 engine 的虚构数据算每期每个收款方的
gross / adjustment / carried_in / payable / carry_out，用于证明任务写在 SQL 里的那套逻辑是对的。
与任务共享的只有「口径」本身（起付线、结转、只使用一次等），代码是各写各的。
"""
import engine as E


def _periods_sorted():
    return sorted(E.PERIODS)


def compute_all(periods=None):
    """按 period 顺序逐期推演，返回与结算单同结构的行。"""
    periods = periods or _periods_sorted()
    out = []
    # 每期哪些奖励/调整已被用掉（模拟「一次性消耗」）
    used_reward = set()
    used_adj = set()
    carry = {}          # payee_id -> 上期结转
    for p in periods:
        start, end, _gen = E.period_bounds(p)
        payees = {}

        for no, pt, pid, amt, st, earned, _note in E.REWARDS:
            if no in used_reward:
                continue
            if E.EXCLUDE_ON_HOLD and st != "pending":
                continue
            if not (E.EXCLUDE_ON_HOLD) and st not in ("pending", "on_hold"):
                continue
            if E._dt(earned) > end:
                continue
            payees.setdefault((pt, pid), {"r": [], "a": []})["r"].append(no)

        for no, pt, pid, amt, st, approved, _note in E.ADJUSTMENTS:
            if no in used_adj:
                continue
            if st != "approved" or approved is None:
                continue
            if E._dt(approved) > end:
                continue
            payees.setdefault((pt, pid), {"r": [], "a": []})["a"].append(no)

        for (pt, pid) in sorted(payees):
            grp = payees[(pt, pid)]
            if E.SKIP_NO_ACTIVITY and not grp["r"] and not grp["a"]:
                continue
            ramap = {r[0]: r for r in E.REWARDS}
            aamap = {a[0]: a for a in E.ADJUSTMENTS}
            gross = sum(ramap[n][3] for n in grp["r"])
            pairs = [aamap[n][3] for n in grp["a"]]
            if not E.INCLUDE_NEGATIVE_ADJUSTMENT:
                pairs = [x for x in pairs if x > 0]
            adj = sum(pairs)
            cin = carry.get(pid, 0)
            payable = gross + adj + cin
            pay_out = payable
            if payable < E.MIN_PAYOUT_FEN:
                pay_out = 0
            carry_out = gross + adj + cin - pay_out
            out.append({"period": p, "payee_type": pt, "payee_id": pid,
                        "gross": gross, "adjustment": adj, "carried_in": cin,
                        "payable": pay_out,
                        "withheld_tax": E.TAX_INITIAL_FEN,
                        "net": pay_out - E.TAX_INITIAL_FEN,
                        "carry_out": carry_out})
            carry[pid] = carry_out
            if E.MARK_REWARD_SETTLED:
                used_reward.update(grp["r"])
            used_adj.update(grp["a"])
    return out
