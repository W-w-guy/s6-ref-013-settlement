# ACCEPTANCE — 逐条 AC 判定（原文 / 判定方式 / 复核命令 / 实际输出原文）

以下输出为 `python tools/verify.py` 在交付包内的真实 stdout，未经修改。

## AC1

**原文**：低于起付线的金额结转到下期，两期金额之和与奖励合计一致（有测试）

**判定方式**：直接跑两个期次，断言 CH-001 2026-10 奖励 5000 低于起付线 10000 → 实付 0、结转 5000、并生成金额 5000 的 carry_forward 明细行；再断言 2026-11 的 carried_in 为 5000、gross 6000、实付 11000、结转 0；最后断言两期已付之和 0+11000 恰等于该收款方截至 11 月底的奖励合计 11000。同时断言 pytest 真跑通过且 test_carry_forward_below_min_payout / test_two_period_sum_equals_reward_total 两个用例真实存在

**复核命令**：`python tools/verify.py`

**实际输出原文**：

```
[PASS] V07 AC1 CH-001 2026-10 奖励 5000 低于起付线 10000 → 本期实付 0 gross=5000 payable=0
[PASS] V08 AC1 CH-001 2026-10 结转 5000 到 2026-11（carried_in 传递正确） carry_out=5000 carried_in=5000
[PASS] V09 AC1 CH-001 2026-11 gross 6000 + 结转 5000 = 11000 ≥ 起付线 → 实付 11000 payable=11000 carry_out=0
[PASS] V10 AC1 两期已付之和 = 11000 = 该收款方奖励合计（5000+6000），一分不差 0 + 11000 = 11000
[PASS] V11 AC1 结转时生成了 carry_forward 明细行（金额 = 5000） 1 行，金额 5000
[PASS] V29 四条 AC 都要求「有测试」：pytest 真跑通过（rc=0，失败 0） rc=0 passed=19 failed=0
[PASS] V30 四类 AC 用例各自真实存在于 tests/ 里（按 collect 出来的用例名核对） 缺 无；共 19 个用例
```

## AC2

**原文**：同一 period 重跑两次，draft 结算单的数量与金额不变，已确认结算单不变（有测试）

**判定方式**：先跑一遍全量并快照全部结算单的 (period, payee_id, 五项金额, status)；再对 2026-10 与 2026-11 各重跑一次，断言快照完全一致；断言重跑确实走了「删 draft 再重建」这条路径（deleted_drafts=3/4、released_rewards=3/3）；再把 2026-10 的 CH-003 置为 confirmed，重跑后断言其状态仍为 confirmed、5 项金额一字不改、明细行未被删、且 skipped_confirmed=1

**复核命令**：`python tools/verify.py`

**实际输出原文**：

```
[PASS] V12 AC2 同一 period 重跑两次，全部结算单的数量与金额完全不变 8 行 → 8 行；差异 无
[PASS] V13 AC2 重跑确实执行了「删 draft 再重建」，并把奖励释放回 pending 再入单 10 月 删 3 / 释放 3；11 月 删 4
[PASS] V14 AC2 已 confirmed 的结算单不受重跑影响：状态与 5 项金额全不变 status=confirmed 金额不变=True
[PASS] V15 AC2 重跑时已确认的那一期被跳过（skipped_confirmed = 1） skipped=1
[PASS] V16 AC2 已确认结算单的明细行没有被删（行数仍 >= 1） 1 行
```

## AC3

**原文**：负数调整大于当期奖励时，本期 payable_fen 为 0 且差额结转到下期（有测试）

**判定方式**：断言 RF-102 2026-11 的 gross=5000、adjustment=-8000、payable_fen=0；断言结转额为 -3000 且明细里恰好有一条金额 -3000 的 carry_forward 行；断言这张单同时含 reward/adjustment/carry_forward 三类明细；另有用例验证负结转会被下期带走（2026-12 新奖励 20000 时 carried_in=-3000、实付 17000）

**复核命令**：`python tools/verify.py`

**实际输出原文**：

```
[PASS] V17 AC3 RF-102 2026-11 奖励 5000 被 -8000 冲回 → 本期实付 0 gross=5000 adj=-8000 payable=0
[PASS] V18 AC3 差额 -3000 结转到下期（carry_out = -3000，且生成 -3000 的 carry_forward 行） carry_out=-3000
[PASS] V19 AC3 这张结算单同时含 reward / adjustment / carry_forward 三类明细 ['adjustment', 'carry_forward', 'reward']
```

## AC4

**原文**：同一笔奖励不会出现在两张结算单中（有测试）

**判定方式**：跑完三个期次并故意重跑两期，然后用 SQL 分组统计 reward 类型明细的 source_id，断言没有任何 source_id 出现两次或跨两张结算单；再断言所有 status=settled 的奖励其 settled_statement_id 都指向真实存在的结算单（无悬空引用）；同类规则也覆盖调整：断言没有调整被两张结算单重复使用

**复核命令**：`python tools/verify.py`

**实际输出原文**：

```
[PASS] V20 AC4 同一笔奖励不会出现在两张结算单里（含多次重跑之后） 重复 无
[PASS] V21 AC4 入单奖励的 settled_statement_id 都指向真实存在的结算单（无悬空引用） 悬空 0 条
[PASS] V24 同一笔调整只被一张结算单使用（不会期期重复冲回） 重复使用的调整 0 笔
```

## 汇总

```
SUMMARY 32/32 PASS
```
