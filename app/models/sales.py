"""Đơn hàng từ app quản lý, ghi nguồn, cơ hội bán, chi phí và lãi chiến dịch, trạng thái đồng bộ."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base

ORDER_KINDS = {"BAO_GIA": "Báo giá", "DON": "Đơn hàng"}
ORDER_STATUSES = {"XAC_NHAN": "Đã xác nhận", "HUY": "Đã hủy", "HOAN": "Có hoàn hàng", "CHUA_CHOT": "Chưa chốt (không tính)"}
COUNTED_STATUSES = ("XAC_NHAN", "HOAN")
ATTRIBUTION_LEVELS = {"A_TRUC_TIEP": "A · Liên kết trực tiếp", "B_QUY_TAC": "B · Theo quy tắc",
                      "C_KENH": "C · Chỉ biết kênh", "D_CHUA_RO": "D · Chưa rõ nguồn"}


class ErpOrder(Base):
    """Báo giá / đơn từ ERP (tới khi nối ERP thì nhập tay hoặc CSV). Không giá vốn, không SĐT/tên khách."""
    __tablename__ = "erp_orders"
    __table_args__ = (UniqueConstraint("client_id", "ext_id", name="erp_orders_ext"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    ext_id: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(10))
    order_date: Mapped[date] = mapped_column(Date)
    customer_hash: Mapped[str] = mapped_column(String(64), default="")
    net_revenue: Mapped[int] = mapped_column(BigInteger, default=0)
    refunded: Mapped[int] = mapped_column(BigInteger, default=0)
    source: Mapped[str] = mapped_column(String(12), default="")
    campaign_code: Mapped[str] = mapped_column(String(24), default="")
    lead_code: Mapped[str] = mapped_column(String(16), default="")
    web_order_ref: Mapped[str] = mapped_column(String(60), default="")
    replaces_quote: Mapped[str] = mapped_column(String(40), default="")
    lines: Mapped[list] = mapped_column(JSONB, default=list)
    source_system: Mapped[str] = mapped_column(String(8), default="TAY")
    erp_key: Mapped[str] = mapped_column(String(30), default="")   # "DON:123" / "BAO_GIA:45" khi đọc từ ERP
    by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    attribution: Mapped["Attribution | None"] = relationship(back_populates="order", uselist=False,
                                                             cascade="all, delete-orphan")


class Attribution(Base):
    """Quy thuộc một đơn: mức A/B gắn chiến dịch, C chỉ ghi kênh, D chưa rõ. Mỗi đơn một dòng."""
    __tablename__ = "attributions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("erp_orders.id", ondelete="CASCADE"))
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True)
    channel: Mapped[str] = mapped_column(String(12), default="")
    level: Mapped[str] = mapped_column(String(12))
    rule: Mapped[str] = mapped_column(String(40), default="")
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict)
    share: Mapped[float] = mapped_column(Float, default=1.0)

    order: Mapped[ErpOrder] = relationship(back_populates="attribution")
    campaign: Mapped["Campaign | None"] = relationship(viewonly=True)


SALES_OPP_KINDS = {"TON_CHAM": "Tồn chậm", "BIEN_TOT": "Biên tốt", "BAN_KEM": "Bán kèm", "BAN_LAI": "Bán lại khách cũ"}
SALES_OPP_STATUSES = {"MOI": "Mới", "BO_QUA": "Bỏ qua", "DA_LAM": "Đã làm", "DA_TAO_CD": "Đã tạo chiến dịch",
                      "HET": "Không còn đúng"}


class SalesOpportunity(Base):
    """Cơ hội bán hàng máy tìm từ dữ liệu app quản lý (PRD 5.2). Chỉ là đề xuất: người bấm mới thành việc."""
    __tablename__ = "sales_opportunities"
    __table_args__ = (
        UniqueConstraint("client_id", "kind", "key", name="sales_opportunities_unique"),
        ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                             name="sales_opportunities_campaign_cung_khach", ondelete="SET NULL (campaign_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))                  # SALES_OPP_KINDS
    key: Mapped[str] = mapped_column(String(100))                  # mã sản phẩm, hoặc "A+B" cho bán kèm
    codes: Mapped[list] = mapped_column(JSONB, default=list)
    title: Mapped[str] = mapped_column(String(300), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    numbers: Mapped[dict] = mapped_column(JSONB, default=dict)
    score: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(10), default="MOI")  # SALES_OPP_STATUSES
    snooze_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    campaign: Mapped["Campaign | None"] = relationship(
        primaryjoin="and_(SalesOpportunity.campaign_id == Campaign.id, SalesOpportunity.client_id == Campaign.client_id)",
        foreign_keys="[SalesOpportunity.campaign_id]", viewonly=True)


class CampaignCost(Base):
    """Một khoản chi marketing của chiến dịch do Chủ nhập (quảng cáo, in ấn, quà tặng...). Chi phí AI tự cộng riêng."""
    __tablename__ = "campaign_costs"
    __table_args__ = (ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                           name="campaign_costs_campaign", ondelete="CASCADE"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(Integer)
    campaign_id: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(200))
    amount: Mapped[int] = mapped_column(BigInteger)
    spent_on: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProfitSnapshot(Base):
    """Lãi đóng góp của một chiến dịch trong một cửa sổ (7/30 ngày), do app quản lý tính (POST /marketing/v1/contribution).

    Chỉ giữ TỔNG theo chiến dịch: không giá vốn từng đơn, từng mã. Chỉ tài khoản Chủ xem. Mỗi (chiến dịch, cửa sổ) một dòng,
    tính lại thì ghi đè."""
    __tablename__ = "profit_snapshots"
    __table_args__ = (ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                                           name="profit_snapshots_campaign", ondelete="CASCADE"),
                      UniqueConstraint("campaign_id", "window_days", name="profit_snapshots_window"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(Integer)
    campaign_id: Mapped[int] = mapped_column(Integer)
    window_days: Mapped[int] = mapped_column(Integer)
    window_start: Mapped[date] = mapped_column(Date)
    window_end: Mapped[date] = mapped_column(Date)
    orders: Mapped[int] = mapped_column(Integer, default=0)
    net_revenue: Mapped[int] = mapped_column(BigInteger, default=0)
    contribution_before_marketing: Mapped[int] = mapped_column(BigInteger, default=0)
    marketing_cost: Mapped[int] = mapped_column(BigInteger, default=0)
    ai_cost: Mapped[int] = mapped_column(BigInteger, default=0)
    contribution: Mapped[int] = mapped_column(BigInteger, default=0)
    missing: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list)
    is_estimate: Mapped[bool] = mapped_column(Boolean, default=True)
    calc_version: Mapped[str] = mapped_column(String(40), default="")
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SyncState(Base):
    """Mốc đồng bộ với hệ khác (vd. "erp:orders" → {"since": iso}). Không chứa khóa hay mật khẩu."""
    __tablename__ = "sync_state"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
