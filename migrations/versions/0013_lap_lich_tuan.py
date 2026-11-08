"""Tự lập lịch: số bài web mỗi tuần của từng khách (0 là tắt).

Revision ID: 0013
Revises: 0012
"""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("weekly_posts", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    op.drop_column("clients", "weekly_posts")
