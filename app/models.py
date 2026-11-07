"""Cấu trúc bảng. Mọi dữ liệu nghiệp vụ gắn với một khách hàng (client_id) để nhiều khách dùng chung một app."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint,
                        func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# Vai trò: chủ (thấy và sửa mọi thứ, quản lý tài khoản), biên tập (chỉ khách được giao).
ROLES = {"owner": "Chủ", "editor": "Biên tập"}
CLIENT_STATUSES = {"PROSPECT": "Đang tư vấn", "ACTIVE": "Đang phục vụ", "PAUSED": "Tạm dừng", "ENDED": "Đã kết thúc"}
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())

    brand: Mapped["BrandProfile | None"] = relationship(back_populates="client", uselist=False)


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
