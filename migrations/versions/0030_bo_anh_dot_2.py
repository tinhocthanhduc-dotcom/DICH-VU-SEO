"""Bộ ảnh sản phẩm đợt 2: nội dung ảnh 02 (điểm cổng), 04 (chọn mua), 05 (mực) trong hồ sơ, bản chép trên phiếu.

Revision ID: 0030
Revises: 0029
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("product_sheets", sa.Column("extra", JSONB, nullable=False, server_default="{}"))
    op.add_column("media_projects", sa.Column("layout", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("media_projects", "layout")
    op.drop_column("product_sheets", "extra")
