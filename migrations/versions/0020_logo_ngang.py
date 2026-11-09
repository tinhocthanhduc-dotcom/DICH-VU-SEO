"""Khối logo ngang và logo hãng cho mẫu Thông số sản phẩm.

Revision ID: 0020
Revises: 0019
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("brand_profiles", sa.Column("short_name", sa.String(60), nullable=False, server_default=""))
    op.add_column("brand_profiles", sa.Column("tagline", sa.String(80), nullable=False, server_default=""))
    op.add_column("brand_profiles", sa.Column("maker_logos", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("brand_profiles", "maker_logos")
    op.drop_column("brand_profiles", "tagline")
    op.drop_column("brand_profiles", "short_name")
