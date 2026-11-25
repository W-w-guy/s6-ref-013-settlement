"""建结算相关四张表：奖励、调整、结算单、结算单明细

Revision ID: 0001
Revises:
Create Date: 2026-11-19

金额一律 BIGINT 存「分」；业务表统一含 id(UUID)/org_id/site_id/created_by/created_at/
updated_at/deleted_at。
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def _common():
    return [
        sa.Column("org_id", UUID, nullable=False),
        sa.Column("site_id", UUID),
        sa.Column("created_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", UUID),
        sa.Column("updated_at", TS, server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", TS),
    ]


def upgrade() -> None:
    op.create_table(
        "reward_items",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("payee_type", sa.String(16), nullable=False),
        sa.Column("payee_id", sa.String(32), nullable=False),
        sa.Column("reward_no", sa.String(32), nullable=False),
        sa.Column("amount_fen", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("earned_at", TS, nullable=False),
        sa.Column("settled_statement_id", UUID),
        sa.Column("description", sa.String(200), nullable=False, server_default=""),
        *_common(),
        sa.UniqueConstraint("reward_no", name="uk_reward_no"),
    )
    op.create_index("ix_reward_payee", "reward_items",
                    ["payee_type", "payee_id", "status"])
    op.create_index("ix_reward_earned", "reward_items", ["earned_at"])

    op.create_table(
        "reward_adjustments",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("payee_type", sa.String(16), nullable=False),
        sa.Column("payee_id", sa.String(32), nullable=False),
        sa.Column("adjust_no", sa.String(32), nullable=False),
        sa.Column("amount_fen", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("approved_at", TS),
        sa.Column("description", sa.String(200), nullable=False, server_default=""),
        *_common(),
        sa.UniqueConstraint("adjust_no", name="uk_adjust_no"),
    )
    op.create_index("ix_adj_payee", "reward_adjustments",
                    ["payee_type", "payee_id", "status"])

    op.create_table(
        "settlement_statements",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("payee_type", sa.String(16), nullable=False),
        sa.Column("payee_id", sa.String(32), nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("gross_fen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("adjustment_fen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("carried_in_fen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("payable_fen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("withheld_tax_fen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("net_fen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("generated_at", TS, nullable=False),
        *_common(),
        sa.UniqueConstraint("payee_type", "payee_id", "period",
                            name="uk_statement_period"),
    )
    op.create_index("ix_stmt_period", "settlement_statements", ["period", "status"])

    op.create_table(
        "settlement_lines",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("statement_id", UUID,
                  sa.ForeignKey("settlement_statements.id"), nullable=False),
        sa.Column("line_type", sa.String(16), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("amount_fen", sa.BigInteger, nullable=False),
        sa.Column("description", sa.String(200), nullable=False, server_default=""),
        *_common(),
    )
    op.create_index("ix_line_stmt", "settlement_lines", ["statement_id"])
    op.create_index("ix_line_type", "settlement_lines", ["line_type"])


def downgrade() -> None:
    op.drop_table("settlement_lines")
    op.drop_table("settlement_statements")
    op.drop_table("reward_adjustments")
    op.drop_table("reward_items")
