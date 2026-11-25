"""Sản phẩm từ ảnh Đợt 3 (25/11/2026): giờ bắt đầu tự làm Bộ 5 ảnh từ ảnh vừa chụp (để quá hạn thì đưa phần đã duyệt).

Revision ID: 0070
Revises: 0069
"""
import sqlalchemy as sa
from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("product_intakes", sa.Column("photos_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("product_intakes", "photos_at")
