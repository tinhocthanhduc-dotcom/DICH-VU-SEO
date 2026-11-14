"""Bài trên web có thêm danh mục sản phẩm (web_items.kind = 'product_cat') để quét trùng với mô tả danh mục.

Revision ID: 0033
Revises: 0032
"""
import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("web_items", "kind", type_=sa.String(20), existing_type=sa.String(10), existing_nullable=False)
    op.drop_constraint("web_items_kind_check", "web_items", type_="check")
    op.create_check_constraint("web_items_kind_check", "web_items", "kind in ('post','page','product','product_cat')")


def downgrade():
    op.execute("DELETE FROM web_items WHERE kind = 'product_cat'")
    op.drop_constraint("web_items_kind_check", "web_items", type_="check")
    op.create_check_constraint("web_items_kind_check", "web_items", "kind in ('post','page','product')")
    op.alter_column("web_items", "kind", type_=sa.String(10), existing_type=sa.String(20), existing_nullable=False)
