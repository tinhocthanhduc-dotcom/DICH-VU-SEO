"""Phiếu việc Đội AI."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client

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
