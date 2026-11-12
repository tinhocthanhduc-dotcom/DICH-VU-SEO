"""Bộ ảnh sản phẩm: hồ sơ thông số theo sản phẩm (có nguồn, đã xác nhận chưa) và ô số thứ tự ảnh trong bộ.

Revision ID: 0029
Revises: 0028
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "product_sheets",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("product_ref", sa.String(30), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("url", sa.String(500), nullable=False, server_default=""),
        sa.Column("text", sa.Text, nullable=False, server_default=""),
        sa.Column("photo", sa.String(200), nullable=False, server_default=""),
        sa.Column("file_slug", sa.String(80), nullable=False, server_default=""),
        sa.Column("cta", sa.String(10), nullable=False, server_default="TU_VAN"),
        sa.Column("rows", JSONB, nullable=False, server_default="[]"),
        sa.Column("batch", sa.String(30), nullable=False, server_default=""),
        sa.Column("history", JSONB, nullable=False, server_default="[]"),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "product_ref", name="uq_product_sheet"),
    )
    op.add_column("media_projects", sa.Column("set_slot", sa.String(2), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("cta", sa.String(30), nullable=False, server_default=""))


def downgrade():
    op.drop_column("media_projects", "cta")
    op.drop_column("media_projects", "set_slot")
    op.drop_table("product_sheets")
