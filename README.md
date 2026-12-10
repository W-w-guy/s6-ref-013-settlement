# 会员空间平台 · 月度结算单生成：截止时间、起付线与结转

本包为「月度结算单生成」交付物：结算单生成任务（每月 1 日 03:00 生成上一自然月，支持 --period 重跑）、两张核心表与两份 Alembic 迁移、起付线与结转逻辑（低于起付线或为负则本期付 0、全额结转，并生成 carry_forward 明细行）、draft 重跑幂等（删 draft 重建并把奖励释放回 pending，已 confirmed 的不受影响）、同一笔奖励/调整只被一张结算单使用、19 个 pytest 与 32 条 AC 断言。全部断言跑在真 PostgreSQL 16 上，并用一套 Python 独立实现做交叉验证。

## 一条命令复跑

```
python tools/gen.py             # 重新生成 docs/ 下全部交付物
python tools/verify.py          # 逐条断言 AC（33 条），任何一条失败即非零退出
python -m pytest tests -q       # 用例逐条比对 CSV 期望值
python tools/mutate.py          # 变异测试：改坏引擎 7 处，每处都必须让 verify 变红
python tools/build_docs.py      # 由实跑结果重生成 README / DATA_PROVENANCE / ACCEPTANCE
python tools/make_zip.py        # 打包 + SHA256SUMS
```

## 环境依赖

- Python 3.11+（已在 3.11.7 与 3.12.3 实跑）。
- **必需**：`sqlalchemy>=2`、`alembic`、`psycopg2-binary`（或 psycopg 3）。
- **必需**：一个真 PostgreSQL 16。两种接法任选其一：
-   · 设 `SETTLE2967_DSN`（或 `DATABASE_URL`）指向已有实例；
-   · 不设就自动用 `pgserver`（pip 包，随附 PostgreSQL 二进制）起内嵌实例，数据目录在临时目录、退出即弃。
- Ubuntu 实测做法：`docker run -d --name pg3057 -e POSTGRES_PASSWORD=pg3057 -p 55432:5432 postgres:16-alpine` 后 export DSN。

## 目录

| 路径 | 内容 |
| --- | --- |
| `pkg/engine.py` | 业务规则引擎 + 示例定义 + 情形编号 |
| `pkg/render.py` | 逐例 Markdown 渲染 |
| `pkg/settlement.py` | 结算单生成任务：算边界、删 draft 重建、汇总奖励与调整、取上期结转、写单与明细、标记 settled |
| `pkg/engine.py` | 口径常量（起付线/时区偏移/生成时点/各条开关）+ 虚构奖励与调整 + 手算期望 |
| `pkg/schema.py` | 四张表的 SQLAlchemy 模型（含 payable_fen >= 0 的 CHECK 与唯一约束） |
| `pkg/db.py` | 真 PostgreSQL 连接与建库/灌数/查询（pgserver 内嵌或外部 DSN） |
| `pkg/pycalc.py` | Python 侧独立实现（不走 SQL），用于与任务交叉验证 |
| `alembic/` | 两份迁移：0001 建四张表、0002 补 payable 非负 CHECK 与 generated_at 索引 |
| `tests/` | 19 个 pytest 用例，覆盖工单点名的四条 AC 与若干口径边界 |
| `data/statements_snapshot.csv` | 真跑到库里之后导出的结算单快照（12 列） |
| `docs/rules.md` | 结算口径逐条说明（工单未写死处在此定死） |
| `docs/table_mapping.md` | 表结构映射与上下游对接点 |
| `docs/settlements.md` | 逐例手算对照说明 |
| `tools/verify.py` | AC 断言器（33 条，非零退出可接 CI） |
| `tools/mutate.py` | 变异测试（7 处） |
| `tools/pii_scan.py` | PII 扫描（手机 / 邮箱 / 身份证 / 银行卡） |
| `report/` | 本次双平台实跑日志（打包时快照，不参与校验和） |

## 口径说明

- 每月 1 日 03:00（固定偏移 +08:00）生成上一自然月的结算单；generated_at 由 period 算出而非 now()，保证可复现。
- 统计边界：reward_items.earned_at <= 期末（最后一天 23:59:59）；reward_adjustments.approved_at <= 期末且 status=approved。
- 只有 status=pending 的奖励入单；on_hold 不入；已被别的结算单 settle 的也不再入。
- 调整允许为负（负数冲回），只有 approved 的参与。
- 同一笔调整只被一张结算单使用：若已出现在「期次早于本期」的结算单明细里，本期不再计入。
- carried_in_fen = 同一收款方期次更早的最新一张结算单的结转额（结转额 = gross+adjustment+carried_in-payable，可正可负）。
- payable = gross + adjustment + carried_in；低于起付线 10000 分或为负 → 本期付 0、全额结转并生成 carry_forward 行；否则照付、结转 0。
- withheld_tax_fen 初始 0（财务后录），net_fen = payable_fen - withheld_tax_fen。
- 本期既无新奖励也无新调整的收款方不生成结算单（只有上期结转不构成开单理由）。
- 重跑：该期 draft 结算单删除重建，删除时把它占用的奖励释放回 pending；已 confirmed 的一律不碰。
- settlement_statements 上有 (payee_type, payee_id, period) 唯一约束，数据库层面保证每收款方每期最多一张。
- alembic.ini 保持纯 ASCII：Alembic 用系统 locale 读该文件，中文注释会让 upgrade 在跑迁移前就 UnicodeDecodeError。

## 第三方资源与许可

| 资源 | 版本/来源 | 许可 |
| --- | --- | --- |
| PostgreSQL | Windows 16.2（pgserver 内嵌）/ Ubuntu 16.16（docker postgres:16-alpine） | PostgreSQL License |
| SQLAlchemy | 2.1.9（两侧同版本） | MIT |
| Alembic | 1.20.1（两侧同版本） | MIT |
| psycopg2-binary | 2.9.13（两侧同版本） | LGPL with exceptions |
| pgserver | 0.1.4（仅 Windows 侧用于起内嵌 PG） | MIT |

第三方资源仅用于生成交付物，不改变上述任何判定口径；其许可见包内 `data/fonts/OFL.txt`（字体）等随附文件。

## 复跑的两种模式

- `python tools/verify.py` —— 完整模式：32 条断言全部真跑（含 Alembic upgrade/downgrade、真 SQL 查询、真跑 pytest 子进程）。本单没有可跳过的断言，缺数据库会直接失败而不是静默跳过。
- `python -m pytest tests -v` —— 19 个用例，同样必须连真库。
- `python -m alembic upgrade head` / `downgrade base` —— 可直接在包内独立执行，不依赖 verify。
- `python -m pkg.settlement --period 2026-11` —— 手动重跑某期（任务入口）。
