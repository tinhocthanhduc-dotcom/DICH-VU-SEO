"""Chặn bài cập nhật ghi đè nhầm trang không phải bài viết cụ thể (anh Tuấn 14/11/2026: bài 7 trỏ "bài cũ" về trang chủ).

Bài cập nhật thay toàn bộ nội dung bài cũ trên web. Chỉ cho thay BÀI VIẾT hoặc TRANG NỘI DUNG thường; tuyệt đối không
thay: trang chủ, trang hệ thống WooCommerce (giỏ hàng, thanh toán, tài khoản, cửa hàng), trang dựng bằng trình kéo thả
(Flatsome UX Builder, Elementor, WPBakery...: thay chữ là mất bố cục), sản phẩm. Chặn ở mọi chỗ tạo bài cập nhật
(gợi ý Search Console, lập lịch, Đội AI, bấm tay) và lần cuối ngay trước khi gửi lên web (duyệt tay lẫn tự đăng).
Gợi ý tự động (lập lịch, Search Console, Đội AI) chỉ chọn bài viết; trang nội dung chỉ sửa khi anh tự bấm.
"""
import re
from urllib.parse import urlparse

SYSTEM_SLUGS = {"gio-hang", "thanh-toan", "tai-khoan", "cua-hang", "cart", "checkout", "my-account", "shop",
                "san-pham", "trang-chu", "home", "wishlist", "danh-sach-yeu-thich", "tra-cuu-don-hang"}
_BUILDER = re.compile(r"\[(ux_|section|row|col|block|vc_row|et_pb_|fusion_|elementor)|elementor|wp:block\s+\{\"ref",
                      re.I)
HOME = ("Trang này là trang chủ của web: app không bao giờ thay nội dung trang chủ. Bấm \"Chuyển thành bài mới\" để "
        "đăng bài này thành một bài viết riêng.")


GONE = ("Bài cũ trên web không còn đăng (đã về nháp hoặc đã xóa, thường do đã gộp bài trùng và chuyển hướng 301 sang "
        "bài khác): app không thay nội dung vào bài đã ẩn.")


def path_of(link: str) -> str:
    return (urlparse(link or "").path or "/").strip("/")


def _hidden(link: str) -> bool:
    """Link kiểu https://web/?p=123 hoặc ?page_id=123: WordPress trả link này cho bài nháp/đã xóa, không phải trang chủ."""
    u = urlparse(link or "")
    return not (u.path or "/").strip("/") and bool(re.search(r"(^|&)(p|page_id|cat|product_cat)=", u.query or ""))


def gone(session, client_id: int, ref: str) -> str:
    """Câu báo bài cũ đã bị gộp 301 / không còn đăng, kèm bài đang nhận chuyển hướng (nếu app biết)."""
    from sqlalchemy import select

    from .models import DupFix
    for r in session.scalars(select(DupFix).where(DupFix.client_id == client_id, DupFix.status == "XONG")):
        to = (r.redirect or {}).get("den", "")
        if r.weak_ref == ref and to and not (r.redirect or {}).get("go_luc"):
            return (f"Bài cũ {(r.redirect or {}).get('tu', '')} đã gộp vào {to} (chuyển hướng 301, bài cũ về nháp): app "
                    f"không thay nội dung vào bài đã ẩn. Dán {to} vào ô \"Đổi bài cũ\" để thay vào bài đang đăng, hoặc "
                    "bấm \"Chuyển thành bài mới\".")
    return GONE + " Dán link bài đang đăng vào ô \"Đổi bài cũ\", hoặc bấm \"Chuyển thành bài mới\"."


def problem(kind: str, link: str, content: str = "") -> str:
    """Lý do không được thay nội dung trang này; rỗng là được."""
    if kind not in ("post", "page", "product_cat"):
        return "Chỉ thay được bài viết, trang nội dung và mô tả danh mục sản phẩm; sản phẩm sửa trong wp-admin."
    p = path_of(link)
    if link and _hidden(link):
        return GONE
    if not link or not p:
        return HOME
    if kind == "page" and p.split("/")[-1] in SYSTEM_SLUGS:
        return (f"Trang \"{p}\" là trang hệ thống của web (giỏ hàng, thanh toán, cửa hàng...): app không thay nội dung "
                "trang này.")
    if kind in ("page", "product_cat") and _BUILDER.search(content or ""):
        return ("Trang này dựng bằng trình kéo thả (khối, cột, mục): thay chữ sẽ làm mất bố cục nên app không thay. "
                "Sửa trực tiếp trong wp-admin, hoặc chuyển thành bài mới.")
    return ""


def for_item(session, item) -> str:
    """Lý do bài cập nhật này không được đăng (đối chiếu với bài trên web đã lấy về); rỗng là được."""
    from sqlalchemy import select

    from .models import WebItem
    if not item.update_ref:
        return ""
    kind, _, wp_id = item.update_ref.partition(":")
    if not wp_id.isdigit():
        return "Bài cũ không rõ là bài nào trên web."
    w = session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == kind,
                                             WebItem.wp_id == int(wp_id)))
    if w is None:
        old = item.request_note.rsplit("Bài cũ: ", 1)[-1].strip() if "Bài cũ: " in item.request_note else ""
        bad = problem(kind, old) if old else ""
        if bad:
            return bad
        moved = gone(session, item.client_id, item.update_ref)
        return moved if not moved.startswith(GONE) else ""
    return problem(w.kind, w.link, w.content)
