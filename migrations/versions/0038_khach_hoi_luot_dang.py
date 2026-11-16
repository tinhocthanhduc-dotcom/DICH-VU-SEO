"""Growth OS Đợt 3 (D3-3, D3-4): khách hỏi được ghi nhận + lượt đăng tách riêng theo kênh.

- leads: một nhu cầu mua thật (gọi, Zalo, báo giá web, tin sàn) do nhân viên ghi bằng form nhanh trên điện thoại.
  KHÔNG lưu số điện thoại / tên khách. Chỉ gắn chiến dịch khi có bằng chứng (khách đọc mã giới thiệu/mã chiến dịch).
- publications: mỗi lượt đăng một nội dung lên một kênh (web qua app, hoặc đăng tay + dán link), trạng thái riêng,
  không trộn với trạng thái duyệt bài.

Revision ID: 0038
Revises: 0037
"""
import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "leads",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("product_id", sa.Integer, nullable=True),
        sa.Column("campaign_id", sa.Integer, nullable=True),
        sa.Column("evidence", sa.String(16), nullable=False, server_default=""),
        sa.Column("code_heard", sa.String(24), nullable=False, server_default=""),
        sa.Column("need", sa.String(500), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="MOI"),
        sa.Column("erp_quote_id", sa.String(40), nullable=False, server_default=""),
        sa.Column("erp_order_id", sa.String(40), nullable=False, server_default=""),
        sa.Column("source_system", sa.String(8), nullable=False, server_default="GROWTH"),
        sa.Column("ext_id", sa.String(60), nullable=False, server_default=""),
        sa.Column("taken_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "code", name="leads_code"),
        sa.UniqueConstraint("client_id", "id", name="leads_client_id_id"),
        sa.ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                                name="leads_product", ondelete="SET NULL (product_id)"),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="leads_campaign", ondelete="SET NULL (campaign_id)"),
        sa.CheckConstraint("status in ('MOI','DA_BAO_GIA','DA_MUA','KHONG_MUA')", name="leads_status_check"),
    )
    op.create_index("ix_leads_client_at", "leads", ["client_id", "at"])
    op.create_table(
        "publications",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("content_id", sa.Integer, sa.ForeignKey("content_items.id", ondelete="CASCADE"), nullable=True),
        sa.Column("listing_id", sa.Integer, sa.ForeignKey("listings.id", ondelete="CASCADE"), nullable=True),
        sa.Column("bundle_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("level", sa.SmallInteger, nullable=False, server_default="3"),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("url", sa.String(500), nullable=False, server_default=""),
        sa.Column("ext_id", sa.String(60), nullable=False, server_default=""),
        sa.Column("by", sa.String(120), nullable=False, server_default=""),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status in ('LEN_LICH','DA_DANG','LOI_DANG','DA_GO')", name="publications_status_check"),
    )
    op.create_index("ix_publications_content", "publications", ["content_id", "id"])


def downgrade():
    op.drop_index("ix_publications_content", "publications")
    op.drop_table("publications")
    op.drop_index("ix_leads_client_at", "leads")
    op.drop_table("leads")
