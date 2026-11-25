# 跨平台实跑记录（同一份 zip，Windows 与 Ubuntu 各跑一遍）

## 传输方式

交付包先在 Windows 侧打成 `settle2967.zip`，经本机 HTTP 服务（192.168.112.1:8899）
下载到 Ubuntu 虚拟机（192.168.112.128）。两侧 zip 的 sha256 完全一致：

```
c67447b7742f1cb2b2c2ab30e1f6c6371e9d7b0305cc1057cc046e0c9c4dd6e5  settle2967.zip
```

## 结果对照

四条 AC 全部依赖**真 PostgreSQL**，两侧都是真库、真跑 DDL、真跑结算任务：

| 检查项 | Windows 11 / Py3.11.7 | Ubuntu 24.04.5 / Py3.12.3 |
| --- | --- | --- |
| PostgreSQL | **16.2**（pgserver 内嵌） | **16.16**（docker `postgres:16-alpine`） |
| sqlalchemy / alembic / psycopg2 | 2.1.9 / 1.20.1 / 2.9.13 | 2.1.9 / 1.20.1 / 2.9.13 |
| SHA256SUMS 逐条复核 | 45/45 OK | **45/45 OK** |
| `tools/verify.py` | **32/32 PASS** | **32/32 PASS** |
| `pytest tests -v` | **19 passed** | **19 passed** |
| Alembic upgrade→downgrade→upgrade | 三次 rc=0 | 三次 rc=0 |
| 结算单张数 | 8（10 月 3 / 11 月 4 / 12 月 1） | 相同 |
| 重跑后 md5（8 张单的 period\|payee\|payable） | 不变 | 不变 |
| ACCEPTANCE 四元组 | AC1 7 / AC2 5 / AC3 3 / AC4 3，MISS 0 | 同上，MISS 0 |
| README 三节（环境依赖/第三方资源/复跑模式） | 齐 | 齐 |
| PII 扫描 | 44/0 | 44/0 |

结算单实际内容（两侧一致，Ubuntu 侧 psql 直查原文）：

```
 period  | payee_id | gross_fen | adjustment_fen | carried_in_fen | payable_fen | carry_out | status
---------+----------+-----------+----------------+----------------+-------------+-----------+--------
 2026-10 | CH-001   |      5000 |              0 |              0 |           0 |      5000 | draft
 2026-10 | CH-002   |     15000 |              0 |              0 |       15000 |         0 | draft
 2026-10 | CH-003   |     12000 |              0 |              0 |       12000 |         0 | draft
 2026-11 | CH-001   |      6000 |              0 |           5000 |       11000 |         0 | draft
 2026-11 | CH-002   |      3000 |           2000 |              0 |           0 |      5000 | draft
 2026-11 | CH-003   |      4000 |              0 |              0 |           0 |      4000 | draft
 2026-11 | RF-102   |      5000 |          -8000 |              0 |           0 |     -3000 | draft
 2026-12 | CH-001   |     30000 |              0 |              0 |       30000 |         0 | draft
```

## 四条 AC 在这张表上怎么看

**AC1（结转 + 两期之和 = 奖励合计）**：CH-001 10 月只有 5000（低于起付线 10000）→ 实付 0、
结转 5000；11 月 gross 6000 + 结转 5000 = 11000 → 实付 11000。两期已付之和 0 + 11000 = 11000，
恰等于该收款方奖励合计（5000 + 6000）。

**AC2（重跑幂等 + 已确认不变）**：同一 period 再跑一次，8 张单的 `period|payee|payable` 拼串
md5 前后完全相同（Windows `6a65d56e…`、Ubuntu `bd541f5b…`，各自平台内前后一致）。
重跑统计显示确实走了「删 draft 再重建」：10 月删 3 张、释放 3 条奖励；11 月删 4 张、释放 4 条。
把 CH-003 2026-10 置为 confirmed 后再重跑，它的 status 仍是 confirmed、五项金额一字不改、
明细行保留、且 `skipped_confirmed=1`。

**AC3（负调整大于当期奖励）**：RF-102 11 月 gross 5000 + adj -8000 = payable -3000 → 实付 0、
结转 -3000，并生成一条金额 -3000 的 `carry_forward` 明细行。这张单同时含
reward / adjustment / carry_forward 三类明细。

**AC4（奖励不重复）**：跑完三个期次并故意重跑两期后，按 `source_id` 分组统计 reward 类明细，
没有任何 source_id 出现两次；所有 `status=settled` 的奖励其 `settled_statement_id` 都指向
真实存在的结算单（无悬空引用）。同类规则也覆盖调整：没有调整被两张单重复使用。

## ★ 关于「是不是真跑了 PostgreSQL」

六条可核对证据：

1. V01 断言 `SHOW server_version` 以 `16` 开头，并打印连接方式
   （Windows `pgserver(embedded PostgreSQL)` / Ubuntu `env:SETTLE2967_DSN`）；
2. V02 通过 Alembic 的 **Python API 真跑** `upgrade head`，再查 `pg_tables` 确认四张表都建出来；
3. V03 真跑 `downgrade base` 再 `upgrade head`，证明迁移可回滚；
4. V05 查 `pg_constraint` 确认 `ck_stmt_payable_nonneg` 这条 CHECK **真的存在于库里**；
5. V06 查 `pg_constraint` 确认 `uk_statement_period` 唯一约束存在；
6. Ubuntu 侧另附绕过 Python 的 `docker exec psql` 直查输出（上面那张表和重跑前后 md5）。

## 过程中修掉的问题

### 1. `CARRY_ON_NEGATIVE` 是死开关（改不出差别）

第一版写了 `if payable < MIN_PAYOUT or (payable < 0 and CARRY_ON_NEGATIVE)`。
变异测试把 `CARRY_ON_NEGATIVE` 关掉，32/32 依然全绿 —— 因为起付线是正数，
负数必然 `< 起付线`，早被第一个条件覆盖，这个开关是死代码。

处理：删掉这个开关，把「payable 为负也结转」写成「起付线为正 ⇒ 负必被覆盖」的说明，
并把 M2 换成真能改变行为的变异（只在结转额为正时才写 `carry_forward` 行）。
教训：留一个改不出差别的开关会污染变异测试，让「7/7 被抓到」变成假象。

### 2. 变异锚点必须在 engine_rel 指向的文件里

M2 第一版锚点写在 `settlement.py` 的 `if carry_out != 0:` 上，而 `kitlib/mutate.py` 只改
`pkg/engine.py`，于是「锚点没命中」。做法：把这条判定抽成 engine 常量
`CARRY_LINE_POSITIVE_ONLY`，由 settlement 读取，变异才能生效。

### 3. 测试夹具不能用「把 settled 改回 pending」来重置

第一版 `fresh` 夹具用 `UPDATE reward_items SET status='pending'` 清场，
顺手把 `on_hold` 的奖励也改成了 `pending`，导致「on_hold 不入单」这条口径被测试自己破坏掉
（RF-101 凭空生成了结算单）。改成「删空四张表后重新灌夹具」。

### 4. 断言器崩溃而不是失败

M7（调整不判重）第一版触发的是 `KeyError: ('2026-12','CH-002')` —— 交叉验证里
`pyk[k]` 在键不存在时直接抛异常。虽然也是非零退出，但说不清是哪条规则失效。
改成先算 `only_pg` / `only_py` / `diff` 三个集合，再断言三者都为空。

### 5. 时区：不能用 `AT TIME ZONE 'Asia/Shanghai'`

嵌入式 PostgreSQL（pgserver）不带头 tzdata，会报 `time zone not recognized`。
统一用固定偏移 `+08:00`（`timezone(timedelta(hours=8))`）；Asia/Shanghai 自 1991 年起
无夏令时，2026 年恒为 +08:00，两者等价。

## 两个平台的原始日志

- `report/windows_run.log` —— Windows 侧完整输出
- `report/ubuntu_run.log` —— Ubuntu 侧完整输出（原样传回，sha256 `406f084ee96fa497352c9d44aa9df79d63e1f6635c62fda58e1ce4032a2a93f7`，与虚拟机内文件逐字节一致）

> `report/` 是打包时的快照，按约定不参与 `SHA256SUMS.txt` 校验。
