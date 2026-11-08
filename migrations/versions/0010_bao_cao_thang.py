"""Báo cáo tháng từ Search Console và GA4; khóa tài khoản dịch vụ Google.

Revision ID: 0010
Revises: 0009
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("gsc_site", sa.String(300), nullable=False, server_default=""))
    op.add_column("clients", sa.Column("ga4_property", sa.String(30), nullable=False, server_default=""))
    op.create_table(
        "app_secrets",
        sa.Column("name", sa.String(50), primary_key=True),
        sa.Column("value_enc", sa.Text, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "monthly_reports",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("month", sa.Date, nullable=False),
        sa.Column("data", JSONB, nullable=False, server_default="{}"),
        sa.Column("note", sa.Text, nullable=False, server_default=""),
        sa.Column("share_token", sa.String(64), unique=True),
        sa.Column("fetched_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("shared_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("client_id", "month", name="monthly_reports_client_month"),
    )


def downgrade():
    op.drop_table("monthly_reports")
    op.drop_table("app_secrets")
    op.drop_column("clients", "ga4_property")
    op.drop_column("clients", "gsc_site")
