"""Hàng chờ cho Codex trên Z2 viết bài.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("content_items", sa.Column("ai_status", sa.String(10), nullable=True))
    op.add_column("content_items", sa.Column("ai_error", sa.Text, nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("ai_changed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("content_ai_status_check", "content_items",
                               "ai_status is null or ai_status in ('QUEUED','RUNNING','FAILED')")
    op.create_index("content_ai_queue", "content_items", ["ai_status"], postgresql_where=sa.text("ai_status is not null"))
    op.create_table(
        "worker_heartbeats",
        sa.Column("name", sa.String(50), primary_key=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("worker_heartbeats")
    op.drop_index("content_ai_queue", "content_items")
    op.drop_constraint("content_ai_status_check", "content_items")
    for c in ("ai_changed_at", "ai_error", "ai_status"):
        op.drop_column("content_items", c)
