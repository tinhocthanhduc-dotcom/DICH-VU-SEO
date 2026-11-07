"""Chọn máy viết bài (Codex hoặc Claude trên Z2) theo khách và theo bài; tự viết khi lên lịch.

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("ai_writer", sa.String(10), nullable=False, server_default="CODEX"))
    op.add_column("clients", sa.Column("auto_write", sa.Boolean, nullable=False, server_default=sa.true()))
    op.create_check_constraint("clients_ai_writer_check", "clients", "ai_writer in ('CODEX','CLAUDE')")
    op.add_column("content_items", sa.Column("ai_writer", sa.String(10), nullable=True))
    op.create_check_constraint("content_ai_writer_check", "content_items",
                               "ai_writer is null or ai_writer in ('CODEX','CLAUDE')")


def downgrade():
    op.drop_constraint("content_ai_writer_check", "content_items")
    op.drop_column("content_items", "ai_writer")
    op.drop_constraint("clients_ai_writer_check", "clients")
    op.drop_column("clients", "auto_write")
    op.drop_column("clients", "ai_writer")
