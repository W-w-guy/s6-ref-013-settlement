# -*- coding: utf-8 -*-
"""逐例 Markdown 渲染（本单唯一需要人工措辞的文件）。"""
import engine as E


def md_head():
    return ["# 结算场景手算对照（7 组收款方 × 期次，全部虚构）", "",
            "每行是一个「期次 + 收款方」组合，给出该期应得的 gross / adjustment / carried_in /",
            "payable 与结转到下期的金额。这些数都是手工算出来后写死的，用来核对任务跑出来的结算单。", "",
            "口径要点：", "",
            "- 期末 = period 最后一天 23:59:59（+08:00），之后产生的奖励不进本期；",
            "- 只有 `pending` 的奖励入单，`on_hold` 不入；只有 `approved` 的调整参与（可为负）；",
            "- `payable = gross + adjustment + carried_in`；低于起付线 %d 分为负时本期付 0，全额结转；" % E.MIN_PAYOUT_FEN,
            "- 结转额 = gross + adjustment + carried_in − payable（正负都可能）；",
            "- 同一笔调整只被一张结算单使用；本期无新奖励也无新调整的收款方不开单。", "",
            "> 渠道方与转介绍人的名称、编号、金额均为虚构；不含真实个人信息与企业信息，也不含客户名称。", ""]


def md_section(c):
    e = c["exp"]
    L = ["## %s · %s（%s）" % (c["period"], c["payee_id"], c["payee_name"]), "",
         "| 项 | 值 |", "| --- | --- |",
         "| 覆盖类 | %s |" % " ".join(E.cats_of(c)),
         "| 收款方类型 | %s |" % c["payee_type"],
         "| 期次 | %s |" % c["period"],
         "| 奖励合计 gross_fen | %d |" % e["gross"],
         "| 调整合计 adjustment_fen | %d |" % e["adjustment"],
         "| 上期结转 carried_in_fen | %d |" % e["carried_in"],
         "| **本期实付 payable_fen** | **%d** |" % e["payable"],
         "| **结转到下期** | **%d** |" % e["carry_out"], "",
         "判定：payable 合计 %d，%s起付线 %d 分，%s。"
         % (e["gross"] + e["adjustment"] + e["carried_in"],
            "低于" if (e["gross"] + e["adjustment"] + e["carried_in"]) < E.MIN_PAYOUT_FEN else "不低于",
            E.MIN_PAYOUT_FEN,
            "本期不付款、全额结转" if e["payable"] == 0 and e["carry_out"] != 0 else "本期照付、无结转"),
         ""]
    return L
