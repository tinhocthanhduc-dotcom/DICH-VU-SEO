"""Đội AI đợt 2: soát chéo bài (content_items.qc), tự đăng có hẹn giờ (team_tasks ready_at/notified_at/hold/data).

Revision ID: 0032
Revises: 0031
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("content_items", sa.Column("qc", JSONB, nullable=False, server_default="{}"))
    op.add_column("team_tasks", sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("team_tasks", sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("team_tasks", sa.Column("hold", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("team_tasks", sa.Column("data", JSONB, nullable=False, server_default="{}"))
    op.execute("update team_tasks set ready_at = now() where status = 'CHO_DUYET'")  # bắt đầu tính giờ từ lúc nâng cấp


def downgrade():
    for col in ("data", "hold", "notified_at", "ready_at"):
        op.drop_column("team_tasks", col)
    op.drop_column("content_items", "qc")
