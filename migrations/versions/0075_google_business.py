"""Kết nối Google Business Profile (kênh T1 lộ trình 2027, bắt đầu sớm 11/12/2026): bảng google_business_connections.

Rollback: alembic downgrade 0074 (xóa bảng, chỉ mất mã kết nối; nối lại bằng nút Kết nối Google).

Revision ID: 0075
Revises: 0074
"""
import sqlalchemy as sa
from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "google_business_connections",
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("oauth_client_id", sa.String(120), nullable=False),
        sa.Column("oauth_secret_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("refresh_token_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("oauth_state", sa.String(64), nullable=False, server_default=""),
        sa.Column("google_email", sa.String(200), nullable=False, server_default=""),
        sa.Column("account_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("location_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("location_title", sa.String(200), nullable=False, server_default=""),
        sa.Column("status", sa.String(14), nullable=False, server_default="CHUA_NOI"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("connected_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("google_business_connections")
