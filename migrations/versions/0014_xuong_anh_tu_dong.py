"""Xưởng ảnh tự động (Đợt A): việc chữ của máy AI trên phiếu (lập kế hoạch, soát ảnh), số lượt tự vẽ lại, kết quả soát.

Revision ID: 0014
Revises: 0013
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_projects", sa.Column("ai_task", sa.String(10), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("ai_status", sa.String(10), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("ai_changed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("media_projects", sa.Column("ai_error", sa.String(500), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("ai_tries", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("media_projects", sa.Column("qc", JSONB(), nullable=False, server_default="{}"))
    op.create_index("ix_media_projects_ai_status", "media_projects", ["ai_status"])


def downgrade():
    op.drop_index("ix_media_projects_ai_status", "media_projects")
    for col in ("qc", "ai_tries", "ai_error", "ai_changed_at", "ai_status", "ai_task"):
        op.drop_column("media_projects", col)
