"""Nối kênh YouTube để tự đăng video ngắn (Shorts) đã duyệt (14/12/2026): bảng youtube_connections.

Rollback: alembic downgrade 0080 (xóa bảng youtube_connections; video đã đăng lên YouTube vẫn giữ link trong
short_videos.posts, chỉ mất kết nối, muốn tự đăng lại thì kết nối YouTube lại).

Revision ID: 0081
Revises: 0080
"""
import sqlalchemy as sa
from alembic import op

revision = "0081"
down_revision = "0080"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "youtube_connections",
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("oauth_client_id", sa.String(120), nullable=False),
        sa.Column("oauth_secret_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("refresh_token_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("oauth_state", sa.String(64), nullable=False, server_default=""),
        sa.Column("google_email", sa.String(200), nullable=False, server_default=""),
        sa.Column("channel_id", sa.String(40), nullable=False, server_default=""),
        sa.Column("channel_title", sa.String(200), nullable=False, server_default=""),
        sa.Column("privacy", sa.String(10), nullable=False, server_default="public"),
        sa.Column("status", sa.String(10), nullable=False, server_default="CHUA_NOI"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("connected_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("youtube_connections")
