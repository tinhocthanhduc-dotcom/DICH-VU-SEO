"""Xử lý bài trùng chủ đề: bảng dup_fixes (cặp bài, cách xử lý AI chọn, bài viết lại, chuyển hướng 301).

Revision ID: 0063
Revises: 0062
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dup_fixes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("pair_key", sa.String(60), nullable=False),
        sa.Column("a_ref", sa.String(30), nullable=False),
        sa.Column("b_ref", sa.String(30), nullable=False),
        sa.Column("a_title", sa.String(500), nullable=False, server_default=""),
        sa.Column("b_title", sa.String(500), nullable=False, server_default=""),
        sa.Column("a_link", sa.String(1000), nullable=False, server_default=""),
        sa.Column("b_link", sa.String(1000), nullable=False, server_default=""),
        sa.Column("similarity", sa.Float, nullable=False, server_default="0"),
        sa.Column("query", sa.String(300), nullable=False, server_default=""),
        sa.Column("strong_ref", sa.String(30), nullable=False, server_default=""),
        sa.Column("action", sa.String(10), nullable=False, server_default=""),
        sa.Column("reason", sa.Text, nullable=False, server_default=""),
        sa.Column("new_angle", sa.Text, nullable=False, server_default=""),
        sa.Column("decided_by", sa.String(100), nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="CHO_AI"),
        sa.Column("ai_by", sa.String(10), nullable=False, server_default=""),
        sa.Column("ai_error", sa.Text, nullable=False, server_default=""),
        sa.Column("ai_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_id", sa.Integer, nullable=True),
        sa.Column("redirect", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("week_start", sa.Date, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "pair_key", name="dup_fixes_pair"),
    )


def downgrade():
    op.drop_table("dup_fixes")
