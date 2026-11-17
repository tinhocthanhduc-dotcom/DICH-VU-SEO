"""Cơ hội bán hàng (PRD 5.2, luồng U2): đề xuất tồn chậm, biên tốt, bán kèm, bán lại tính từ dữ liệu app quản lý.

Mỗi (khách, loại, khóa) một dòng; quét lại thì cập nhật số. Mã sản phẩm lưu dạng chữ (không khóa ngoại) vì một đề xuất
bán kèm gồm hai mã. Chiến dịch tạo từ đề xuất dùng khóa ghép cùng khách.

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
    op.create_table(
        "sales_opportunities",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("key", sa.String(100), nullable=False),
        sa.Column("codes", JSONB, nullable=False, server_default="[]"),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("reason", sa.Text, nullable=False, server_default=""),
        sa.Column("numbers", JSONB, nullable=False, server_default="{}"),
        sa.Column("score", sa.Float, nullable=False, server_default="0"),
        sa.Column("status", sa.String(10), nullable=False, server_default="MOI"),
        sa.Column("snooze_until", sa.Date, nullable=True),
        sa.Column("campaign_id", sa.Integer, nullable=True),
        sa.Column("decided_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("found_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "kind", "key", name="sales_opportunities_unique"),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="sales_opportunities_campaign_cung_khach", ondelete="SET NULL (campaign_id)"),
    )
    op.create_index("sales_opportunities_client_status", "sales_opportunities", ["client_id", "status"])


def downgrade():
    op.drop_table("sales_opportunities")
