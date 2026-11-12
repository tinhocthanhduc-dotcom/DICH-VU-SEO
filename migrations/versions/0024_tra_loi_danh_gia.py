"""Trả lời đánh giá Google: người dán đánh giá, máy AI trên Z2 soạn câu trả lời, người duyệt.

Revision ID: 0024
Revises: 0023
"""
import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "review_replies",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("author", sa.String(120), nullable=False, server_default=""),
        sa.Column("stars", sa.Integer, nullable=False),
        sa.Column("review_text", sa.Text, nullable=False, server_default=""),
        sa.Column("reply", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="CHO_MAY"),
        sa.Column("ai_tries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ai_error", sa.Text, nullable=False, server_default=""),
        sa.Column("ai_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_table("review_replies")
