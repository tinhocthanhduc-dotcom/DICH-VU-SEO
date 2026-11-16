"""Growth OS Đợt 3 (D3-2): Giám đốc AI soạn kế hoạch chiến dịch (trạng thái việc máy trên chiến dịch).

Revision ID: 0040
Revises: 0039
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("campaigns", sa.Column("ai", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("campaigns", "ai")
