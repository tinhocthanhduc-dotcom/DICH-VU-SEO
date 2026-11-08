"""Link trong nội dung bài/trang/sản phẩm trên web khách: đếm liên kết nội bộ.

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("web_items", sa.Column("out_links", JSONB, nullable=False, server_default="[]"))


def downgrade():
    op.drop_column("web_items", "out_links")
