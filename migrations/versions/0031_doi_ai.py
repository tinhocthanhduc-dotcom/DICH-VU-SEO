"""Đội AI đợt 1: phiếu giao việc của Trưởng nhóm, bật/tạm dừng và hạn mức tuần theo khách.

Revision ID: 0031
Revises: 0030
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("team_on", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("clients", sa.Column("team_quota", JSONB, nullable=False, server_default="{}"))
    op.create_table(
        "team_tasks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("week_start", sa.Date, nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("ref", sa.String(40), nullable=False, server_default=""),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("reason", sa.Text, nullable=False, server_default=""),
        sa.Column("expected", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="GIAO"),
        sa.Column("note", sa.Text, nullable=False, server_default=""),
        sa.Column("due", sa.Date, nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "week_start", "kind", "ref", name="team_tasks_unique"),
    )


def downgrade():
    op.drop_table("team_tasks")
    op.drop_column("clients", "team_quota")
    op.drop_column("clients", "team_on")
