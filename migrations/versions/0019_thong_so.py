"""Mẫu ảnh Thông số sản phẩm: các ô thông số và hãng của phiếu Xưởng ảnh.

Revision ID: 0019
Revises: 0018
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_projects", sa.Column("specs", JSONB, nullable=False, server_default="[]"))
    op.add_column("media_projects", sa.Column("maker", sa.String(40), nullable=False, server_default=""))


def downgrade():
    op.drop_column("media_projects", "maker")
    op.drop_column("media_projects", "specs")
