"""Sản phẩm, hồ sơ sản phẩm, gói đăng, việc cần làm, tin rao, lượt chạy AI, ngân sách, chính sách tự đăng, khóa AI, hộp thư ra."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client

# Growth OS Đợt 2: sản phẩm. Nguồn ERP (app quản lý, chỉ đọc) hoặc TAY (nhập tay khi ERP chưa nối, ghi rõ là pilot).
PRODUCT_SOURCES = {"ERP": "App quản lý", "TAY": "Nhập tay (pilot, chưa nối app quản lý)"}
MARGIN_BANDS = {"CAO": "Cao", "VUA": "Vừa", "THAP": "Thấp", "AM": "Âm"}
FACT_KINDS = {"DA_KIEM": "Đã kiểm", "GIA_DINH": "Giả định", "CHUA_KIEM": "Chưa kiểm"}
BRIEF_STATUSES = {"NHAP": "Nháp, chờ xác nhận", "DA_KIEM": "Đã xác nhận"}


class Product(Base):
    """Sản phẩm của khách. KHÔNG lưu giá vốn: chỉ nhóm biên do app quản lý tự tính."""
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("client_id", "source", "ext_code", name="products_code_unique"),
        UniqueConstraint("client_id", "id", name="products_client_id_id"),
        ForeignKeyConstraint(["client_id", "web_item_id"], ["web_items.client_id", "web_items.id"],
                             name="products_web_item_same_client", ondelete="SET NULL (web_item_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(5))                       # PRODUCT_SOURCES
    ext_code: Mapped[str] = mapped_column(String(40))                    # mã hàng, vd. TD-0045
    name: Mapped[str] = mapped_column(String(300))
    brand: Mapped[str] = mapped_column(String(60), default="")
    model: Mapped[str] = mapped_column(String(120), default="")
    group_name: Mapped[str] = mapped_column(String(120), default="")
    unit: Mapped[str] = mapped_column(String(30), default="")
    sale_price: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    price_includes_vat: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    stock_available: Mapped[int | None] = mapped_column(Integer, nullable=True)
    margin_band: Mapped[str | None] = mapped_column(String(5), nullable=True)  # MARGIN_BANDS
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    web_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # trang sản phẩm trên web đã ghép
    data_version: Mapped[int] = mapped_column(Integer, default=1)            # tăng mỗi lần giá/tồn/tên đổi
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
    client: Mapped[Client] = relationship()
    web_item: Mapped["WebItem | None"] = relationship(
        primaryjoin="and_(Product.web_item_id == WebItem.id, Product.client_id == WebItem.client_id)",
        foreign_keys="[Product.web_item_id]", viewonly=True)


class ProductBrief(Base):
    """Hồ sơ marketing của sản phẩm. Mỗi lần lưu là một phiên bản mới; bài nhắc thông số chỉ dùng dòng Đã kiểm."""
    __tablename__ = "product_briefs"
    __table_args__ = (
        UniqueConstraint("product_id", "version", name="product_briefs_version_unique"),
        ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                             name="product_briefs_same_client", ondelete="CASCADE"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    facts: Mapped[list] = mapped_column(JSONB, default=list)        # [{text, kind (FACT_KINDS), source}]
    audience: Mapped[str] = mapped_column(Text, default="")
    messages: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(10), default="NHAP")  # BRIEF_STATUSES
    made_by: Mapped[str] = mapped_column(String(120), default="")
    checked_by: Mapped[str] = mapped_column(String(120), default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PublishBundle(Base):
    """Bộ xuất bản: đúng những gì người duyệt đã duyệt. Đổi chữ, ảnh, ngày, kênh, tài khoản hay dữ liệu sản phẩm thì mã
    băm đổi và phải duyệt lại mới đăng được."""
    __tablename__ = "publish_bundles"
    __table_args__ = (ForeignKeyConstraint(["client_id", "content_id"], ["content_items.client_id", "content_items.id"],
                                           name="publish_bundles_same_client", ondelete="CASCADE"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    content_id: Mapped[int] = mapped_column(Integer)
    channel: Mapped[str] = mapped_column(String(20))
    hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="DA_DUYET")   # DA_DUYET, HET_HIEU_LUC
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Action(Base):
    """Hành động nghiệp vụ có khóa vĩnh viễn: đã XONG thì không làm lại (chống đăng trùng khi bấm lại / máy chạy lại)."""
    __tablename__ = "actions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    business_key: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(10), default="DANG_LAM")  # DANG_LAM, XONG, LOI
    tries: Mapped[int] = mapped_column(Integer, default=1)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


LISTING_CHANNELS = {"SHOPEE": "Shopee", "TIKTOK": "TikTok Shop"}
LISTING_STATUSES = {"NHAP": "Nháp", "DA_DUYET": "Đã duyệt, chờ đăng tay", "DA_DANG": "Đã đăng"}


class Listing(Base):
    """Tin đăng sàn TMĐT (mức 3: app soạn, người đăng tay rồi dán link). Một tin mỗi sản phẩm mỗi sàn."""
    __tablename__ = "listings"
    __table_args__ = (ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                                           name="listings_same_client", ondelete="CASCADE"),
                      UniqueConstraint("product_id", "channel", name="listings_one_per_channel"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(Integer)
    channel: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(300), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(10), default="NHAP")
    hash: Mapped[str] = mapped_column(String(64), default="")
    snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    link: Mapped[str] = mapped_column(String(500), default="")
    posted_by: Mapped[str] = mapped_column(String(120), default="")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    product: Mapped["Product"] = relationship(foreign_keys=[product_id],
                                              primaryjoin="Listing.product_id == Product.id", viewonly=True)


class AiRun(Base):
    """Một lượt máy AI nhận việc. Không lưu nội dung lệnh, chỉ mã băm và độ dài (đo lượt, thời gian, lỗi; Đợt 2)."""
    __tablename__ = "ai_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[str] = mapped_column(String(30))
    ref_id: Mapped[int] = mapped_column(Integer)
    writer: Mapped[str] = mapped_column(String(20), default="")
    provider: Mapped[str] = mapped_column(String(20), default="CLI")
    prompt_version: Mapped[str] = mapped_column(String(20), default="")
    input_hash: Mapped[str] = mapped_column(String(64), default="")
    input_chars: Mapped[int] = mapped_column(Integer, default=0)
    output_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_vnd: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="RUNNING")
    ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Đợt 4 (D4-1): giữ chỗ. Máy trả kết quả kèm claim_token; token không còn khớp lượt đang chạy thì bị từ chối.
    claim_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    error_class: Mapped[str] = mapped_column(String(20), default="")
    credential_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # khóa BYOK đã dùng (chưa có: CLI)
    cache_key: Mapped[str] = mapped_column(String(64), default="")


AI_POLICIES = {"NOI_BO_CLI": "Gói đăng nhập trên Z2 (chỉ khách Nội bộ)", "BYOK": "Khóa API riêng của khách",
               "NEN_TANG_API": "API của nền tảng (để sau)"}


class Budget(Base):
    """Ngân sách AI của một khách trong một tháng (period YYYY-MM); MAC_DINH là mức áp cho mọi tháng chưa đặt riêng.

    Trống limit_* là không giới hạn. Giữ chỗ khóa dòng (FOR UPDATE) nên nhiều việc cùng lúc không cùng thấy "còn đủ"."""
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("client_id", "period", name="budgets_client_period"),
                      UniqueConstraint("client_id", "id", name="budgets_client_id_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    period: Mapped[str] = mapped_column(String(10))
    limit_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    limit_vnd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    used_calls: Mapped[int] = mapped_column(Integer, default=0)
    reserved_calls: Mapped[int] = mapped_column(Integer, default=0)
    spent_vnd: Mapped[int] = mapped_column(BigInteger, default=0)
    reserved_vnd: Mapped[int] = mapped_column(BigInteger, default=0)
    alert_pct: Mapped[int] = mapped_column(Integer, default=80)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class BudgetReservation(Base):
    """Giữ chỗ ngân sách cho một việc AI: HELD lúc giao việc → SETTLED (ghi chi phí thật) hoặc RELEASED (trả lại)."""
    __tablename__ = "budget_reservations"
    __table_args__ = (ForeignKeyConstraint(["client_id", "budget_id"], ["budgets.client_id", "budgets.id"],
                                           name="budget_reservations_budget", ondelete="CASCADE"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    client_id: Mapped[int] = mapped_column(Integer)
    budget_id: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(30))
    ref_id: Mapped[int] = mapped_column(Integer)
    ai_run_id: Mapped[int | None] = mapped_column(ForeignKey("ai_runs.id", ondelete="SET NULL"), nullable=True)
    est_calls: Mapped[int] = mapped_column(Integer, default=1)
    est_vnd: Mapped[int] = mapped_column(BigInteger, default=0)
    actual_vnd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="HELD")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AutopublishPolicy(Base):
    """Chính sách tự đăng có phiên bản (D4-3). Không sửa dòng cũ: mỗi lần đổi thêm phiên bản mới; phiên bản lớn nhất
    là đang áp. Lượt tự đăng ghi số phiên bản; đổi chính sách sau khi đã báo trước thì phải báo lại."""
    __tablename__ = "autopublish_policies"
    __table_args__ = (UniqueConstraint("client_id", "version", name="autopublish_policies_version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    wait_edit_h: Mapped[int] = mapped_column(Integer, default=24)
    wait_new_h: Mapped[int] = mapped_column(Integer, default=24)
    new_posts: Mapped[bool] = mapped_column(Boolean, default=False)  # tắt: bài web mới luôn chờ duyệt tay
    social: Mapped[bool] = mapped_column(Boolean, default=False)     # bật: bài Facebook Đội AI viết cũng tự lên Page
    social_oa: Mapped[bool] = mapped_column(Boolean, default=False)      # bật: bài Zalo OA ONE giao tự duyệt, tự lên OA
    social_google: Mapped[bool] = mapped_column(Boolean, default=False)  # bật: bài Google Business tự duyệt, tự lên Google
    min_score: Mapped[int] = mapped_column(Integer, default=75)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiPlanFee(Base):
    """Phí gói đăng nhập (ChatGPT / Claude) của một tháng, anh nhập, để phân bổ theo lượt cho từng khách."""
    __tablename__ = "ai_plan_fees"
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    writer: Mapped[str] = mapped_column(String(20), primary_key=True)
    fee_vnd: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


AI_TIERS = {"RE": "Rẻ", "VUA": "Vừa", "MANH": "Mạnh"}
AI_PROVIDERS = {"ANTHROPIC": "Anthropic (Claude)"}
CREDENTIAL_STATUSES = {"CHUA_KIEM": "Chưa kiểm tra", "OK": "Dùng được", "LOI": "Khóa lỗi",
                       "HET_HAN_MUC": "Hết hạn mức nhà cung cấp", "TAT": "Đã tắt"}


class AiCredential(Base):
    """BYOK: khóa API AI của một khách. Khóa gốc chỉ nằm ở secret_enc (mã hóa); giao diện chỉ hiện last4.

    Không có đường nào trả khóa gốc ra ngoài: chỉ máy gọi API (app/api_worker.py) giải mã ngay lúc gọi. Xóa khóa thì
    xóa secret_enc nhưng giữ dòng (lượt AI cũ vẫn trỏ tới để đối soát chi phí)."""
    __tablename__ = "ai_credentials"
    __table_args__ = (UniqueConstraint("client_id", "id", name="ai_credentials_client_id_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(String(80), default="")
    secret_enc: Mapped[str] = mapped_column(Text, default="")
    last4: Mapped[str] = mapped_column(String(4), default="")
    models: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="CHUA_KIEM")
    status_note: Mapped[str] = mapped_column(Text, default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:  # không bao giờ in secret_enc
        return f"<AiCredential {self.id} {self.provider} …{self.last4} {self.status}>"


class AiPrice(Base):
    """Đơn giá model (đồng / 1 triệu token), Chủ nhập, có ngày hiệu lực. Chi phí BYOK là ước tính phía app."""
    __tablename__ = "ai_prices"
    __table_args__ = (UniqueConstraint("provider", "model", "effective_from", name="ai_prices_model_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(80))
    in_vnd_per_mtok: Mapped[int] = mapped_column(BigInteger)
    out_vnd_per_mtok: Mapped[int] = mapped_column(BigInteger)
    effective_from: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OutboxEvent(Base):
    """Hộp thư ra (D4-1): việc cần báo ra ngoài (tin Zalo...), ghi cùng giao dịch với thay đổi nghiệp vụ.

    n8n lấy các dòng CHO, gửi xong báo lại DA_GUI. Gửi lỗi thì dòng vẫn CHO, lần sau gửi lại (ít nhất một lần)."""
    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=True)
    topic: Mapped[str] = mapped_column(String(40))
    dedupe_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="CHO")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
