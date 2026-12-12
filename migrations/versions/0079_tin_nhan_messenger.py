"""Tự trả lời tin nhắn Messenger của Page (12/12/2026): bảng facebook_messages + nút tắt riêng trên facebook_connections.

Revision ID: 0079
Revises: 0078
"""
import sqlalchemy as sa
from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("facebook_connections", sa.Column("auto_reply_messages", sa.Boolean, nullable=False,
                                                    server_default=sa.true()))
    op.add_column("facebook_connections", sa.Column("messages_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("facebook_connections", sa.Column("messages_error", sa.Text, nullable=False, server_default=""))
    op.create_table(
        "facebook_messages",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("conv_id", sa.String(80), nullable=False, index=True),
        sa.Column("psid", sa.String(40), nullable=False, server_default=""),
        sa.Column("last_mid", sa.String(120), nullable=False, unique=True),
        sa.Column("author", sa.String(120), nullable=False, server_default=""),
        sa.Column("message", sa.Text, nullable=False, server_default=""),
        sa.Column("history", sa.Text, nullable=False, server_default=""),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="CHO_MAY"),
        sa.Column("kind", sa.String(12), nullable=False, server_default=""),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("reply", sa.Text, nullable=False, server_default=""),
        sa.Column("reply_mid", sa.String(120), nullable=False, server_default=""),
        sa.Column("replied_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lead_id", sa.Integer, nullable=True),
        sa.Column("ai_tries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ai_error", sa.Text, nullable=False, server_default=""),
        sa.Column("ai_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["client_id", "lead_id"], ["leads.client_id", "leads.id"],
                                name="facebook_messages_lead_cung_khach", ondelete="SET NULL (lead_id)"),
    )


def downgrade():
    op.drop_table("facebook_messages")
    op.drop_column("facebook_connections", "messages_error")
    op.drop_column("facebook_connections", "messages_checked_at")
    op.drop_column("facebook_connections", "auto_reply_messages")
