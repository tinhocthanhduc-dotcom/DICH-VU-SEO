"""Cấu trúc bảng. Mọi dữ liệu nghiệp vụ gắn với một khách hàng (client_id) để nhiều khách dùng chung một app."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# Vai trò: chủ (thấy và sửa mọi thứ, quản lý tài khoản), biên tập (chỉ khách được giao).
ROLES = {"owner": "Chủ", "approver": "Người duyệt", "editor": "Nhân viên"}  # app/permissions.py
CLIENT_STATUSES = {"PROSPECT": "Đang tư vấn", "ACTIVE": "Đang phục vụ", "PAUSED": "Tạm dừng", "ENDED": "Đã kết thúc"}
# Máy viết bài trên Z2: Codex (gói ChatGPT) hoặc Claude Code (gói Claude). Cả hai đều không tốn API.
WRITERS = {"CODEX": "Codex trên Z2", "CLAUDE": "Claude trên Z2"}
PACKAGES = {
    "KHAO_SAT": "Khảo sát ban đầu",
    "SEO_DIA_PHUONG": "SEO địa phương",
    "MANG_XA_HOI": "Nội dung mạng xã hội",
    "TRON_GOI": "Trọn gói",
    "NOI_BO": "Nội bộ (không thu phí)",
}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="editor")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Tăng lên khi khóa tài khoản hoặc đổi mật khẩu để mọi phiên cũ hết hiệu lực.
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    zalo_chat_id: Mapped[str] = mapped_column(String(40), default="", server_default="")  # nhắc việc đúng người (app/zalo.py)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"

    @property
    def can_review(self) -> bool:
        """Chủ hoặc Người duyệt (việc cụ thể còn xét thêm ở app/permissions.py)."""
        return self.role in ("owner", "approver")


class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)  # KH001, KH002...
    name: Mapped[str] = mapped_column(String(200))
    industry: Mapped[str] = mapped_column(String(200), default="")
    website: Mapped[str] = mapped_column(String(300), default="")
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(20), default="PROSPECT")
    package: Mapped[str] = mapped_column(String(30), default="KHAO_SAT")
    monthly_fee: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # đồng/tháng, trống nếu chưa chốt
    contract_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    contract_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    ai_writer: Mapped[str] = mapped_column(String(10), default="CODEX")   # máy viết mặc định của khách
    # Đợt 4 (D4-2): {"mode": NOI_BO_CLI | BYOK | NEN_TANG_API}. Trống: khách Nội bộ dùng gói CLI, khách ngoài phải BYOK.
    ai_policy: Mapped[dict] = mapped_column(JSONB, default=dict)
    auto_write: Mapped[bool] = mapped_column(Boolean, default=True)      # bài mới tự vào hàng chờ viết
    weekly_posts: Mapped[int] = mapped_column(Integer, default=0)        # tự lập lịch: số bài web mỗi tuần, 0 là tắt
    web_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # lần lấy bài từ web
    alt_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # lần quét alt ảnh
    web_sync_error: Mapped[str] = mapped_column(Text, default="")
    gsc_site: Mapped[str] = mapped_column(String(300), default="")    # Search Console: sc-domain:abc.vn hoặc https://abc.vn/
    ga4_property: Mapped[str] = mapped_column(String(30), default="")  # GA4: mã thuộc tính (dãy số)
    gsc_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # lần tìm việc tối ưu
    gsc_scan_error: Mapped[str] = mapped_column(Text, default="")
    review_link: Mapped[str] = mapped_column(String(300), default="")  # link xin đánh giá Google (g.page/r/.../review)
    # Đội AI (app/team.py): bật thì Trưởng nhóm giao việc mỗi sáng Thứ 2; hạn mức tuần {"bo_anh": 2, "anh_dd": 3}
    team_on: Mapped[bool] = mapped_column(Boolean, default=False)
    team_quota: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Marketing 2.0 Đợt 1: khóa các thẻ đang ẩn khỏi menu của khách (app/web/nav.py). Chỉ ẩn lối vào, dữ liệu và việc máy giữ nguyên.
    hidden_tabs: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    brand: Mapped["BrandProfile | None"] = relationship(back_populates="client", uselist=False)


class TabView(Base):
    """Lượt người mở từng màn hình, cộng theo ngày (app/tab_views.py). Không ghi ai mở, không ghi địa chỉ đầy đủ."""
    __tablename__ = "tab_views"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    key: Mapped[str] = mapped_column(String(60), primary_key=True)   # khóa thẻ của khách ("cal", "email"…) hoặc "/video-ngan"
    views: Mapped[int] = mapped_column(Integer, default=0)


class BrandProfile(Base):
    """Hồ sơ thương hiệu: mọi công cụ viết bài, làm ảnh, làm video đọc từ đây để giữ đúng giọng và hình của khách."""
    __tablename__ = "brand_profiles"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    description: Mapped[str] = mapped_column(Text, default="")      # giới thiệu ngắn về doanh nghiệp
    services: Mapped[str] = mapped_column(Text, default="")         # mỗi dòng một dịch vụ/sản phẩm chính
    areas: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)  # khu vực phục vụ
    customers: Mapped[str] = mapped_column(Text, default="")        # khách hàng của họ là ai
    voice: Mapped[str] = mapped_column(Text, default="")            # giọng văn, cách xưng hô
    selling_points: Mapped[str] = mapped_column(Text, default="")   # điểm mạnh nên nhắc
    forbidden: Mapped[str] = mapped_column(Text, default="")        # điều không được nói (giá, cam kết, đối thủ)
    colors: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list)  # mã màu #RRGGBB
    font: Mapped[str] = mapped_column(String(100), default="")
    logo_url: Mapped[str] = mapped_column(String(500), default="")
    # Logo tải lên để đóng vào ảnh (PNG nền trong), đường dẫn trong thư mục ảnh. Trống là chưa có.
    logo_file: Mapped[str] = mapped_column(String(200), default="")
    # Khối logo ngang trên ảnh (mẫu Thông số): tên in to cạnh biểu tượng + khẩu hiệu ngắn bên dưới
    short_name: Mapped[str] = mapped_column(String(60), default="")
    tagline: Mapped[str] = mapped_column(String(80), default="")
    # Logo hãng anh tải lên: {"HP": "kh1/logo/abc.png", "Canon": ...}, in cạnh tên máy
    maker_logos: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship(back_populates="brand")


class ClientMember(Base):
    """Biên tập viên được giao khách nào thì chỉ thấy khách đó. Chủ thấy tất cả."""
    __tablename__ = "client_members"
    __table_args__ = (UniqueConstraint("client_id", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)


# ---------- Nội dung ----------

KEYWORD_SOURCES = {"GOOGLE_GOI_Y": "Gợi ý Google", "NHAP_TAY": "Nhập tay", "SEARCH_CONSOLE": "Search Console"}
KEYWORD_STATUSES = {"NEW": "Mới", "CHOSEN": "Đã chọn", "SKIPPED": "Bỏ qua"}
CHANNELS = {"WEB": "Bài web", "FACEBOOK": "Facebook", "ZALO": "Zalo OA", "GOOGLE": "Google Business"}
# Vòng đời một bài. Chỉ bài Đã duyệt mới được đưa lên web hay đánh dấu đã đăng.
CONTENT_STATUSES = {
    "IDEA": "Ý tưởng",
    "DRAFT": "Có nháp",
    "TEAM_OK": "Nhóm đã duyệt",
    "CLIENT_REVIEW": "Chờ khách duyệt",
    "CHANGES": "Khách yêu cầu sửa",
    "APPROVED": "Đã duyệt",
    "ON_WEB_DRAFT": "Đã lên web, chờ đăng",
    "PUBLISHED": "Đã đăng",
    "DROPPED": "Đã bỏ",   # bài trùng / không dùng: ẩn khỏi Lịch, không xóa, bấm Lấy lại được (10/12/2026)
}


class Keyword(Base):
    __tablename__ = "keywords"
    __table_args__ = (UniqueConstraint("client_id", "keyword_plain"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    keyword: Mapped[str] = mapped_column(String(200))
    keyword_plain: Mapped[str] = mapped_column(String(200))  # bỏ dấu, chữ thường: chống trùng
    area: Mapped[str] = mapped_column(String(100), default="")
    source: Mapped[str] = mapped_column(String(20), default="NHAP_TAY")
    status: Mapped[str] = mapped_column(String(10), default="NEW")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContentItem(Base):
    __tablename__ = "content_items"
    __table_args__ = (UniqueConstraint("client_id", "id", name="content_items_client_id_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    keyword_id: Mapped[int | None] = mapped_column(ForeignKey("keywords.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(300))
    channel: Mapped[str] = mapped_column(String(20), default="WEB")
    planned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="IDEA")
    request_note: Mapped[str] = mapped_column(Text, default="")      # yêu cầu thêm khi viết
    meta_description: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")              # Markdown đơn giản
    review_token: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    client_feedback: Mapped[str] = mapped_column(Text, default="")
    wp_post_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wp_edit_link: Mapped[str] = mapped_column(String(500), default="")
    # Ảnh đại diện người chọn: "anh:<mã ảnh đăng kèm>" hoặc "thu-vien:<mã ảnh Thư viện>"; trống = app tự chọn.
    featured_ref: Mapped[str] = mapped_column(String(30), default="")
    # Nhờ Codex trên Z2 viết: QUEUED (chờ), RUNNING (đang viết), FAILED (lỗi), trống là không có việc.
    ai_status: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ai_writer: Mapped[str | None] = mapped_column(String(10), nullable=True)  # trống: theo máy mặc định của khách
    # Bài cập nhật bài cũ đang có trên web ("post:123" / "page:45"): duyệt xong thì thay nội dung bài đó, không tạo bài mới.
    update_ref: Mapped[str] = mapped_column(String(30), default="")
    update_source: Mapped[str] = mapped_column(Text, default="")   # chữ của bài cũ lúc tạo, gửi máy viết lại
    chat_url: Mapped[str] = mapped_column(String(500), default="")     # link chia sẻ ChatGPT (nhập bài từ chat)
    chat_source: Mapped[str] = mapped_column(Text, default="")         # toàn văn cuộc chat, máy viết lọc kết luận cuối
    # Bản cũ trên web ngay trước khi thay (title/content/excerpt/featured_media/at), để bấm Hoàn tác; restored_at khi đã trả lại.
    update_backup: Mapped[dict] = mapped_column(JSONB, default=dict)
    dup_note: Mapped[str] = mapped_column(Text, default="")  # lúc tạo thấy có thể trùng bài nào (không tự viết)
    # Bài giới thiệu sản phẩm (app/product_post.py): mục đích, sản phẩm trên web ("product:<mã WP>"), trang đích,
    # dữ liệu sản phẩm lúc tạo (tên, model, SKU, ảnh, link), thông số dùng chung cho ảnh và bài, đã kiểm thông số chưa.
    purpose: Mapped[str] = mapped_column(String(15), default="")
    product_ref: Mapped[str] = mapped_column(String(30), default="")
    target_url: Mapped[str] = mapped_column(String(1000), default="")
    product_data: Mapped[dict] = mapped_column(JSONB, default=dict)
    specs: Mapped[list] = mapped_column(JSONB, default=list)
    maker: Mapped[str] = mapped_column(String(40), default="")
    specs_checked: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Soát chéo (app/cross_check.py): {status, by, tries, notes, score, at}; {} = chưa soát
    qc: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Bài sinh từ mục kế hoạch nội dung của ONE (ONE-190): id mục bên ONE; link đã báo ONE "đã đăng" ("" = đã báo
    # nhưng không có link, None = chưa báo).
    one_plan_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    one_posted_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship()
    keyword: Mapped[Keyword | None] = relationship()
    events: Mapped[list["ContentEvent"]] = relationship(order_by="ContentEvent.id.desc()",
                                                        cascade="all, delete-orphan")
    images: Mapped[list["ContentImage"]] = relationship(order_by="ContentImage.id", cascade="all, delete-orphan")
    image_jobs: Mapped[list["ImageJob"]] = relationship(order_by="ImageJob.id", cascade="all, delete-orphan")


class ContentEvent(Base):
    """Lịch sử từng bài: ai soạn, ai duyệt, khách góp ý gì."""
    __tablename__ = "content_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    content_id: Mapped[int] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(200))
    note: Mapped[str] = mapped_column(Text, default="")


class WebConnection(Base):
    """Kết nối WordPress của khách. Mật khẩu ứng dụng lưu mã hóa bằng khóa trong deploy/.env."""
    __tablename__ = "web_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    wp_url: Mapped[str] = mapped_column(String(300))
    wp_user: Mapped[str] = mapped_column(String(100))
    wp_password_enc: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


WEB_KINDS = {"post": "Bài viết", "page": "Trang", "product": "Sản phẩm", "product_cat": "Danh mục SP"}


class WebItem(Base):
    """Bài viết, trang, sản phẩm đang có trên web của khách (lấy về bằng nút "Lấy bài từ web").

    Dùng để quét trùng trước khi viết, gợi ý dẫn link nội bộ, và cho Xưởng ảnh lấy ảnh có sẵn để sửa.
    """
    __tablename__ = "web_items"
    __table_args__ = (UniqueConstraint("client_id", "kind", "wp_id", name="web_items_unique"),
                      UniqueConstraint("client_id", "id", name="web_items_client_id_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    wp_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(500))
    slug: Mapped[str] = mapped_column(String(300), default="")
    link: Mapped[str] = mapped_column(String(1000), default="")
    sku: Mapped[str] = mapped_column(String(100), default="")          # mã sản phẩm WooCommerce (trống nếu web không ghi)
    specs: Mapped[list] = mapped_column(JSONB, default=list)            # thông số sản phẩm [[giá trị, nhãn]]
    categories: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")  # danh mục SP
    excerpt: Mapped[str] = mapped_column(Text, default="")
    featured_image: Mapped[str] = mapped_column(String(1000), default="")   # ảnh đại diện
    gallery: Mapped[list[str]] = mapped_column(JSONB, default=list)          # ảnh album sản phẩm
    body_images: Mapped[list[str]] = mapped_column(JSONB, default=list)      # ảnh trong nội dung / mô tả
    out_links: Mapped[list[str]] = mapped_column(JSONB, default=list)        # link trong nội dung (đếm link nội bộ)
    content: Mapped[str] = mapped_column(Text, default="")                    # thân bài / mô tả (HTML) để chấm điểm
    seo: Mapped[dict] = mapped_column(JSONB, default=dict)          # Yoast: {"title", "description"}; {} = web không có Yoast
    gsc: Mapped[dict] = mapped_column(JSONB, default=dict)          # Search Console 28 ngày: clicks, impr, pos, query
    conflicts: Mapped[list[dict]] = mapped_column(JSONB, default=list)  # từ khóa mà bài khác của mình cũng đang tranh
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)   # điểm SEO 0–100, trống = chưa chấm
    score_detail: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    main_keyword: Mapped[str] = mapped_column(String(300), default="")  # từ khóa chính dùng để chấm
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Alt ảnh: vấn đề của alt hiện tại và trạng thái sửa.
ALT_PROBLEMS = {"THIEU": "Thiếu alt", "TEN_FILE": "Alt là tên file", "NGAN": "Alt quá ngắn", "DAI": "Alt quá dài"}
ALT_STATUSES = {"CAN_SUA": "Cần sửa", "DA_SUA": "Máy đã sửa", "OK": "Đạt", "BO_QUA": "Đã hoàn tác, không tự sửa"}


class ImageAlt(Base):
    """Một ảnh trong thư viện ảnh WordPress của khách và alt của nó (lấy về bằng nút "Quét ảnh trên web").

    Máy AI trên Z2 nhìn ảnh viết alt, app ghi thẳng lên web (không chờ duyệt). applied giữ alt cũ để hoàn tác.
    """
    __tablename__ = "image_alts"
    __table_args__ = (UniqueConstraint("client_id", "wp_media_id", name="image_alts_unique"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    wp_media_id: Mapped[int] = mapped_column(BigInteger)
    src: Mapped[str] = mapped_column(String(1000), default="")
    file_name: Mapped[str] = mapped_column(String(300), default="")
    wp_title: Mapped[str] = mapped_column(String(500), default="")
    alt: Mapped[str] = mapped_column(String(500), default="")          # alt đang có trên web
    problem: Mapped[str] = mapped_column(String(10), default="")        # ALT_PROBLEMS, trống là đạt
    used_in: Mapped[list[dict]] = mapped_column(JSONB, default=list)    # [{kind, wp_id, title, slot}]
    status: Mapped[str] = mapped_column(String(10), default="CAN_SUA")
    suggested: Mapped[str] = mapped_column(String(300), default="")
    ai_status: Mapped[str | None] = mapped_column(String(10), nullable=True)  # RUNNING, FAILED (thôi không thử)
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()


class WorkerHeartbeat(Base):
    """Lần cuối máy viết bài (Codex trên Z2) hỏi việc: để biết nó còn chạy không."""
    __tablename__ = "worker_heartbeats"
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ---------- Ảnh ----------

class ContentImage(Base):
    """Ảnh ghép theo khung thương hiệu, gắn với một bài: duyệt bài là duyệt luôn ảnh, sửa ảnh thì bài về nháp."""
    __tablename__ = "content_images"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_id: Mapped[int] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"))
    template: Mapped[str] = mapped_column(String(20))     # mẫu: images.TEMPLATES
    size: Mapped[str] = mapped_column(String(10))         # cỡ: images.SIZES
    tag: Mapped[str] = mapped_column(String(60), default="")
    headline: Mapped[str] = mapped_column(String(200))
    subline: Mapped[str] = mapped_column(String(300), default="")
    show_phone: Mapped[bool] = mapped_column(Boolean, default=True)
    photo1: Mapped[str] = mapped_column(String(200), default="")  # ảnh gốc đã tải lên (đường dẫn trong thư mục ảnh)
    photo2: Mapped[str] = mapped_column(String(200), default="")
    file: Mapped[str] = mapped_column(String(200))                # ảnh đã ghép (JPEG)
    wp_media_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # đã tải lên thư viện ảnh WordPress
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ImageJob(Base):
    """Việc nhờ Codex trên Z2 vẽ ảnh nền. Vẽ xong app ghép vào mẫu rồi xóa việc.

    Việc của một bài (content_id) hoặc của một phiếu Xưởng ảnh (project_id), đúng một trong hai.
    """
    __tablename__ = "image_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_id: Mapped[int | None] = mapped_column(ForeignKey("content_items.id", ondelete="CASCADE"), nullable=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("media_projects.id", ondelete="CASCADE"),
                                                   nullable=True)
    template: Mapped[str] = mapped_column(String(20))
    sizes: Mapped[list[str]] = mapped_column(ARRAY(String(10)))
    tag: Mapped[str] = mapped_column(String(60), default="")
    headline: Mapped[str] = mapped_column(String(200))
    subline: Mapped[str] = mapped_column(String(300), default="")
    show_phone: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(String(300), default="")      # dặn thêm khi vẽ
    # Ảnh giữa bài: mô tả chỗ [ẢNH: ...] máy viết để lại; vẽ xong thì thay đúng dòng đó (trống = ảnh mẫu của bài).
    slot: Mapped[str] = mapped_column(String(300), default="")
    # Ảnh chụp thật trong Thư viện làm gốc (10/12/2026): Gemini chỉnh từ ảnh này thay vì vẽ mới; Gemini không làm
    # được thì app dùng thẳng ảnh thật, không nhờ Codex vẽ.
    base_asset_id: Mapped[int | None] = mapped_column(ForeignKey("media_assets.id", ondelete="SET NULL"),
                                                      nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="QUEUED")  # QUEUED, RUNNING, FAILED
    error: Mapped[str] = mapped_column(Text, default="")
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------- Xưởng ảnh và Thư viện ----------

MEDIA_SOURCES = {"SAN_PHAM": "Sản phẩm trên web", "BAI_WEB": "Bài viết trên web", "BAI_VIET": "Bài viết trong app",
                 "TU_DO": "Chủ đề tự do"}
# Làm lại một ảnh đang có trên web: ảnh đại diện, ảnh album sản phẩm, ảnh trong mô tả / trong bài.
WEB_SLOTS = {"FEATURED": "Ảnh đại diện", "GALLERY": "Ảnh album", "INLINE": "Ảnh trong mô tả / trong bài"}
# Mục đích đăng (chỗ ảnh sẽ nằm): gợi ý cỡ (images.SIZES) và mẫu (studio.PURPOSE_TEMPLATE).
MEDIA_PURPOSES = {
    "FACEBOOK": ("Bài Facebook / Zalo", ["VUONG", "DOC"]),
    "WEB": ("Ảnh đại diện bài web", ["NGANG"]),
    "SAN_PHAM": ("Ảnh sản phẩm trên web", ["VUONG"]),
    "BANNER": ("Banner web", ["BANNER"]),
    "STORY": ("Story / Reels", ["STORY"]),
    "BIA": ("Ảnh bìa Facebook / Zalo OA", ["BIA_FB"]),
    "GOOGLE": ("Google Business", ["GBP"]),
    "YOUTUBE": ("Ảnh bìa YouTube", ["YOUTUBE"]),
    "TAT_CA": ("Dùng nhiều nơi", ["VUONG", "DOC", "NGANG"]),
}
# Vòng đời phiếu làm ảnh. Duyệt xong thì ảnh vào Thư viện (Sẵn dùng), không phải duyệt lại khi dùng ở bài khác.
MEDIA_STATUSES = {
    "DRAFT": "Đang làm",
    "TEAM_OK": "Nhóm đã duyệt",
    "CLIENT_REVIEW": "Chờ khách duyệt",
    "CHANGES": "Khách yêu cầu sửa",
    "DONE": "Đã vào thư viện",
}
ASSET_KINDS = {"ANH": "Ảnh thành phẩm", "GOC": "Tư liệu gốc", "VID": "Video chụp thật"}
ASSET_STATUSES = {"DRAFT": "Bản thử", "READY": "Sẵn dùng", "RETIRED": "Ngừng dùng"}


class MediaReview(Base):
    """Một link duyệt gộp nhiều phiếu ảnh của cùng một khách."""
    __tablename__ = "media_reviews"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    token: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()
    projects: Mapped[list["MediaProject"]] = relationship(back_populates="review", order_by="MediaProject.id")


class MediaProject(Base):
    """Phiếu làm ảnh trong Xưởng ảnh: một nguồn nội dung, một dòng chữ, ra một hoặc nhiều cỡ ảnh."""
    __tablename__ = "media_projects"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    source_type: Mapped[str] = mapped_column(String(10))           # MEDIA_SOURCES
    source_ref: Mapped[str] = mapped_column(String(60), default="")  # mã sản phẩm web / mã bài
    source_title: Mapped[str] = mapped_column(String(300))
    source_text: Mapped[str] = mapped_column(Text, default="")
    source_url: Mapped[str] = mapped_column(String(500), default="")
    purpose: Mapped[str] = mapped_column(String(10), default="FACEBOOK")
    template: Mapped[str] = mapped_column(String(20), default="SAN_PHAM")
    sizes: Mapped[list[str]] = mapped_column(ARRAY(String(10)), default=list)
    tag: Mapped[str] = mapped_column(String(60), default="")
    headline: Mapped[str] = mapped_column(String(200), default="")
    subline: Mapped[str] = mapped_column(String(300), default="")
    show_phone: Mapped[bool] = mapped_column(Boolean, default=True)
    photo1: Mapped[str] = mapped_column(String(200), default="")
    photo2: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(15), default="DRAFT")
    review_id: Mapped[int | None] = mapped_column(ForeignKey("media_reviews.id", ondelete="SET NULL"), nullable=True)
    client_feedback: Mapped[str] = mapped_column(Text, default="")
    # Làm lại ảnh đang có trên web: duyệt xong thì thay lên đúng chỗ, giữ thông tin ảnh cũ để hoàn tác.
    target_kind: Mapped[str] = mapped_column(String(10), default="")   # "", PRODUCT, POST
    target_id: Mapped[str] = mapped_column(String(30), default="")
    target_slot: Mapped[str] = mapped_column(String(10), default="")   # WEB_SLOTS
    target_src: Mapped[str] = mapped_column(String(1000), default="")  # link ảnh cũ trên web
    target_media_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # mã ảnh cũ trong WordPress
    replaced: Mapped[dict] = mapped_column(JSONB, default=dict)        # {media_id, src, at, by} khi đã thay
    batch: Mapped[str] = mapped_column(String(30), default="", index=True)  # mã lô khi làm hàng loạt
    # Việc chữ của máy AI trên Z2 (một việc mỗi lúc): KE_HOACH = soạn chữ, chọn mẫu và ảnh; SOAT = xem ảnh ghép xong.
    ai_task: Mapped[str] = mapped_column(String(10), default="")
    ai_status: Mapped[str] = mapped_column(String(10), default="")      # QUEUED | RUNNING | FAILED | "" (không có việc)
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_error: Mapped[str] = mapped_column(String(500), default="")
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)          # số lượt máy tự vẽ lại (tối đa studio_auto.MAX_TRIES)
    qc: Mapped[dict] = mapped_column(JSONB, default=dict)              # kết quả AI soát ảnh {ok, note, at, by}
    background: Mapped[str] = mapped_column(String(200), default="")   # nền AI vẽ (mẫu Sản phẩm trên nền AI)
    # Mẫu Thông số sản phẩm: [[giá trị, nhãn], ...] tối đa 8 ô, và hãng in cạnh tên máy (trống = tự nhận từ tên)
    specs: Mapped[list] = mapped_column(JSONB, default=list)
    maker: Mapped[str] = mapped_column(String(40), default="")
    # Sửa nhanh ảnh web (mẫu Giữ nguyên / Chỉ logo): phóng, xoay, dời ảnh và chỗ đặt logo, xem app/image_frame.py
    frame: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Bộ ảnh sản phẩm (app/product_sets.py): số thứ tự ảnh trong bộ "01".."05" (batch = mã bộ), chữ trên nút liên hệ
    set_slot: Mapped[str] = mapped_column(String(2), default="")
    cta: Mapped[str] = mapped_column(String(30), default="")
    layout: Mapped[dict] = mapped_column(JSONB, default=dict)  # nội dung mẫu Kết nối / Chọn mua / Mực (app/image_set.py)
    history: Mapped[list] = mapped_column(JSONB, default=list)     # [{at, actor, action, note}]
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship()
    review: Mapped[MediaReview | None] = relationship(back_populates="projects")
    assets: Mapped[list["MediaAsset"]] = relationship(order_by="MediaAsset.id", back_populates="project")
    image_jobs: Mapped[list[ImageJob]] = relationship(order_by="ImageJob.id", cascade="all, delete-orphan")


class ProductSheet(Base):
    """Hồ sơ sản phẩm cho bộ ảnh: thông số kèm nguồn, người duyệt tick "đã xác nhận" thì mới in lên ảnh."""
    __tablename__ = "product_sheets"
    __table_args__ = (UniqueConstraint("client_id", "product_ref", name="uq_product_sheet"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    product_ref: Mapped[str] = mapped_column(String(30))            # mã sản phẩm WooCommerce
    title: Mapped[str] = mapped_column(String(300))
    url: Mapped[str] = mapped_column(String(500), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    photo: Mapped[str] = mapped_column(String(200), default="")     # ảnh sản phẩm chính (tư liệu gốc)
    file_slug: Mapped[str] = mapped_column(String(80), default="")  # đầu tên file: hp-laser-108w
    cta: Mapped[str] = mapped_column(String(10), default="TU_VAN")  # product_sets.CTAS
    rows: Mapped[list] = mapped_column(JSONB, default=list)         # [{label, value, source, ok}]
    batch: Mapped[str] = mapped_column(String(30), default="")      # mã bộ ảnh đang làm (media_projects.batch)
    # Nội dung ảnh 02/04/05: {"ports": {photo, points}, "choose": {fit, features, notes}, "toner": {photo, oem, ...}}
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)
    history: Mapped[list] = mapped_column(JSONB, default=list)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship()


class MediaAsset(Base):
    """Thư viện của khách: ảnh thành phẩm (đã duyệt thì Sẵn dùng) và tư liệu gốc (ảnh chụp thật chưa chỉnh)."""
    __tablename__ = "media_assets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(5), default="ANH")    # ASSET_KINDS
    project_id: Mapped[int | None] = mapped_column(ForeignKey("media_projects.id", ondelete="SET NULL"),
                                                   nullable=True)
    content_image_id: Mapped[int | None] = mapped_column(ForeignKey("content_images.id", ondelete="SET NULL"),
                                                         nullable=True, unique=True)
    template: Mapped[str] = mapped_column(String(20), default="")
    size: Mapped[str] = mapped_column(String(10), default="")
    file: Mapped[str] = mapped_column(String(200))
    headline: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(String(500), default="")  # câu mô tả: chữ thay thế, để AI tìm ảnh
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(80)), default=list)
    status: Mapped[str] = mapped_column(String(10), default="DRAFT")
    expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    wp_media_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    # Trình sửa ảnh: bản này sửa từ ảnh nào, sửa gì (cắt, xoay, chữ, tách nền…)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True,
                                                  index=True)
    edit_note: Mapped[str] = mapped_column(String(300), default="")
    # Video chụp thật (kind VID): Z2 nén bằng ffmpeg sau khi tải lên. proc: "" xong, CHO chờ nén, NEN đang nén, LOI lỗi.
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)   # giây
    nbytes: Mapped[int] = mapped_column(BigInteger, default=0)              # dung lượng file trên Z2
    proc: Mapped[str] = mapped_column(String(10), default="")
    proc_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    proc_note: Mapped[str] = mapped_column(String(300), default="")
    # Máy AI trên Z2 tự viết mô tả + gắn thẻ (app/media_tagging.py): "" / CHO / DANG / XONG / LOI
    ai_tag: Mapped[str] = mapped_column(String(10), default="")
    ai_tag_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_tag_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_tag_error: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()
    project: Mapped[MediaProject | None] = relationship(back_populates="assets")


# ---------- Báo cáo tháng ----------

class AppFlag(Base):
    """Cờ chung cả app (vd. công tắc Dừng tự đăng): tên + giá trị JSON. Không chứa bí mật."""
    __tablename__ = "app_flags"
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class AppSecret(Base):
    """Bí mật dùng chung cả app (khóa tài khoản dịch vụ Google), lưu mã hóa bằng khóa trong deploy/.env."""
    __tablename__ = "app_secrets"
    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    value_enc: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class MonthlyReport(Base):
    """Báo cáo một tháng của một khách: số liệu Search Console + GA4 + việc đã làm, chụp lại lúc bấm Lấy số liệu."""
    __tablename__ = "monthly_reports"
    __table_args__ = (UniqueConstraint("client_id", "month", name="monthly_reports_client_month"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    month: Mapped[date] = mapped_column(Date)                      # ngày 1 của tháng
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")            # nhận xét của nhóm, khách đọc được
    share_token: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    fetched_by: Mapped[str] = mapped_column(String(120), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    client: Mapped[Client] = relationship()


OPPORTUNITY_KINDS = {
    "SAT_TOP": "Sát trang 1",       # vị trí 8–20, nhiều lượt hiện: bổ sung bài là dễ lên trang 1
    "IT_BAM": "Hiện nhiều, ít bấm",  # đã ở top nhưng ít người bấm: viết lại tiêu đề, mô tả
    "KHONG_HIEN": "Gần như không hiện",  # bài app đăng hơn 30 ngày mà Google gần như không cho hiện
}


class SeoOpportunity(Base):
    """Việc nên tối ưu, máy tìm từ Search Console 28 ngày gần nhất. Người bấm "Tạo bài cập nhật" mới thành việc."""
    __tablename__ = "seo_opportunities"
    __table_args__ = (UniqueConstraint("client_id", "kind", "page", name="seo_opportunities_unique"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    page: Mapped[str] = mapped_column(String(1000))
    query: Mapped[str] = mapped_column(String(300), default="")
    title: Mapped[str] = mapped_column(String(500), default="")
    wp_ref: Mapped[str] = mapped_column(String(30), default="")      # "post:123" nếu khớp bài trên web
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    impressions: Mapped[int] = mapped_column(Integer, default=0)
    ctr: Mapped[float] = mapped_column(Float, default=0)
    position: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(10), default="NEW")   # NEW | DONE (đã tạo bài) | SKIPPED
    content_id: Mapped[int | None] = mapped_column(ForeignKey("content_items.id", ondelete="SET NULL"), nullable=True)
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()


class ReviewSnapshot(Base):
    """Số sao + số đánh giá Google của khách, ghi tay theo ngày (Google không cho đọc miễn phí)."""
    __tablename__ = "review_snapshots"
    __table_args__ = (UniqueConstraint("client_id", "taken_on", name="review_snapshots_client_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    taken_on: Mapped[date] = mapped_column(Date)
    rating: Mapped[float] = mapped_column(Float)     # 1.0–5.0
    count: Mapped[int] = mapped_column(Integer)      # tổng số đánh giá
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


REPLY_STATUSES = {"CHO_MAY": "Chờ máy soạn", "DANG_SOAN": "Máy đang soạn", "CHO_DUYET": "Chờ duyệt",
                  "DA_DANG": "Đã đăng lên Google", "LOI": "Máy không soạn được"}


class ReviewReply(Base):
    """Một đánh giá Google người dán vào; máy AI trên Z2 soạn câu trả lời, người duyệt rồi tự chép lên Google."""
    __tablename__ = "review_replies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    author: Mapped[str] = mapped_column(String(120), default="")     # tên người đánh giá
    stars: Mapped[int] = mapped_column(Integer)                      # 1–5
    review_text: Mapped[str] = mapped_column(Text, default="")       # có thể trống (chỉ chấm sao)
    reply: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="CHO_MAY")
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    client: Mapped[Client] = relationship()


# Tự tạo liên kết nội bộ (Đợt 4 kế hoạch nội dung).
LINK_STATUSES = {"NEW": "Đề xuất", "APPLIED": "Đã chèn", "SKIPPED": "Bỏ qua", "UNDONE": "Đã hoàn tác"}


class LinkBatch(Base):
    """Một lần chèn link lên một bài trên web (đã có người duyệt). Hoàn tác là gỡ đúng các link đã chèn."""
    __tablename__ = "link_batches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    source_ref: Mapped[str] = mapped_column(String(30))        # "post:12"
    source_title: Mapped[str] = mapped_column(String(500), default="")
    source_link: Mapped[str] = mapped_column(String(1000), default="")
    applied_by: Mapped[str] = mapped_column(String(120), default="")
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    links: Mapped[list["LinkSuggestion"]] = relationship(back_populates="batch", order_by="LinkSuggestion.id")


class LinkSuggestion(Base):
    """Đề xuất: trong bài nguồn có cụm chữ `anchor` nói đúng chủ đề bài đích, nên biến cụm đó thành link."""
    __tablename__ = "link_suggestions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("web_items.id", ondelete="CASCADE"), nullable=True)
    target_id: Mapped[int | None] = mapped_column(ForeignKey("web_items.id", ondelete="CASCADE"), nullable=True)
    anchor: Mapped[str] = mapped_column(String(200))
    context: Mapped[str] = mapped_column(Text, default="")     # câu chứa cụm chữ, để người duyệt đọc
    target_link: Mapped[str] = mapped_column(String(1000), default="")
    inserted: Mapped[str] = mapped_column(Text, default="")    # đúng thẻ <a> đã chèn, để gỡ khi hoàn tác
    status: Mapped[str] = mapped_column(String(10), default="NEW")
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("link_batches.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    source: Mapped[WebItem | None] = relationship(foreign_keys=[source_id])
    target: Mapped[WebItem | None] = relationship(foreign_keys=[target_id])
    batch: Mapped[LinkBatch | None] = relationship(back_populates="links")


# ---------- Bài trùng chủ đề / ăn thịt từ khóa (anh Tuấn chốt 18/11/2026) ----------

DUP_ACTIONS = {"GOP": "Gộp bài yếu vào bài mạnh", "TACH": "Tách hướng chủ đề", "BO_QUA": "Không phải trùng"}
DUP_STATUSES = {"CHO_AI": "Chờ AI xem", "DANG_AI": "AI đang xem", "LOI": "Lỗi, cần xem", "DANG_SUA": "Đang viết lại",
                "CHO_301": "Chờ anh duyệt chuyển hướng", "XONG": "Xong", "BO_QUA": "Bỏ qua (không trùng)",
                "DA_GO": "Đã hoàn tác chuyển hướng"}


class DupFix(Base):
    """Một cặp bài trùng chủ đề trên web: AI chọn Gộp / Tách hướng / Bỏ qua. Gộp: viết lại bài mạnh (tự đăng như bài
    sửa), rồi anh bấm duyệt chuyển hướng 301 bài yếu → bài mạnh (bài yếu về nháp, không xóa, có Hoàn tác)."""
    __tablename__ = "dup_fixes"
    __table_args__ = (UniqueConstraint("client_id", "pair_key", name="dup_fixes_pair"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    pair_key: Mapped[str] = mapped_column(String(60))            # "post:5|post:9" (sắp xếp)
    a_ref: Mapped[str] = mapped_column(String(30))
    b_ref: Mapped[str] = mapped_column(String(30))
    a_title: Mapped[str] = mapped_column(String(500), default="")
    b_title: Mapped[str] = mapped_column(String(500), default="")
    a_link: Mapped[str] = mapped_column(String(1000), default="")
    b_link: Mapped[str] = mapped_column(String(1000), default="")
    similarity: Mapped[float] = mapped_column(Float, default=0)
    query: Mapped[str] = mapped_column(String(300), default="")  # từ khóa Google cho hiện cả 2 bài (nếu có)
    strong_ref: Mapped[str] = mapped_column(String(30), default="")  # bài giữ lại (theo số liệu)
    action: Mapped[str] = mapped_column(String(10), default="")      # DUP_ACTIONS
    reason: Mapped[str] = mapped_column(Text, default="")
    new_angle: Mapped[str] = mapped_column(Text, default="")         # Tách hướng: hướng mới cho bài yếu
    decided_by: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(10), default="CHO_AI")  # DUP_STATUSES
    ai_by: Mapped[str] = mapped_column(String(10), default="")
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # bài viết lại; không đặt khóa ngoại để xóa bài trong app không vướng (advance() tự báo lỗi khi bài mất)
    content_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    redirect: Mapped[dict] = mapped_column(JSONB, default=dict)      # {tu, den, luc, boi, go_luc, go_boi}
    week_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship()

    @property
    def weak_ref(self) -> str:
        return self.b_ref if self.strong_ref == self.a_ref else self.a_ref

    def side(self, ref: str) -> tuple[str, str]:
        """(tiêu đề, link) của một bài trong cặp."""
        return (self.a_title, self.a_link) if ref == self.a_ref else (self.b_title, self.b_link)


# ---------- Đội AI ----------

# Vai trong đội: Đợt 1 có Nghiên cứu, SEO, Thiết kế; Mạng xã hội và Video làm ở đợt sau.
TEAM_ROLES = {"GIAM_DOC": "Giám đốc chiến dịch", "NGHIEN_CUU": "Nghiên cứu", "SEO": "SEO", "THIET_KE": "Thiết kế", "MXH": "Mạng xã hội", "VIDEO": "Video"}
TEAM_KINDS = {
    "QUET_GSC": ("NGHIEN_CUU", "Tìm việc tối ưu từ Search Console"),
    "BAI_MOI": ("SEO", "Viết bài mới"),
    "BAI_SUA": ("SEO", "Sửa bài cũ"),
    "ANH_DD": ("THIET_KE", "Ảnh đại diện bài"),
    "BO_ANH": ("THIET_KE", "Bộ ảnh sản phẩm"),
    "LINK": ("SEO", "Chèn link nội bộ"),
    "BAI_MXH": ("MXH", "Bài mạng xã hội"),
    "DANH_GIA": ("MXH", "Trả lời đánh giá Google"),
    "VIEC_CD": ("GIAM_DOC", "Việc theo kế hoạch chiến dịch"),
    "BAI_TRUNG": ("SEO", "Xử lý bài trùng chủ đề"),
    "CHUYEN_301": ("SEO", "Duyệt chuyển hướng 301 (gộp bài)"),
}
TEAM_STATUSES = {"GIAO": "Đang làm", "CHO_DUYET": "Chờ anh duyệt", "XONG": "Xong", "LOI": "Lỗi, cần xem", "BO": "Đã bỏ"}


class TeamTask(Base):
    """Phiếu Trưởng nhóm AI giao cho một vai: việc gì, vì sao chọn, kết quả kỳ vọng. Trạng thái tự theo bài/phiếu ảnh."""
    __tablename__ = "team_tasks"
    __table_args__ = (UniqueConstraint("client_id", "week_start", "kind", "ref", name="team_tasks_unique"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    week_start: Mapped[date] = mapped_column(Date)                   # Thứ 2 của tuần kế hoạch
    role: Mapped[str] = mapped_column(String(12))                    # TEAM_ROLES
    kind: Mapped[str] = mapped_column(String(10))                    # TEAM_KINDS
    ref: Mapped[str] = mapped_column(String(40), default="")         # "content:12", "sheet:3", "" (việc không gắn gì)
    title: Mapped[str] = mapped_column(String(300))
    reason: Mapped[str] = mapped_column(Text, default="")            # vì sao Trưởng nhóm chọn việc này (số liệu)
    expected: Mapped[str] = mapped_column(Text, default="")          # kết quả kỳ vọng, để đo lại sau
    status: Mapped[str] = mapped_column(String(10), default="GIAO")  # TEAM_STATUSES
    note: Mapped[str] = mapped_column(Text, default="")              # lỗi / ghi chú lúc theo dõi
    due: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Tự đăng có hẹn giờ (đợt 2): lúc phiếu sang Chờ duyệt, lúc Zalo đã báo trước, anh bấm Hoãn thì không tự đăng
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    hold: Mapped[bool] = mapped_column(Boolean, default=False)
    data: Mapped[dict] = mapped_column(JSONB, default=dict)          # vd. phiếu link nội bộ: {"ids": [...]}
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    client: Mapped[Client] = relationship()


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


GBP_STATUSES = {"CHUA_NOI": "Chưa đăng nhập Google", "CHO_DUYET": "Chờ Google duyệt quyền API",
                "CHUA_BAT_API": "Chưa bật API trong Cloud", "CHON_DIA_DIEM": "Chọn địa điểm", "SAN_SANG": "Sẵn sàng",
                "LOI": "Lỗi, cần kết nối lại"}


class GoogleBusinessConnection(Base):
    """Nối hồ sơ Google Business (Google Maps) của khách qua OAuth của dự án Google Cloud của chính khách.

    Quyền Business Profile API phải xin Google duyệt (hạn mức 0 → 300/phút). Mã OAuth client secret và refresh token
    lưu mã hóa (app/google_business.py), không hiện lại trên màn hình. Chỉ đọc; trả lời đánh giá vẫn duyệt tay.
    """
    __tablename__ = "google_business_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    oauth_client_id: Mapped[str] = mapped_column(String(120))
    oauth_secret_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    google_email: Mapped[str] = mapped_column(String(200), default="")
    account_name: Mapped[str] = mapped_column(String(80), default="")     # accounts/123
    location_name: Mapped[str] = mapped_column(String(80), default="")    # locations/456
    location_title: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(14), default="CHUA_NOI")  # GBP_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


YT_STATUSES = {"CHUA_NOI": "Chưa đăng nhập Google", "SAN_SANG": "Sẵn sàng", "LOI": "Lỗi, cần kết nối lại"}
YT_PRIVACY = {"public": "Công khai", "unlisted": "Không công khai (ai có link mới xem)", "private": "Riêng tư"}


class YouTubeConnection(Base):
    """Nối kênh YouTube của khách để tự đăng video ngắn (Shorts) đã duyệt (app/video_youtube.py, 14/12/2026).

    OAuth của dự án Google Cloud của chính khách (có thể dùng chung Client ID với Google Business). Client secret và
    refresh token lưu mã hóa, không hiện lại trên màn hình. Quyền xin: youtube.upload + youtube.readonly.
    """
    __tablename__ = "youtube_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    oauth_client_id: Mapped[str] = mapped_column(String(120))
    oauth_secret_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    google_email: Mapped[str] = mapped_column(String(200), default="")
    channel_id: Mapped[str] = mapped_column(String(40), default="")
    channel_title: Mapped[str] = mapped_column(String(200), default="")
    privacy: Mapped[str] = mapped_column(String(10), default="public")      # YT_PRIVACY: chế độ video đăng lên
    status: Mapped[str] = mapped_column(String(10), default="CHUA_NOI")     # YT_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


TT_STATUSES = {"CHUA_NOI": "Chưa đăng nhập TikTok", "SAN_SANG": "Sẵn sàng", "LOI": "Lỗi, cần kết nối lại"}


class TikTokConnection(Base):
    """Nối tài khoản TikTok của khách để gửi video ngắn đã duyệt vào hộp thư TikTok (app/video_tiktok.py, 14/12/2026).

    App TikTok for Developers của chính khách (Login Kit + Content Posting API, quyền video.upload, chạy Sandbox được).
    Client secret, access token (24 giờ) và refresh token (365 ngày, TikTok có thể đổi mỗi lần làm mới) lưu mã hóa.
    Khác TikTok Shop (bảng marketplace): đây là tài khoản TikTok đăng video.
    """
    __tablename__ = "tiktok_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    client_key: Mapped[str] = mapped_column(String(64))
    client_secret_enc: Mapped[str] = mapped_column(Text, default="")
    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    open_id: Mapped[str] = mapped_column(String(100), default="")
    display_name: Mapped[str] = mapped_column(String(200), default="")
    username: Mapped[str] = mapped_column(String(60), default="")       # @tên TikTok (Chủ nhập) để ghi link video đã đăng
    status: Mapped[str] = mapped_column(String(10), default="CHUA_NOI")  # TT_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


ZL_STATUSES = {"CHUA_NOI": "Chưa đăng nhập Zalo OA", "SAN_SANG": "Sẵn sàng", "LOI": "Lỗi, cần kết nối lại"}


class ZaloOaConnection(Base):
    """Nối Zalo OA của khách để tự đăng video ngắn đã duyệt thành bài viết video trên OA (app/video_zalo.py, 14/12/2026).

    App Zalo for Developers riêng của app Marketing (không dùng chung app của app quản lý để không giành token OA).
    OAuth v4 + PKCE. Access token ~25 giờ, refresh token 3 tháng và chỉ dùng được 1 lần (mỗi lần làm mới phải lưu mã mới).
    """
    __tablename__ = "zalo_oa_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(40))
    secret_enc: Mapped[str] = mapped_column(Text, default="")
    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    code_verifier_enc: Mapped[str] = mapped_column(Text, default="")
    verify_file: Mapped[str] = mapped_column(String(120), default="")   # tệp HTML Zalo đòi để xác thực tên miền app
    verify_body: Mapped[str] = mapped_column(Text, default="")
    oa_id: Mapped[str] = mapped_column(String(40), default="")
    oa_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(10), default="CHUA_NOI")  # ZL_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


ZL_ARTICLE_KINDS = {"normal": "Bài viết", "video": "Bài video"}


class ZaloOaArticle(Base):
    """Bài viết trên Zalo OA của khách (app/zalo_article.py, việc #9, 15/12/2026): bài app đăng (content_id) và bài đọc
    về từ OA (article/getslice). Chỉ để xem, ẩn/hiện và đếm số; nội dung bài nằm trên OA."""
    __tablename__ = "zalo_oa_articles"
    __table_args__ = (UniqueConstraint("client_id", "zl_id", name="zalo_oa_articles_client_zl"),
                      ForeignKeyConstraint(["client_id", "content_id"], ["content_items.client_id", "content_items.id"],
                                           name="zalo_oa_articles_bai_cung_khach", ondelete="SET NULL (content_id)"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    zl_id: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(10), default="normal")      # ZL_ARTICLE_KINDS
    title: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(10), default="show")      # show / hide (trạng thái trên OA)
    link: Mapped[str] = mapped_column(String(500), default="")
    thumb: Mapped[str] = mapped_column(String(1000), default="")
    views: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    created_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # lúc tạo trên OA
    content_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class FacebookConnection(Base):
    """Nối Facebook Page của khách qua app Meta của chính khách (chế độ Development, không cần Meta xét duyệt).

    App Secret và mã Page (page access token) lưu mã hóa (app/facebook.py), không hiện lại trên màn hình.
    Mã Page lấy từ mã người dùng dài hạn nên không hết hạn, trừ khi người cấp đổi mật khẩu / gỡ quyền app.
    """
    __tablename__ = "facebook_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(40))
    app_secret_enc: Mapped[str] = mapped_column(Text, default="")
    user_token_enc: Mapped[str] = mapped_column(Text, default="")   # mã người dùng dài hạn (chỉ để chọn Page)
    page_id: Mapped[str] = mapped_column(String(40), default="")
    page_name: Mapped[str] = mapped_column(String(200), default="")
    page_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")             # lỗi gần nhất (mã hết hạn, bị gỡ quyền...)
    auto_reply: Mapped[bool] = mapped_column(Boolean, default=True)  # tự trả lời bình luận thường (nút tắt ở tab)
    comments_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comments_error: Mapped[str] = mapped_column(Text, default="")
    # Tin nhắn Messenger (12/12/2026, quyền pages_messaging): nút tắt riêng, lần đọc gần nhất, lỗi đọc
    auto_reply_messages: Mapped[bool] = mapped_column(Boolean, default=True)
    messages_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    messages_error: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


FB_COMMENT_STATUSES = {"CHO_MAY": "Chờ máy soạn", "DANG_SOAN": "Máy đang soạn", "DA_TRA_LOI": "Đã trả lời",
                       "CHO_DUYET": "Chờ duyệt (quá giới hạn / đã tắt tự trả lời)", "CHO_ANH": "Cần anh xem",
                       "BO_QUA": "Bỏ qua", "LOI": "Lỗi"}


class FacebookComment(Base):
    """Bình luận trên bài của Page. Máy AI phân loại + soạn trả lời; câu hỏi thường thì app tự trả lời (giới hạn mỗi giờ),
    hỏi giá / khiếu nại / chê thì không trả lời, báo Zalo cho anh (app/facebook_comments.py)."""
    __tablename__ = "facebook_comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    comment_id: Mapped[str] = mapped_column(String(80), unique=True)
    post_id: Mapped[str] = mapped_column(String(80), default="")
    post_text: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(120), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    commented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="CHO_MAY")
    kind: Mapped[str] = mapped_column(String(12), default="")      # THUONG / HOI_GIA / KHIEU_NAI / BO_QUA
    reason: Mapped[str] = mapped_column(String(300), default="")
    reply: Mapped[str] = mapped_column(Text, default="")
    reply_id: Mapped[str] = mapped_column(String(80), default="")
    replied_by: Mapped[str] = mapped_column(String(120), default="")
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()


FB_MESSAGE_STATUSES = {**FB_COMMENT_STATUSES, "QUA_24H": "Quá 24 giờ, trả lời trong Meta Business Suite"}


class FacebookMessage(Base):
    """Một lượt khách nhắn Page qua Messenger (các tin liền nhau chưa được trả lời gộp làm một). Máy AI phân loại + soạn;
    câu thường tự trả lời (giới hạn mỗi giờ, trong cửa sổ 24 giờ của Messenger), hỏi giá / đặt hàng / khiếu nại thì
    Zalo báo anh kèm câu gợi ý để duyệt (app/facebook_messages.py). Không lưu số điện thoại vào khách hỏi (Lead)."""
    __tablename__ = "facebook_messages"
    __table_args__ = (
        ForeignKeyConstraint(["client_id", "lead_id"], ["leads.client_id", "leads.id"],
                             name="facebook_messages_lead_cung_khach", ondelete="SET NULL (lead_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    conv_id: Mapped[str] = mapped_column(String(80), index=True)
    psid: Mapped[str] = mapped_column(String(40), default="")      # mã khách theo Page, để gửi trả lời
    last_mid: Mapped[str] = mapped_column(String(120), unique=True)  # mã tin mới nhất của khách trong lượt này
    author: Mapped[str] = mapped_column(String(120), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    history: Mapped[str] = mapped_column(Text, default="")          # vài tin trước đó (để máy hiểu ngữ cảnh)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="CHO_MAY")
    kind: Mapped[str] = mapped_column(String(12), default="")
    reason: Mapped[str] = mapped_column(String(300), default="")
    reply: Mapped[str] = mapped_column(Text, default="")
    reply_mid: Mapped[str] = mapped_column(String(120), default="")
    replied_by: Mapped[str] = mapped_column(String(120), default="")
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lead_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()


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
