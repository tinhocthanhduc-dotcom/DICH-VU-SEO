"""Landing page chiến dịch: nội dung, trạng thái duyệt/đẩy web và việc máy soạn nằm trên campaigns.landing.

Revision ID: 0048
Revises: 0047
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("campaigns", sa.Column("landing", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("campaigns", "landing")
