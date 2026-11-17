"""Trợ lý phân tích (PR 2): phiếu chấm chiến dịch cuối kỳ (campaigns.review).

Revision ID: 0054
Revises: 0053
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("campaigns", sa.Column("review", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("campaigns", "review")
