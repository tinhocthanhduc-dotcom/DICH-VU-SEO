"""Ảnh bài viết, việc vẽ ảnh, Xưởng ảnh, bộ ảnh sản phẩm, Thư viện."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client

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
