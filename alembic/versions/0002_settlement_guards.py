"""给结算单加数据库级兜底：payable_fen 非负、carried_in 与 adjustments 可负

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-19

为什么要加 CHECK：
- payable_fen 是「本期实付」，业务上不可能为负（为负时按口径应结转为 0）；
  把它写成数据库约束，任何绕过任务的写入路径都会被拦住。
- amount_fen（明细行）与 adjustment_fen 可为负（负数冲回、负结转），所以不加非负约束，
  这里只补一个 generated_at 的索引，供按生成时间排查用。
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint("ck_stmt_payable_nonneg", "settlement_statements",
                              "payable_fen >= 0")
    op.create_index("ix_stmt_generated", "settlement_statements", ["generated_at"])


def downgrade() -> None:
    op.drop_index("ix_stmt_generated", table_name="settlement_statements")
    op.drop_constraint("ck_stmt_payable_nonneg", "settlement_statements",
                       type_="check")
