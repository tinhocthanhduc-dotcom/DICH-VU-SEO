"""Growth OS Đợt 3 (D3-1, D3-5): chiến dịch + kế hoạch có phiên bản + link theo dõi (UTM, link ngắn, mã giới thiệu).

- campaigns: mã chiến dịch (C-2611-136X), mục tiêu, thời gian, kênh, KPI, mã giới thiệu ngắn (khách đọc khi gọi/nhắn).
  Tạm dừng = cờ paused (phiếu giữ nguyên, không hủy). Trạng thái: NHAP → DANG_CHAY (kế hoạch được duyệt) → KET_THUC.
- campaign_products: sản phẩm của chiến dịch (khóa ngoại kép cùng khách).
- campaign_plans: kế hoạch theo phiên bản; chỉ Chủ duyệt; bản duyệt trước hết hiệu lực khi duyệt bản mới.
- tracking_links: link từ kênh NGOÀI về web khách, gắn UTM; link ngắn /r/<mã> đếm lượt bấm. Chỉ trỏ về đúng web khách.

Revision ID: 0037
Revises: 0036
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "campaigns",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(24), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("goal", sa.String(16), nullable=False, server_default="DOANH_SO"),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="NHAP"),
        sa.Column("paused", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("channels", postgresql.ARRAY(sa.String(12)), nullable=False, server_default="{}"),
        sa.Column("kpi", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("ref_code", sa.String(12), nullable=False, server_default=""),
        sa.Column("note", sa.Text, nullable=False, server_default=""),
        sa.Column("approved_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "id", name="campaigns_client_id_id"),
        sa.CheckConstraint("end_date >= start_date", name="campaigns_dates_check"),
        sa.CheckConstraint("goal in ('DOANH_SO','LOI_NHUAN','GIAI_PHONG_TON','NHAN_DIEN')", name="campaigns_goal_check"),
        sa.CheckConstraint("status in ('NHAP','DANG_CHAY','KET_THUC','DA_DANH_GIA')", name="campaigns_status_check"),
    )
    op.create_index("ix_campaigns_client_status", "campaigns", ["client_id", "status"])
    op.create_index("uq_campaigns_ref_code", "campaigns", ["client_id", "ref_code"], unique=True,
                    postgresql_where=sa.text("ref_code <> ''"))
    op.create_table(
        "campaign_products",
        sa.Column("client_id", sa.Integer, nullable=False),
        sa.Column("campaign_id", sa.Integer, nullable=False),
        sa.Column("product_id", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("campaign_id", "product_id"),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="campaign_products_campaign", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                                name="campaign_products_product", ondelete="CASCADE"),
    )
    op.create_table(
        "campaign_plans",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, nullable=False),
        sa.Column("campaign_id", sa.Integer, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("plan", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(12), nullable=False, server_default="NHAP"),
        sa.Column("made_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("approved_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="campaign_plans_campaign", ondelete="CASCADE"),
        sa.UniqueConstraint("campaign_id", "version", name="campaign_plans_version"),
        sa.CheckConstraint("status in ('NHAP','DA_DUYET','HET_HIEU_LUC')", name="campaign_plans_status_check"),
    )
    op.create_table(
        "tracking_links",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, nullable=False),
        sa.Column("campaign_id", sa.Integer, nullable=False),
        sa.Column("slug", sa.String(16), nullable=False, unique=True),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("target_url", sa.String(500), nullable=False),
        sa.Column("utm", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("label", sa.String(200), nullable=False, server_default=""),
        sa.Column("clicks", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_click_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                name="tracking_links_campaign", ondelete="CASCADE"),
    )


def downgrade():
    op.drop_table("tracking_links")
    op.drop_table("campaign_plans")
    op.drop_table("campaign_products")
    op.drop_index("uq_campaigns_ref_code", "campaigns")
    op.drop_index("ix_campaigns_client_status", "campaigns")
    op.drop_table("campaigns")
