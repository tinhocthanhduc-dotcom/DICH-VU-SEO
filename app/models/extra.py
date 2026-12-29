"""Gợi ý của Trợ lý, sản phẩm chụp từ cổng tải, Email, video ngắn, sàn TMĐT."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client
from .content import WebItem

# ---------- Trợ lý phân tích (Analyst, B23): đề xuất tuần ----------
REC_KINDS = {"KENH_IM": "Kênh không ra khách", "KENH_TOT": "Kênh đang lên", "KHACH_HOI_GIAM": "Khách hỏi giảm",
             "CD_CHAM": "Chiến dịch chậm chỉ tiêu", "CHO_DUYET": "Việc chờ duyệt lâu",
             "KHACH_HOI_TREO": "Khách hỏi chưa cập nhật", "DANH_GIA": "Đánh giá Google", "TOI_UU": "Gợi ý Google để lâu"}
REC_STATUSES = {"MOI": "Mới", "BO_QUA": "Bỏ qua", "DA_LAM": "Đã làm", "DA_GIAO": "Đã nhờ soạn kế hoạch nháp",
                "HET": "Không còn đúng"}


class Recommendation(Base):
    """Đề xuất tuần của Trợ lý phân tích (SAD 6, bảng recommendations). Chỉ là đề xuất: không tự đổi kế hoạch nào.
    action: KE_HOACH (nhờ Giám đốc AI soạn bản kế hoạch NHÁP mới cho chiến dịch) hoặc MO (mở trang link để tự làm)."""
    __tablename__ = "recommendations"
    __table_args__ = (
        UniqueConstraint("client_id", "kind", "key", name="recommendations_unique"),
        ForeignKeyConstraint(["client_id", "campaign_id"], ["campaigns.client_id", "campaigns.id"],
                             name="recommendations_campaign_cung_khach", ondelete="SET NULL (campaign_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(16))                 # REC_KINDS
    key: Mapped[str] = mapped_column(String(60))
    week: Mapped[date] = mapped_column(Date)                      # Thứ 2 của tuần được phân tích
    title: Mapped[str] = mapped_column(String(300), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    numbers: Mapped[dict] = mapped_column(JSONB, default=dict)
    action: Mapped[str] = mapped_column(String(10), default="MO")
    link: Mapped[str] = mapped_column(String(300), default="")
    score: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(10), default="MOI")  # REC_STATUSES
    snooze_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()
    campaign: Mapped["Campaign | None"] = relationship(
        primaryjoin="and_(Recommendation.campaign_id == Campaign.id, Recommendation.client_id == Campaign.client_id)",
        foreign_keys="[Recommendation.campaign_id]", viewonly=True)


INTAKE_STATUSES = {"TAI": "Đang tải ảnh", "CAN_CHON": "Cần anh chọn mã", "MOI": "Chờ tạo trang trên web",
                   "BO_SUNG": "Web đã có, chờ làm bộ ảnh", "BO_QUA": "Bỏ qua",
                   # Đợt 2: gửi sang màn Đăng web của app quản lý (app/intake_publish.py)
                   "GUI": "Đã gửi, app quản lý đang soạn", "CHO_DANG": "Đã nhắn Zalo, chờ tự đăng",
                   "CAN_XEM": "Cần anh xem ở Đăng web", "DA_DANG": "Đã lên web", "DA_GO": "Đã gỡ về nháp",
                   # Đợt 3: tự làm Bộ 5 ảnh từ ảnh vừa chụp rồi đưa lên album (app/intake_photos.py)
                   "LAM_ANH": "Đang làm bộ ảnh", "CO_ANH": "Bộ ảnh đã lên web"}


class ProductIntake(Base):
    """Sản phẩm từ ảnh: một đợt ảnh tải lên có tick "Tạo trang sản phẩm trên web" (app/product_intake.py)."""
    __tablename__ = "product_intakes"
    __table_args__ = (
        UniqueConstraint("client_id", "batch", name="product_intakes_batch_unique"),
        ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                             name="product_intakes_product_cung_khach", ondelete="SET NULL (product_id)"),
        ForeignKeyConstraint(["client_id", "web_item_id"], ["web_items.client_id", "web_items.id"],
                             name="product_intakes_web_item_cung_khach", ondelete="SET NULL (web_item_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    batch: Mapped[str] = mapped_column(String(32))
    model_text: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(200), default="")
    asset_ids: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(10), default="TAI")       # INTAKE_STATUSES
    product_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    web_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    candidates: Mapped[list] = mapped_column(JSONB, default=list)        # [{id, ext_code, name}] khi cần chọn
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    ext_job: Mapped[str] = mapped_column(String(40), default="")       # mã việc ở màn Đăng web app quản lý
    ext_state: Mapped[str] = mapped_column(String(20), default="")     # trạng thái việc bên đó (xem_truoc, da_dang…)
    ext_link: Mapped[str] = mapped_column(String(300), default="")     # trang sản phẩm trên web khi đã đăng
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    photos_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # bắt đầu làm bộ ảnh
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship()
    product: Mapped["Product | None"] = relationship(
        primaryjoin="and_(ProductIntake.product_id == Product.id, ProductIntake.client_id == Product.client_id)",
        foreign_keys="[ProductIntake.product_id]", viewonly=True)
    web_item: Mapped[WebItem | None] = relationship(
        primaryjoin="and_(ProductIntake.web_item_id == WebItem.id, ProductIntake.client_id == WebItem.client_id)",
        foreign_keys="[ProductIntake.web_item_id]", viewonly=True)


# ---------- Kênh Email Brevo (T2 lộ trình kênh 2027, anh Tuấn cho làm sớm 11/12/2026, app/email_brevo.py) ----------

EMAIL_CONSENTS = {"CHUA_HOI": "Chưa hỏi", "DONG_Y": "Đồng ý nhận tin", "TU_CHOI": "Không muốn nhận",
                  "HUY_NHAN": "Đã bấm từ chối trong thư", "LOI": "Email lỗi / bị chặn"}
EMAIL_CONSENT_WAYS = {"GOI": "Gọi điện", "ZALO": "Nhắn Zalo", "QUAY": "Tại cửa hàng", "DANG_KY": "Khách tự đăng ký",
                      "KHAC": "Cách khác"}
EMAIL_CAMPAIGN_STATUSES = {"NHAP": "Nháp", "CHO_DUYET": "Chờ Chủ duyệt", "DA_LEN_LICH": "Đã hẹn gửi",
                           "DA_GUI": "Đã gửi", "LOI": "Gửi lỗi", "HUY": "Đã hủy"}


class EmailConnection(Base):
    """Tài khoản Brevo của khách (gói miễn phí 300 thư/ngày). Khóa API lưu mã hóa, không hiện lại trên màn hình."""
    __tablename__ = "email_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    api_key_enc: Mapped[str] = mapped_column(Text, default="")
    sender_name: Mapped[str] = mapped_column(String(120), default="")
    sender_email: Mapped[str] = mapped_column(String(200), default="")
    reply_to: Mapped[str] = mapped_column(String(200), default="")
    account_email: Mapped[str] = mapped_column(String(200), default="")
    plan: Mapped[str] = mapped_column(String(120), default="")          # "free · 300 thư/ngày"
    domain_ok: Mapped[bool] = mapped_column(Boolean, default=False)     # tên miền người gửi đã xác thực (DKIM)
    sender_ok: Mapped[bool] = mapped_column(Boolean, default=False)     # người gửi đã kích hoạt ở Brevo
    folder_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # thư mục danh sách "DVSEO" bên Brevo
    webhook_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    webhook_secret: Mapped[str] = mapped_column(String(64), default="")
    daily_limit: Mapped[int] = mapped_column(Integer, default=300)
    status: Mapped[str] = mapped_column(String(12), default="CHUA_NOI")  # CHUA_NOI / SAN_SANG / LOI
    error: Mapped[str] = mapped_column(Text, default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erp_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erp_error: Mapped[str] = mapped_column(Text, default="")
    blocklist_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class EmailContact(Base):
    """Danh bạ email của khách. Email lấy từ app quản lý là để liên hệ / hóa đơn, KHÔNG phải đồng ý nhận quảng cáo:
    chỉ gửi thư quảng cáo cho người có consent = DONG_Y (NĐ 91/2020). Đổi email thì phải hỏi lại."""
    __tablename__ = "email_contacts"
    __table_args__ = (UniqueConstraint("client_id", "email", name="uq_email_contacts_email"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(200))                     # chữ thường
    name: Mapped[str] = mapped_column(String(300), default="")
    kind: Mapped[str] = mapped_column(String(10), default="")           # CA_NHAN / CONG_TY (theo app quản lý)
    source: Mapped[str] = mapped_column(String(6), default="TAY")       # ERP / TAY
    ext_code: Mapped[str] = mapped_column(String(20), default="")       # mã khách KTD-… bên app quản lý
    active: Mapped[bool] = mapped_column(Boolean, default=True)         # bên app quản lý còn dùng email này
    consent: Mapped[str] = mapped_column(String(10), default="CHUA_HOI")  # EMAIL_CONSENTS
    consent_way: Mapped[str] = mapped_column(String(10), default="")    # EMAIL_CONSENT_WAYS
    consent_note: Mapped[str] = mapped_column(String(300), default="")
    consent_by: Mapped[str] = mapped_column(String(120), default="")
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    opt_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirm_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class EmailCampaign(Base):
    """Một thư gửi cho danh bạ đã đồng ý. Soạn → gửi duyệt → Chủ duyệt mới gửi (tin gửi khách luôn duyệt tay)."""
    __tablename__ = "email_campaigns"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))                     # tên nội bộ
    subject: Mapped[str] = mapped_column(String(200), default="")       # không gồm "[QC] ", app tự thêm khi gửi
    preheader: Mapped[str] = mapped_column(String(200), default="")
    body_md: Mapped[str] = mapped_column(Text, default="")
    button_text: Mapped[str] = mapped_column(String(60), default="")
    button_url: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(12), default="NHAP")     # EMAIL_CAMPAIGN_STATUSES
    note: Mapped[str] = mapped_column(Text, default="")                 # góp ý khi trả về / lỗi gửi
    recipients: Mapped[int] = mapped_column(Integer, default=0)
    brevo_list_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    brevo_campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)            # globalStats của Brevo
    stats_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


# ---------- Video ngắn (Reels, TikTok, Shorts), T4 lộ trình kênh, làm sớm 11/12/2026 ----------

# CHO_KB, CHO_LAM: mục video thành phẩm theo kế hoạch (app/video_thanh_pham.py), chưa có file (13/12/2026).
SHORT_VIDEO_STATUSES = {"CHO_KB": "Chờ kịch bản", "CHO_LAM": "Chờ quay / làm", "NHAP": "Nháp",
                        "CHO_DUYET": "Chờ duyệt", "DA_DUYET": "Đã duyệt, chờ đăng", "DA_DANG": "Đã đăng", "BO": "Đã bỏ"}
SHORT_VIDEO_CHANNELS = {"TIKTOK": "TikTok", "REELS": "Facebook Reels", "FB": "Facebook (video)",
                        "IG": "Instagram Reels", "SHORTS": "YouTube Shorts", "ZALO": "Zalo OA"}
# DUNG: Z2 dựng từ clip quay thật; THANH: video thành phẩm làm ngoài (Google Flow, CapCut) tải lên, không dựng lại.
SHORT_VIDEO_KINDS = {"DUNG": "Dựng từ clip", "THANH": "Video thành phẩm"}


class ShortVideo(Base):
    """Video dọc 9:16 dựng từ clip quay thật trong Thư viện (app/short_video.py): máy AI soạn chữ + caption, Z2 dựng
    bằng ffmpeg, người duyệt rồi tải về đăng tay, ghi link đã đăng để đo."""
    __tablename__ = "short_videos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))                     # tên nội bộ
    brief: Mapped[str] = mapped_column(Text, default="")                # ý chính người tạo muốn nói (có thể có giá)
    kind: Mapped[str] = mapped_column(String(6), default="DUNG")        # SHORT_VIDEO_KINDS
    planned_on: Mapped[date | None] = mapped_column(Date, nullable=True)  # ngày dự kiến đăng (Lịch đa kênh)
    channels: Mapped[list] = mapped_column(JSONB, default=list)         # kênh dự kiến đăng (mã SHORT_VIDEO_CHANNELS)
    # Kế hoạch nội dung: {"topic", "product", "keyword", "audience", "key_message", "cta", "length", "code", "co_gia"}
    plan: Mapped[dict] = mapped_column(JSONB, default=dict)
    one_plan_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # id mục kế hoạch video bên ONE
    one_posted_url: Mapped[str | None] = mapped_column(String(500), nullable=True)  # link đã báo ONE (ONE-191)
    one_reason: Mapped[str] = mapped_column(String(12), default="", server_default="")  # mã lý do app bỏ (one_giao)
    # [{"asset": id, "start": giây, "len": giây, "text": chữ trên hình}] theo thứ tự phát
    clips: Mapped[list] = mapped_column(JSONB, default=list)
    hook: Mapped[str] = mapped_column(String(120), default="")          # tiêu đề to 3 giây đầu
    cta: Mapped[str] = mapped_column(String(120), default="")           # câu kêu gọi ở khung cuối
    music: Mapped[str] = mapped_column(String(200), default="")         # file trong media/_nhac, trống: không nhạc
    keep_sound: Mapped[bool] = mapped_column(Boolean, default=True)     # giữ tiếng gốc của clip
    status: Mapped[str] = mapped_column(String(12), default="NHAP")     # SHORT_VIDEO_STATUSES
    # Dựng trên Z2: "" xong / chưa dựng, CHO chờ dựng, DANG đang dựng, LOI lỗi
    render: Mapped[str] = mapped_column(String(6), default="")
    render_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    render_note: Mapped[str] = mapped_column(String(300), default="")
    file: Mapped[str] = mapped_column(String(200), default="")          # MP4 đã dựng (trong thư mục ảnh)
    dirty: Mapped[bool] = mapped_column(Boolean, default=True)          # đã sửa sau lần dựng cuối
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    nbytes: Mapped[int] = mapped_column(BigInteger, default=0)
    # Máy AI soạn chữ: "" / CHO / DANG / XONG / LOI
    ai: Mapped[str] = mapped_column(String(6), default="")
    ai_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_error: Mapped[str] = mapped_column(String(300), default="")
    caption: Mapped[str] = mapped_column(Text, default="")              # chữ đăng kèm video
    hashtags: Mapped[str] = mapped_column(String(500), default="")
    note: Mapped[str] = mapped_column(Text, default="")                 # góp ý khi trả về
    # [{"kenh": SHORT_VIDEO_CHANNELS, "url", "at", "by", "views"}]
    posts: Mapped[list] = mapped_column(JSONB, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    approved_by: Mapped[str] = mapped_column(String(120), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship()


# ---------- Sàn TMĐT chỉ đọc (Shopee, TikTok Shop), T6 lộ trình kênh, làm sớm 11/12/2026 ----------
MARKETPLACES = {"SHOPEE": "Shopee", "TIKTOK": "TikTok Shop"}


class MarketplaceConnection(Base):
    """Nối shop Shopee / TikTok Shop của khách bằng app "nhà bán tự làm" (Shopee Seller In-house, TikTok Shop
    Seller in-house / Custom). CHỈ ĐỌC đơn + sản phẩm: app không ghi gì lên sàn.

    Secret và mã đăng nhập lưu mã hóa (app/marketplace.py), không hiện lại trên màn hình.
    """
    __tablename__ = "marketplace_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(8), primary_key=True)        # MARKETPLACES
    app_id: Mapped[str] = mapped_column(String(40), default="")             # Shopee Partner ID / TikTok App key
    service_id: Mapped[str] = mapped_column(String(40), default="")         # TikTok: Service ID (link ủy quyền)
    app_secret_enc: Mapped[str] = mapped_column(Text, default="")
    shop_id: Mapped[str] = mapped_column(String(40), default="")
    shop_name: Mapped[str] = mapped_column(String(200), default="")
    shop_cipher: Mapped[str] = mapped_column(String(200), default="")       # TikTok: mã shop dùng khi gọi API
    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    orders_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # mốc đọc đơn kế
    orders_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    products_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_summary: Mapped[str] = mapped_column(String(300), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class MarketplaceProduct(Base):
    """Sản phẩm đang bán trên sàn (đọc về), ghép với mã hàng ERP qua SKU để báo lệch giá / tồn. Không ghi lên sàn."""
    __tablename__ = "marketplace_products"
    __table_args__ = (
        UniqueConstraint("client_id", "channel", "item_id", "sku", name="marketplace_products_key"),
        ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                             name="marketplace_products_product_cung_khach", ondelete="SET NULL (product_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(8))
    item_id: Mapped[str] = mapped_column(String(40))
    sku: Mapped[str] = mapped_column(String(80), default="")
    name: Mapped[str] = mapped_column(String(300), default="")
    price: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stock: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="")
    product_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # sản phẩm app quản lý ghép theo SKU
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    product: Mapped["Product | None"] = relationship(
        primaryjoin="and_(MarketplaceProduct.product_id == Product.id, MarketplaceProduct.client_id == Product.client_id)",
        foreign_keys="[MarketplaceProduct.product_id]", viewonly=True)
