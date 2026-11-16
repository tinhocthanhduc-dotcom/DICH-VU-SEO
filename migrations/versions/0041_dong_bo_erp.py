"""Đọc app quản lý (ERP) qua /marketing/v1: khóa nhận diện đơn ERP, trạng thái "chưa chốt", mốc đồng bộ.

Revision ID: 0041
Revises: 0040
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("erp_orders", sa.Column("erp_key", sa.String(30), nullable=False, server_default=""))
    op.create_index("erp_orders_erp_key", "erp_orders", ["client_id", "erp_key"], unique=True,
                    postgresql_where=sa.text("erp_key <> ''"))
    op.drop_constraint("erp_orders_status_check", "erp_orders", type_="check")
    op.create_check_constraint("erp_orders_status_check", "erp_orders",
                               "status in ('XAC_NHAN','HUY','HOAN','CHUA_CHOT')")
    op.create_table(
        "sync_state",
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("value", JSONB, nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table("sync_state")
    op.execute("delete from erp_orders where status = 'CHUA_CHOT'")
    op.drop_constraint("erp_orders_status_check", "erp_orders", type_="check")
    op.create_check_constraint("erp_orders_status_check", "erp_orders", "status in ('XAC_NHAN','HUY','HOAN')")
    op.drop_index("erp_orders_erp_key", "erp_orders")
    op.drop_column("erp_orders", "erp_key")
