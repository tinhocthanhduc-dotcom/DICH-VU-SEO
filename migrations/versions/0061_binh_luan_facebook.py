"""Tự trả lời bình luận Facebook: bảng facebook_comments + nút tắt trên facebook_connections.

Revision ID: 0061
Revises: 0060
"""
import sqlalchemy as sa
from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("facebook_connections", sa.Column("auto_reply", sa.Boolean, nullable=False, server_default=sa.true()))
    op.add_column("facebook_connections", sa.Column("comments_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("facebook_connections", sa.Column("comments_error", sa.Text, nullable=False, server_default=""))
    op.create_table(
        "facebook_comments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("comment_id", sa.String(80), nullable=False, unique=True),
        sa.Column("post_id", sa.String(80), nullable=False, server_default=""),
        sa.Column("post_text", sa.Text, nullable=False, server_default=""),
        sa.Column("author", sa.String(120), nullable=False, server_default=""),
        sa.Column("message", sa.Text, nullable=False, server_default=""),
        sa.Column("commented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="CHO_MAY"),
        sa.Column("kind", sa.String(12), nullable=False, server_default=""),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("reply", sa.Text, nullable=False, server_default=""),
        sa.Column("reply_id", sa.String(80), nullable=False, server_default=""),
        sa.Column("replied_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ai_tries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ai_error", sa.Text, nullable=False, server_default=""),
        sa.Column("ai_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table("facebook_comments")
    op.drop_column("facebook_connections", "comments_error")
    op.drop_column("facebook_connections", "comments_checked_at")
    op.drop_column("facebook_connections", "auto_reply")
