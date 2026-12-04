"""Nhập bài từ cuộc trò chuyện ChatGPT (04/12/2026): lưu link chia sẻ và toàn văn cuộc chat để máy viết lọc kết luận.

Revision ID: 0071
Revises: 0070
"""
import sqlalchemy as sa
from alembic import op

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("content_items", sa.Column("chat_url", sa.String(500), nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("chat_source", sa.Text(), nullable=False, server_default=""))


def downgrade():
    op.drop_column("content_items", "chat_source")
    op.drop_column("content_items", "chat_url")
