"""Nối Facebook Page (Đợt A API kênh): bảng facebook_connections + số liệu lượt đăng (publications.metrics).

Revision ID: 0056
Revises: 0055
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "facebook_connections",
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("app_id", sa.String(40), nullable=False),
        sa.Column("app_secret_enc", sa.Text, nullable=False, server_default=""),
        sa.Column("user_token_enc", sa.Text, nullable=False, server_default=""),
        sa.Column("page_id", sa.String(40), nullable=False, server_default=""),
        sa.Column("page_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("page_token_enc", sa.Text, nullable=False, server_default=""),
        sa.Column("oauth_state", sa.String(64), nullable=False, server_default=""),
        sa.Column("connected_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.add_column("publications", sa.Column("metrics", JSONB, nullable=False, server_default="{}"))
    op.add_column("publications", sa.Column("metrics_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("publications", "metrics_at")
    op.drop_column("publications", "metrics")
    op.drop_table("facebook_connections")
