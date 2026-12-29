"""Bộ ảnh chỉ làm cho máy in (anh Tuấn 29/12/2026): lưu danh mục sản phẩm trên web (web_items.categories, tên danh mục
WooCommerce) để máy biết sản phẩm nào là máy in. Lần đồng bộ web kế tiếp tự điền.

Rollback: alembic downgrade 0088 (bỏ cột; máy đoán máy in theo tên sản phẩm).

Revision ID: 0089
Revises: 0088
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("web_items", sa.Column("categories", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")))


def downgrade():
    op.drop_column("web_items", "categories")
