"""Cờ và khóa hệ thống, báo cáo tháng, gợi ý Search Console, đánh giá Google, link nội bộ, bài trùng."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text,
                        UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client
from .content import WebItem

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
                  "DA_DANG": "Đã đăng lên Google", "LOI": "Máy không soạn được", "BO_QUA": "Bỏ qua"}


class ReviewReply(Base):
    """Một đánh giá Google: app tự đọc về (có google_review_id, duyệt xong app đăng) hoặc người dán vào (tự chép lên Google)."""
    __tablename__ = "review_replies"
    __table_args__ = (Index("uq_review_replies_google", "client_id", "google_review_id", unique=True,
                            postgresql_where=text("google_review_id <> ''")),)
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
    google_review_id: Mapped[str] = mapped_column(String(200), default="", server_default="")   # "" = dán tay
    google_location: Mapped[str] = mapped_column(String(80), default="", server_default="")     # accounts/<a>/locations/<l>
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # khách viết lúc nào
    post_error: Mapped[str] = mapped_column(Text, default="", server_default="")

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
