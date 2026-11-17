"""Trợ lý phân tích (B23): bảng recommendations cho đề xuất tuần.

Mỗi (khách, loại, khóa) một dòng; chạy lại thì cập nhật số. Chiến dịch gắn kèm dùng khóa ghép cùng khách.

Revision ID: 0050
Revises: 0049
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recommendations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("campaign_id", sa.Integer, nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("key", sa.String(60), nullable=False),
        sa.Column("week", sa.Date, nullable=False),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("reason", sa.Text, nullable=False, server_default=""),
        sa.Column("numbers", JSONB, nullable=False, server_default="{}"),
        sa.Column("action", sa.String(10), nullable=False, server_default="MO"),
        sa.Column("link", sa.String(300), nullable=False, server_default=""),
        sa.Column("score", sa.Float, nullable=False, server_default="0"),
        sa.Column("status", sa.String(10), nullable=False, server_default="MOI"),
        sa.Column("snooze_until", sa.Date, nullable=True),
        sa.Column("decided_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("found_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "kind", "key", name="recommendations_unique"),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="recommendations_campaign_cung_khach", ondelete="SET NULL (campaign_id)"),
    )
    op.create_index("recommendations_client_status", "recommendations", ["client_id", "status"])


def downgrade():
    op.drop_table("recommendations")
