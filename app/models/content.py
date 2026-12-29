"""Từ khóa, bài viết, kết nối web, trang web đã quét, alt ảnh, nhịp máy AI."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client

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
    # Mã lý do app bỏ bài ONE giao (one_giao: app_taken, over_cap), báo về ONE. Trống = người bấm bỏ.
    one_reason: Mapped[str] = mapped_column(String(12), default="", server_default="")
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
