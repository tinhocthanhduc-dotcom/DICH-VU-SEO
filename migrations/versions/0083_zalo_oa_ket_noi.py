"""Nối Zalo OA để tự đăng video ngắn đã duyệt thành bài viết video trên OA (14/12/2026): bảng zalo_oa_connections.

Rollback: alembic downgrade 0082 (xóa bảng zalo_oa_connections; bài đã đăng lên OA vẫn giữ link trong
short_videos.posts, chỉ mất kết nối, muốn đăng lại thì kết nối Zalo OA lại).

Revision ID: 0083
Revises: 0082
"""
import sqlalchemy as sa
from alembic import op

revision = "0083"
down_revision = "0082"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "zalo_oa_connections",
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("app_id", sa.String(40), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("access_token_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_token_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("oauth_state", sa.String(64), nullable=False, server_default=""),
        sa.Column("code_verifier_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("verify_file", sa.String(120), nullable=False, server_default=""),
        sa.Column("verify_body", sa.Text(), nullable=False, server_default=""),
        sa.Column("oa_id", sa.String(40), nullable=False, server_default=""),
        sa.Column("oa_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="CHUA_NOI"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("connected_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("zalo_oa_connections")
