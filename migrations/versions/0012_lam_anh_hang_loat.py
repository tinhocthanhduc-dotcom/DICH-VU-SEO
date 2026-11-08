"""Làm ảnh hàng loạt: đánh dấu phiếu cùng một lô để xem tiến độ và duyệt, thay lên web cả lô.

Revision ID: 0012
Revises: 0011
"""
import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_projects", sa.Column("batch", sa.String(30), nullable=False, server_default=""))
    op.create_index("ix_media_projects_batch", "media_projects", ["batch"])


def downgrade():
    op.drop_index("ix_media_projects_batch", "media_projects")
    op.drop_column("media_projects", "batch")
