"""Hàng chờ nhờ Codex trên Z2 vẽ ảnh nền.

Revision ID: 0006
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0006"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "image_jobs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("content_id", sa.Integer, sa.ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("template", sa.String(20), nullable=False),
        sa.Column("sizes", ARRAY(sa.String(10)), nullable=False),
        sa.Column("tag", sa.String(60), nullable=False, server_default=""),
        sa.Column("headline", sa.String(200), nullable=False),
        sa.Column("subline", sa.String(300), nullable=False, server_default=""),
        sa.Column("show_phone", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="QUEUED"),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status in ('QUEUED','RUNNING','FAILED')", name="image_jobs_status_check"),
    )
    op.create_index("image_jobs_queue", "image_jobs", ["status", "changed_at"])
    op.create_index("image_jobs_content", "image_jobs", ["content_id"])


def downgrade():
    op.drop_table("image_jobs")
