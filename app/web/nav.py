"""Menu theo việc (rà soát màn hình Đợt 3, 18/11/2026).

Menu trên còn 5 mục: Điều hành · Nội dung · Bán hàng · Ảnh · Cài đặt. Trang khách gom 19 thẻ phẳng thành nhóm (Tổng quan,
Nội dung, Bán hàng, Uy tín, Số liệu, Cài đặt): hàng trên là nhóm, hàng dưới là thẻ trong nhóm đang mở. Chỉ là cách bày,
quyền vẫn kiểm ở từng thao tác.
"""
from __future__ import annotations

import re

# Nhóm thẻ trang khách: (khóa nhóm, tên nhóm, [(khóa thẻ, đuôi đường dẫn, tên thẻ)]). Đuôi bắt đầu bằng "/" là trang
# riêng của khách (/khach-hang/{id}/...); bắt đầu bằng "?" là trang chung lọc theo khách.
CLIENT_GROUPS = [
    ("tong-quan", "Tổng quan", [("info", "", "Tổng quan")]),
    ("noi-dung", "Nội dung", [("cal", "/lich", "Lịch nội dung"), ("kw", "/tu-khoa", "Từ khóa"),
                              ("plan", "/ke-hoach", "Kế hoạch"), ("web", "/tren-web", "Bài trên web"),
                              ("diem", "/diem-seo", "Điểm SEO"), ("links", "/lien-ket", "Liên kết nội bộ"),
                              ("team", "/doi-ai?khach=", "Đội AI")]),
    ("ban-hang", "Bán hàng", [("campaigns", "/chien-dich", "Chiến dịch"), ("sales_opps", "/co-hoi-ban", "Cơ hội bán"),
                              ("leads", "/khach-hoi", "Khách hỏi"), ("orders", "/don-hang", "Đơn hàng"),
                              ("products", "/san-pham", "Sản phẩm"), ("sp_anh", "/san-pham-tu-anh", "Sản phẩm từ ảnh"),
                              ("sp", "/gioi-thieu", "Giới thiệu sản phẩm")]),
    ("uy-tin", "Uy tín", [("review", "/danh-gia", "Đánh giá Google"), ("facebook", "/facebook", "Facebook")]),
    ("so-lieu", "Số liệu", [("report", "/bao-cao", "Báo cáo"), ("analyst", "/tro-ly", "Trợ lý phân tích")]),
    ("cai-dat", "Cài đặt", [("edit", "/sua", "Thông tin"), ("brand", "/thuong-hieu", "Hồ sơ thương hiệu"),
                            ("conn", "/ket-noi", "Kết nối web")]),
]


def tab_url(client_id: int, tail: str) -> str:
    if tail.startswith("/doi-ai"):
        return f"{tail}{client_id}"
    return f"/khach-hang/{client_id}{tail}"


def client_tabs(client_id: int, tab: str) -> tuple[list[dict], list[dict]]:
    """(nhóm, thẻ của nhóm đang mở). Thẻ lạ thì mở nhóm Tổng quan."""
    groups, subs = [], []
    for key, label, tabs in CLIENT_GROUPS:
        on = any(t[0] == tab for t in tabs)
        groups.append({"key": key, "label": label, "url": tab_url(client_id, tabs[0][1]), "on": on})
        if on:
            subs = [{"key": k, "label": lb, "url": tab_url(client_id, tail), "on": k == tab} for k, tail, lb in tabs]
    if not any(g["on"] for g in groups):
        groups[0]["on"] = True
    return groups, subs if len(subs) > 1 else []


# ---------- Menu trên ----------

MENU = [("dieu-hanh", "/dieu-hanh", "Điều hành"), ("noi-dung", "/noi-dung", "Nội dung"),
        ("ban-hang", "/ban-hang", "Bán hàng"), ("anh", "/xuong-anh", "Ảnh"), ("cai-dat", "/cai-dat", "Cài đặt")]

_SALES_TAILS = {tail.lstrip("/").split("/")[0] for g in CLIENT_GROUPS if g[0] in ("ban-hang", "uy-tin") for _, tail, _ in g[2]}
_CLIENT = re.compile(r"^/khach-hang/\d+(?:/([^/]+))?")


def section(path: str, query: str = "") -> str:
    """Mục menu trên đang sáng cho một đường dẫn."""
    if path.startswith("/dieu-hanh"):
        return "dieu-hanh"
    if path.startswith(("/xuong-anh", "/thu-vien")):
        return "anh"
    if path.startswith(("/ban-hang", "/chien-dich", "/san-pham")):
        return "ban-hang"
    if path.startswith(("/noi-dung", "/bai/")):
        return "noi-dung"
    if path.startswith("/doi-ai") and "khach=" in query:
        return "noi-dung"
    m = _CLIENT.match(path)
    if m:
        return "ban-hang" if m.group(1) in _SALES_TAILS else "noi-dung"
    if path.rstrip("/") == "/khach-hang" and "nhom=" in query:
        return "ban-hang" if "nhom=ban-hang" in query else "noi-dung"
    if path.startswith(("/cai-dat", "/tu-dong", "/doi-ai", "/tai-khoan", "/chi-phi-ai", "/khoa-ai", "/huong-dan",
                        "/khach-hang")):
        return "cai-dat"
    return ""


# Mục menu Nội dung / Bán hàng mở thẳng vào thẻ này của khách (chỉ 1 khách thì bỏ bước danh sách).
SECTION_TAB = {"noi-dung": "/lich", "ban-hang": "/chien-dich"}
