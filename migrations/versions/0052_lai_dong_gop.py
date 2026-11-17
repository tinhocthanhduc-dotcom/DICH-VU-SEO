"""Lãi đóng góp theo chiến dịch: chi phí chiến dịch (Chủ nhập) + bảng tổng lãi do app quản lý tính.

Revision ID: 0052
Revises: 0049
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0052"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "campaign_costs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, nullable=False),
        sa.Column("campaign_id", sa.Integer, nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("spent_on", sa.Date, nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="campaign_costs_campaign", ondelete="CASCADE"),
        sa.CheckConstraint("amount >= 0", name="campaign_costs_amount"),
    )
    op.create_index("campaign_costs_campaign_idx", "campaign_costs", ["campaign_id"])
    op.create_table(
        "profit_snapshots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, nullable=False),
        sa.Column("campaign_id", sa.Integer, nullable=False),
        sa.Column("window_days", sa.Integer, nullable=False),
        sa.Column("window_start", sa.Date, nullable=False),
        sa.Column("window_end", sa.Date, nullable=False),
        sa.Column("orders", sa.Integer, nullable=False, server_default="0"),
        sa.Column("net_revenue", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("contribution_before_marketing", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("marketing_cost", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("ai_cost", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("contribution", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("missing", ARRAY(sa.String(20)), nullable=False, server_default="{}"),
        sa.Column("is_estimate", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("calc_version", sa.String(40), nullable=False, server_default=""),
        sa.Column("read_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="profit_snapshots_campaign", ondelete="CASCADE"),
        sa.UniqueConstraint("campaign_id", "window_days", name="profit_snapshots_window"),
    )


def downgrade():
    op.drop_table("profit_snapshots")
    op.drop_index("campaign_costs_campaign_idx", table_name="campaign_costs")
    op.drop_table("campaign_costs")
