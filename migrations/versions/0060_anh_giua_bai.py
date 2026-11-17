"""Tự vẽ ảnh giữa bài: việc vẽ ảnh nhớ chỗ [ẢNH: ...] để vẽ xong thay đúng dòng đó.

Revision ID: 0060
Revises: 0059
"""
import sqlalchemy as sa
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("image_jobs", sa.Column("slot", sa.String(300), nullable=False, server_default=""))


def downgrade():
    op.drop_column("image_jobs", "slot")
