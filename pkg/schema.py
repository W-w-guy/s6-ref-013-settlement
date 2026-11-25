# -*- coding: utf-8 -*-
"""结算相关表的 SQLAlchemy 模型（2.x 风格 declarative）。

业务表统一含 id(UUID) / org_id / site_id / created_by / created_at / updated_at / deleted_at，
金额一律 BIGINT 存「分」。两张核心表按工单原文的列清单建。
"""
from sqlalchemy import (BigInteger, CheckConstraint, Column, DateTime, ForeignKey,
                        Index, String, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base

Base = declarative_base()

NOW = text("now()")


class Mixin:
    """公共字段（业务表统一约定）。"""
    org_id = Column(UUID(as_uuid=True), nullable=False)
    site_id = Column(UUID(as_uuid=True))
    created_at = Column(DateTime(timezone=True), server_default=NOW, nullable=False)
    created_by = Column(UUID(as_uuid=True))
    updated_at = Column(DateTime(timezone=True), server_default=NOW, nullable=False)
    deleted_at = Column(DateTime(timezone=True))


class RewardItem(Base, Mixin):
    """奖励明细。status: pending / on_hold / settled。"""
    __tablename__ = "reward_items"

    id = Column(UUID(as_uuid=True), primary_key=True)
    payee_type = Column(String(16), nullable=False)
    payee_id = Column(String(32), nullable=False)
    reward_no = Column(String(32), nullable=False)
    amount_fen = Column(BigInteger, nullable=False)
    status = Column(String(16), nullable=False, server_default="pending")
    earned_at = Column(DateTime(timezone=True), nullable=False)
    settled_statement_id = Column(UUID(as_uuid=True))
    description = Column(String(200), nullable=False, server_default="")

    __table_args__ = (
        Index("ix_reward_payee", "payee_type", "payee_id", "status"),
        Index("ix_reward_earned", "earned_at"),
        UniqueConstraint("reward_no", name="uk_reward_no"),
    )


class RewardAdjustment(Base, Mixin):
    """奖励调整。amount_fen 可为负；status: pending / approved。"""
    __tablename__ = "reward_adjustments"

    id = Column(UUID(as_uuid=True), primary_key=True)
    payee_type = Column(String(16), nullable=False)
    payee_id = Column(String(32), nullable=False)
    adjust_no = Column(String(32), nullable=False)
    amount_fen = Column(BigInteger, nullable=False)
    status = Column(String(16), nullable=False, server_default="pending")
    approved_at = Column(DateTime(timezone=True))
    description = Column(String(200), nullable=False, server_default="")

    __table_args__ = (
        Index("ix_adj_payee", "payee_type", "payee_id", "status"),
        UniqueConstraint("adjust_no", name="uk_adjust_no"),
    )


class SettlementStatement(Base, Mixin):
    """结算单。每个收款方每期最多一张。"""
    __tablename__ = "settlement_statements"

    id = Column(UUID(as_uuid=True), primary_key=True)
    payee_type = Column(String(16), nullable=False)
    payee_id = Column(String(32), nullable=False)
    period = Column(String(7), nullable=False)
    gross_fen = Column(BigInteger, nullable=False, server_default="0")
    adjustment_fen = Column(BigInteger, nullable=False, server_default="0")
    carried_in_fen = Column(BigInteger, nullable=False, server_default="0")
    payable_fen = Column(BigInteger, nullable=False, server_default="0")
    withheld_tax_fen = Column(BigInteger, nullable=False, server_default="0")
    net_fen = Column(BigInteger, nullable=False, server_default="0")
    status = Column(String(16), nullable=False, server_default="draft")
    generated_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("payee_type", "payee_id", "period", name="uk_statement_period"),
        Index("ix_stmt_period", "period", "status"),
        # 数据库级兜底：payable_fen 是「本期实付」，业务上不可能为负
        CheckConstraint("payable_fen >= 0", name="ck_stmt_payable_nonneg"),
    )


class SettlementLine(Base, Mixin):
    """结算单明细行。line_type: reward / adjustment / carry_forward。"""
    __tablename__ = "settlement_lines"

    id = Column(UUID(as_uuid=True), primary_key=True)
    statement_id = Column(UUID(as_uuid=True),
                          ForeignKey("settlement_statements.id"), nullable=False)
    line_type = Column(String(16), nullable=False)
    source_id = Column(String(64), nullable=False)
    amount_fen = Column(BigInteger, nullable=False)
    description = Column(String(200), nullable=False, server_default="")

    __table_args__ = (
        Index("ix_line_stmt", "statement_id"),
        Index("ix_line_type", "line_type"),
    )
