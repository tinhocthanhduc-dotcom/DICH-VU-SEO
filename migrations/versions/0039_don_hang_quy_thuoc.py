"""Growth OS Đợt 3 (D3-8): đơn / báo giá từ ERP (nhập tay hoặc CSV tới khi nối ERP) + quy thuộc 4 mức.

- erp_orders: KHÔNG có giá vốn, KHÔNG có SĐT/tên khách (chỉ mã băm). Một mã ERP một dòng; mã đơn web/sàn chống đếm đôi.
- attributions: mỗi đơn một dòng (mức A/B/C/D), tổng tỷ trọng ≤ 1.

Revision ID: 0039
Revises: 0038
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "erp_orders",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ext_id", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("order_date", sa.Date, nullable=False),
        sa.Column("customer_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("net_revenue", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("refunded", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("source", sa.String(12), nullable=False, server_default=""),
        sa.Column("campaign_code", sa.String(24), nullable=False, server_default=""),
        sa.Column("lead_code", sa.String(16), nullable=False, server_default=""),
        sa.Column("web_order_ref", sa.String(60), nullable=False, server_default=""),
        sa.Column("replaces_quote", sa.String(40), nullable=False, server_default=""),
        sa.Column("lines", JSONB, nullable=False, server_default="[]"),
        sa.Column("source_system", sa.String(8), nullable=False, server_default="TAY"),
        sa.Column("by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "ext_id", name="erp_orders_ext"),
        sa.CheckConstraint("kind in ('BAO_GIA','DON')", name="erp_orders_kind_check"),
        sa.CheckConstraint("status in ('XAC_NHAN','HUY','HOAN')", name="erp_orders_status_check"),
        sa.CheckConstraint("net_revenue >= 0 and refunded >= 0", name="erp_orders_money_check"),
    )
    op.create_index("erp_orders_web_ref", "erp_orders", ["client_id", "web_order_ref"], unique=True,
                    postgresql_where=sa.text("web_order_ref <> ''"))
    op.create_index("ix_erp_orders_client_date", "erp_orders", ["client_id", "order_date"])
    op.create_table(
        "attributions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("erp_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("campaign_id", sa.Integer, sa.ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True),
        sa.Column("channel", sa.String(12), nullable=False, server_default=""),
        sa.Column("level", sa.String(12), nullable=False),
        sa.Column("rule", sa.String(40), nullable=False, server_default=""),
        sa.Column("evidence", JSONB, nullable=False, server_default="{}"),
        sa.Column("share", sa.Float, nullable=False, server_default="1"),
        sa.CheckConstraint("level in ('A_TRUC_TIEP','B_QUY_TAC','C_KENH','D_CHUA_RO')", name="attributions_level_check"),
        sa.CheckConstraint("share > 0 and share <= 1", name="attributions_share_check"),
        sa.CheckConstraint("campaign_id is null or level in ('A_TRUC_TIEP','B_QUY_TAC')",
                           name="attributions_campaign_level_check"),
    )
    op.create_index("ix_attributions_order", "attributions", ["order_id"])
    op.create_index("ix_attributions_campaign", "attributions", ["campaign_id"])


def downgrade():
    op.drop_table("attributions")
    op.drop_table("erp_orders")
