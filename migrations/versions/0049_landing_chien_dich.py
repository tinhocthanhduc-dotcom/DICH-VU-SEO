"""Landing page chiến dịch: nội dung, trạng thái duyệt/đẩy web và việc máy soạn nằm trên campaigns.landing.

Revision ID: 0049
Revises: 0048
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("campaigns", sa.Column("landing", JSONB, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("campaigns", "landing")
