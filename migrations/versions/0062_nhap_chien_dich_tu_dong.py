"""Tự tạo nháp chiến dịch từ Cơ hội bán: cột campaigns.auto ghi đề xuất gốc, bài, bộ ảnh đi kèm.

Revision ID: 0062
Revises: 0061
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("campaigns", sa.Column("auto", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))


def downgrade():
    op.drop_column("campaigns", "auto")
