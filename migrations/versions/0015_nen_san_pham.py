"""Đợt B: nền AI vẽ riêng cho mẫu Sản phẩm trên nền AI (ảnh sản phẩm thật giữ ở photo1, không bị thay).

Revision ID: 0015
Revises: 0014
"""
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_projects", sa.Column("background", sa.String(200), nullable=False, server_default=""))


def downgrade():
    op.drop_column("media_projects", "background")
