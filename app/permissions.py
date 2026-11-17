"""Ai được duyệt gì (phân quyền theo mức rủi ro, rà soát 17/11/2026).

Ba vai:
- **Chủ** (owner): làm được mọi việc.
- **Người duyệt** (approver): duyệt và đưa lên web những việc rủi ro thấp của khách mình được giao: bài viết, bài sửa,
  ảnh thường, alt, link nội bộ, quét cơ hội. Ranh giới dùng đúng luật tự đăng (`autopublish_policy.never_reason`):
  việc nào máy không bao giờ được tự đăng (giá, bảo hành, thông số, bài/ảnh sản phẩm) thì Người duyệt cũng không được
  duyệt, phải chờ Chủ.
- **Nhân viên** (editor): soạn, sửa nháp, ghi khách hỏi, ghi đã đăng tay. Không duyệt.

Những việc luôn của Chủ (không qua file này): tài khoản, kết nối web, khóa AI, chi phí AI, kế hoạch + ngân sách chiến
dịch, lãi, cài đặt Đội AI, tin sàn, bộ ảnh thông số, chia sẻ báo cáo cho khách, xóa hẳn ảnh.
Mọi lần duyệt đều ghi tên người bấm vào lịch sử phiếu như trước.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .errors import BusinessError
from .models import User

NEED_OWNER = "NEED_OWNER"


def can_review(user: User) -> bool:
    """Có vai được duyệt (Chủ hoặc Người duyệt). Chưa xét việc cụ thể."""
    return user.role in ("owner", "approver")


def owner_reason(session: Session, ref: str) -> str:
    """Trống: Người duyệt duyệt được. Có chữ: lý do việc này phải chờ Chủ."""
    from .autopublish_policy import never_reason
    return never_reason(session, ref) if ref else ""


def can_approve(session: Session, user: User, ref: str = "") -> bool:
    if user.is_owner:
        return True
    return user.role == "approver" and not owner_reason(session, ref)


def require_approve(session: Session, user: User, ref: str = "") -> None:
    """Chặn nếu người này không được duyệt việc `ref` ("content:12", "media:3", "" = việc không gắn nội dung)."""
    if user.is_owner:
        return
    if user.role != "approver":
        raise BusinessError("FORBIDDEN", "Tài khoản Nhân viên chưa được duyệt. Nhờ Người duyệt hoặc Chủ duyệt bước này.",
                            status=403)
    why = owner_reason(session, ref)
    if why:
        raise BusinessError(NEED_OWNER, f"Việc này cần Chủ duyệt ({why}).", status=403)
