"""Nhắc việc Zalo theo từng người: users.zalo_chat_id.

Revision ID: 0056
Revises: 0055
"""
import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("zalo_chat_id", sa.String(40), nullable=False, server_default=""))


def downgrade():
    op.drop_column("users", "zalo_chat_id")
