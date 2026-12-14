"""Nối tài khoản TikTok để gửi video ngắn đã duyệt vào hộp thư TikTok (14/12/2026): bảng tiktok_connections.

Rollback: alembic downgrade 0081 (xóa bảng tiktok_connections; video đã gửi/đã đăng vẫn giữ link trong
short_videos.posts và dấu trong bảng actions, chỉ mất kết nối, muốn gửi lại thì kết nối TikTok lại).

Revision ID: 0082
Revises: 0081
"""
import sqlalchemy as sa
from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tiktok_connections",
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("client_key", sa.String(64), nullable=False),
        sa.Column("client_secret_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("access_token_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_token_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("oauth_state", sa.String(64), nullable=False, server_default=""),
        sa.Column("open_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("display_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("username", sa.String(60), nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="CHUA_NOI"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("connected_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("tiktok_connections")
