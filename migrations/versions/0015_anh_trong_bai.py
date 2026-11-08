"""Ảnh trong bài: người chọn ảnh đại diện cho bài (ảnh đăng kèm hoặc ảnh Thư viện).

Revision ID: 0015
Revises: 0014
"""
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("content_items", sa.Column("featured_ref", sa.String(30), nullable=False, server_default=""))


def downgrade():
    op.drop_column("content_items", "featured_ref")
