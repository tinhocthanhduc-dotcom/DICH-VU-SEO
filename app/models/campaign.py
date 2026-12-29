"""Chiến dịch, kế hoạch chiến dịch, link theo dõi, khách hỏi, lần đăng lên kênh."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client

# ---------- Growth OS Đợt 3: chiến dịch ----------
CAMPAIGN_GOALS = {"DOANH_SO": "Doanh số", "LOI_NHUAN": "Lợi nhuận", "GIAI_PHONG_TON": "Giải phóng tồn",
                  "NHAN_DIEN": "Nhận diện"}
CAMPAIGN_STATUSES = {"NHAP": "Nháp, chờ duyệt kế hoạch", "DANG_CHAY": "Đang chạy", "KET_THUC": "Đã kết thúc",
                     "DA_DANH_GIA": "Đã đánh giá"}
PLAN_STATUSES = {"NHAP": "Nháp", "DA_DUYET": "Đã duyệt", "HET_HIEU_LUC": "Hết hiệu lực"}
# Kênh ngoài dẫn khách về web: (utm_source, utm_medium)
LINK_CHANNELS = {"FACEBOOK": ("Facebook", "facebook", "social"), "ZALO": ("Zalo", "zalo", "social"),
                 "GBP": ("Google Maps / Business", "google", "business_profile"),
                 "SHOPEE": ("Shopee", "shopee", "marketplace"), "TIKTOK": ("TikTok", "tiktok", "social"),
                 "EMAIL": ("Email", "email", "email"), "SMS": ("Tin nhắn", "sms", "sms"),
                 "KHAC": ("Khác", "khac", "referral")}


class Campaign(Base):
    """Chiến dịch nhỏ của một khách. Tạm dừng là cờ paused (phiếu giữ nguyên), không phải hủy."""
    __tablename__ = "campaigns"
    __table_args__ = (UniqueConstraint("client_id", "id", name="campaigns_client_id_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(24), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(String(16), default="DOANH_SO")
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12), default="NHAP")
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    channels: Mapped[list[str]] = mapped_column(ARRAY(String(12)), default=list)
    kpi: Mapped[dict] = mapped_column(JSONB, default=dict)
    ref_code: Mapped[str] = mapped_column(String(12), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    # Giám đốc AI soạn kế hoạch: {"status": CHO/DANG/XONG/LOI, "by": codex/claude, "changed": iso, "error", "version"}
    ai: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Landing page (campaign_landing.py): {data, status, hash, wp_id, link, ai: {...}, warn, ...}
    landing: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Phiếu chấm cuối kỳ (campaign_review.py): {state TAM/CHOT, so, chu (chỉ Chủ), goi_y, ly_do, quyet_dinh, ...}
    review: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Nháp tự tạo từ Cơ hội bán (auto_campaigns.py): {opp_id, kind, content_id, sheet_id, made_at, notes, ran_*}
    auto: Mapped[dict] = mapped_column(JSONB, default=dict)
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    client: Mapped[Client] = relationship()


class CampaignProduct(Base):
    __tablename__ = "campaign_products"
    __table_args__ = (
        ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                             name="campaign_products_campaign", ondelete="CASCADE"),
        ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                             name="campaign_products_product", ondelete="CASCADE"),
    )
    client_id: Mapped[int] = mapped_column(Integer)
    campaign_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(Integer, primary_key=True)


class CampaignPlan(Base):
    """Kế hoạch chiến dịch theo phiên bản. plan = {message, weeks: [{week, channel, title}], kpi, cost_note}."""
    __tablename__ = "campaign_plans"
    __table_args__ = (ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                           name="campaign_plans_campaign", ondelete="CASCADE"),
                      UniqueConstraint("campaign_id", "version", name="campaign_plans_version"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(Integer)
    campaign_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    plan: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="NHAP")
    made_by: Mapped[str] = mapped_column(String(120), default="")
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TrackingLink(Base):
    """Link từ kênh ngoài về web khách, có UTM. Link ngắn /r/<slug> đếm lượt bấm rồi chuyển tới đích."""
    __tablename__ = "tracking_links"
    __table_args__ = (ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                           name="tracking_links_campaign", ondelete="CASCADE"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(Integer)
    campaign_id: Mapped[int] = mapped_column(Integer)
    slug: Mapped[str] = mapped_column(String(16), unique=True)
    channel: Mapped[str] = mapped_column(String(12))
    target_url: Mapped[str] = mapped_column(String(500))
    utm: Mapped[dict] = mapped_column(JSONB, default=dict)
    label: Mapped[str] = mapped_column(String(200), default="")
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    last_click_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------- Growth OS Đợt 3: khách hỏi + lượt đăng ----------
LEAD_CHANNELS = {"WEB": "Web / báo giá web", "MAPS": "Google Maps", "FACEBOOK": "Facebook", "ZALO": "Zalo",
                 "DIEN_THOAI": "Gọi điện", "SHOPEE": "Shopee", "TIKTOK": "TikTok / TikTok Shop", "KHACH_CU": "Khách cũ",
                 "GIOI_THIEU": "Được giới thiệu", "ADS": "Google Ads", "MESSENGER": "Facebook Messenger", "YOUTUBE": "YouTube", "KHAC": "Khác"}
LEAD_STATUSES = {"MOI": "Mới", "DA_BAO_GIA": "Đã báo giá", "DA_MUA": "Đã mua", "KHONG_MUA": "Không mua"}
LEAD_EVIDENCE = {"MA_CD": "Khách đọc mã chiến dịch", "MA_GIOI_THIEU": "Khách đọc mã giới thiệu", "UTM": "Link có UTM",
                 "NHAN_VIEN": "Nhân viên xác định"}
PUBLICATION_STATUSES = {"LEN_LICH": "Đã lên lịch", "DA_DANG": "Đã đăng", "LOI_DANG": "Lỗi đăng", "DA_GO": "Đã gỡ"}


class Lead(Base):
    """Khách hỏi được ghi nhận (tầng 2 của phễu). Không lưu SĐT / tên khách."""
    __tablename__ = "leads"
    __table_args__ = (
        UniqueConstraint("client_id", "code", name="leads_code"),
        UniqueConstraint("client_id", "id", name="leads_client_id_id"),
        ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                             name="leads_product", ondelete="SET NULL (product_id)"),
        ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                             name="leads_campaign", ondelete="SET NULL (campaign_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(16))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    channel: Mapped[str] = mapped_column(String(12))
    product_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence: Mapped[str] = mapped_column(String(16), default="")
    code_heard: Mapped[str] = mapped_column(String(24), default="")
    need: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(12), default="MOI")
    erp_quote_id: Mapped[str] = mapped_column(String(40), default="")
    erp_order_id: Mapped[str] = mapped_column(String(40), default="")
    source_system: Mapped[str] = mapped_column(String(8), default="GROWTH")
    ext_id: Mapped[str] = mapped_column(String(60), default="")
    taken_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    product: Mapped["Product | None"] = relationship(foreign_keys=[product_id],
                                                     primaryjoin="Lead.product_id == Product.id", viewonly=True)
    campaign: Mapped["Campaign | None"] = relationship(foreign_keys=[campaign_id],
                                                       primaryjoin="Lead.campaign_id == Campaign.id", viewonly=True)


class Publication(Base):
    """Một lượt đăng nội dung (bài hoặc tin sàn) lên một kênh. level 1 = app đăng qua API, 3 = người đăng tay."""
    __tablename__ = "publications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    content_id: Mapped[int | None] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"), nullable=True)
    listing_id: Mapped[int | None] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), nullable=True)
    bundle_hash: Mapped[str] = mapped_column(String(64), default="")
    channel: Mapped[str] = mapped_column(String(12))
    level: Mapped[int] = mapped_column(Integer, default=3)
    status: Mapped[str] = mapped_column(String(10))
    url: Mapped[str] = mapped_column(String(500), default="")
    ext_id: Mapped[str] = mapped_column(String(60), default="")
    by: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Số liệu kênh đọc về (bài Facebook app đăng): {"reactions", "comments", "shares", "clicks", "reach"}
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    metrics_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
