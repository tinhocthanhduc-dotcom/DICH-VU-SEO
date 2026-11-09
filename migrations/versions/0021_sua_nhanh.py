"""Sửa nhanh ảnh web trong phiếu: vị trí, phóng, xoay ảnh và chỗ đặt logo.

Revision ID: 0021
Revises: 0020
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_projects", sa.Column("frame", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("media_projects", "frame")
