"""Chuẩn SEO bài cũ: lưu bản cũ (tiêu đề, nội dung, tóm tắt, ảnh đại diện) trước khi thay để hoàn tác được trong app.

Revision ID: 0026
Revises: 0025
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("content_items", sa.Column("update_backup", postgresql.JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("content_items", "update_backup")
