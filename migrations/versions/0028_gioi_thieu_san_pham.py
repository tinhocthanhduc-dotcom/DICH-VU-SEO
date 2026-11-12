"""Bài giới thiệu sản phẩm: bài gắn với một sản phẩm trên web (ID, trang đích, mục đích, thông số đã kiểm),
sản phẩm lấy về có mã SKU và thông số.

Revision ID: 0028
Revises: 0027
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("web_items", sa.Column("sku", sa.String(100), nullable=False, server_default=""))
    op.add_column("web_items", sa.Column("specs", postgresql.JSONB, nullable=False, server_default="[]"))
    op.add_column("content_items", sa.Column("purpose", sa.String(15), nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("product_ref", sa.String(30), nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("target_url", sa.String(1000), nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("product_data", postgresql.JSONB, nullable=False, server_default="{}"))
    op.add_column("content_items", sa.Column("specs", postgresql.JSONB, nullable=False, server_default="[]"))
    op.add_column("content_items", sa.Column("maker", sa.String(40), nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("specs_checked", sa.Boolean, nullable=False, server_default=sa.false()))
    op.create_index("content_items_product_ref", "content_items", ["client_id", "product_ref"])


def downgrade():
    op.drop_index("content_items_product_ref", "content_items")
    for col in ("specs_checked", "maker", "specs", "product_data", "target_url", "product_ref", "purpose"):
        op.drop_column("content_items", col)
    op.drop_column("web_items", "specs")
    op.drop_column("web_items", "sku")
