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
    ("noi-dung", "Nội dung", [("cal", "/lich", "Lịch nội dung"), ("cal_all", "/lich-da-kenh", "Lịch đa kênh"),
                              ("kw", "/tu-khoa", "Từ khóa"),
                              ("plan", "/ke-hoach", "Kế hoạch"), ("web", "/tren-web", "Bài trên web"),
                              ("diem", "/diem-seo", "Điểm SEO"), ("links", "/lien-ket", "Liên kết nội bộ"),
                              ("team", "/doi-ai?khach=", "Đội AI"), ("one", "/viec-one-giao", "Việc ONE giao")]),
    ("ban-hang", "Bán hàng", [("campaigns", "/chien-dich", "Chiến dịch"), ("email", "/email", "Email"),
                              ("sales_opps", "/co-hoi-ban", "Cơ hội bán"),
                              ("leads", "/khach-hoi", "Khách hỏi"), ("orders", "/don-hang", "Đơn hàng"),
                              ("san", "/san", "Shopee · TikTok"),
                              ("products", "/san-pham", "Sản phẩm"), ("sp_anh", "/san-pham-tu-anh", "Sản phẩm từ ảnh"),
                              ("sp", "/gioi-thieu", "Giới thiệu sản phẩm")]),
    ("uy-tin", "Uy tín", [("review", "/danh-gia", "Đánh giá Google"), ("gbp", "/google-business", "Google Business"),
                          ("facebook", "/facebook", "Facebook"), ("youtube", "/youtube", "YouTube"),
                          ("tiktok", "/tiktok", "TikTok"),
                          ("zalo_oa", "/zalo-oa", "Zalo OA"), ("zalo_bai", "/zalo-oa/bai-viet", "Bài viết OA")]),
    ("so-lieu", "Số liệu", [("report", "/bao-cao", "Báo cáo"), ("ra_khach", "/bai-ra-khach", "Bài nào ra khách"), ("analyst", "/tro-ly", "Trợ lý phân tích")]),
    ("cai-dat", "Cài đặt", [("edit", "/sua", "Thông tin"), ("brand", "/thuong-hieu", "Hồ sơ thương hiệu"),
                            ("conn", "/ket-noi", "Kết nối web"), ("the", "/the", "Thẻ hiển thị")]),
]
# Gộp thẻ (Marketing 2.0 Đợt 1, anh chốt 29/12/2026): các thẻ cùng một việc hiện thành MỘT thẻ trên menu; mở ra thì có hàng
# "phần" để chuyển giữa các trang cũ. Trang và đường dẫn giữ nguyên, chỉ đổi cách bày. khóa thẻ đầu → (tên thẻ gộp, các thẻ con).
MERGED = {
    "cal": ("Lịch", ("cal", "cal_all")),
    "web": ("Web", ("web", "diem", "links")),
    "products": ("Sản phẩm", ("products", "sp_anh", "sp")),
    "report": ("Báo cáo", ("report", "ra_khach")),   # Đợt 3 (Đo): báo cáo tháng + bài nào ra khách
    "gbp": ("Kênh", ("gbp", "facebook", "youtube", "tiktok", "zalo_oa", "zalo_bai")),
}
_PARENT = {child: head for head, (_, kids) in MERGED.items() for child in kids}
# Tên ngắn của thẻ con trong hàng "phần".
PART_LABELS = {"cal": "Theo tháng", "cal_all": "Đa kênh", "web": "Bài trên web", "products": "Trên web", "sp_anh": "Từ ảnh",
               "sp": "Giới thiệu", "zalo_bai": "Bài viết OA", "report": "Báo cáo tháng"}

# Thẻ không cho ẩn: lối về trang khách và chính trang bật lại thẻ.
ALWAYS_SHOWN = {"info", "the"}
TAB_LABELS = {k: lb for _, _, tabs in CLIENT_GROUPS for k, _, lb in tabs}


def _shown(tabs, hidden, tab: str = ""):
    """Bỏ thẻ đang ẩn. Thẻ đang mở (vào bằng link cũ) vẫn hiện để người dùng biết mình ở đâu."""
    return [t for t in tabs if t[0] not in hidden or t[0] in ALWAYS_SHOWN or t[0] == tab]


def tab_url(client_id: int, tail: str) -> str:
    if tail.startswith("/doi-ai"):
        return f"{tail}{client_id}"
    return f"/khach-hang/{client_id}{tail}"


def _merge(client_id: int, tabs, tab: str) -> tuple[list[dict], list[dict]]:
    """Gom thẻ còn hiện của một nhóm theo MERGED: (thẻ trên menu, các phần của thẻ gộp đang mở)."""
    out, parts, done = [], [], set()
    for k, tail, lb in tabs:
        head = _PARENT.get(k)
        if head is None:
            out.append({"key": k, "label": lb, "url": tab_url(client_id, tail), "on": k == tab})
            continue
        if head in done:
            continue
        done.add(head)
        kids = [t for t in tabs if _PARENT.get(t[0]) == head]
        on = any(t[0] == tab for t in kids)
        out.append({"key": head, "label": MERGED[head][0], "url": tab_url(client_id, kids[0][1]), "on": on})
        if on and len(kids) > 1:
            parts = [{"key": kk, "label": PART_LABELS.get(kk, klb), "url": tab_url(client_id, kt), "on": kk == tab}
                     for kk, kt, klb in kids]
    return out, parts


def client_tabs(client_id: int, tab: str, hidden=()) -> tuple[list[dict], list[dict]]:
    """(nhóm, thẻ của nhóm đang mở). Thẻ lạ thì mở nhóm Tổng quan. hidden: khóa thẻ khách đang ẩn. Thẻ cùng việc đã gộp
    (MERGED); các phần của thẻ gộp đang mở lấy bằng client_parts."""
    groups, subs = [], []
    hidden = set(hidden or ())
    for key, label, tabs in CLIENT_GROUPS:
        tabs = _shown(tabs, hidden, tab)
        if not tabs:
            continue
        on = any(t[0] == tab for t in tabs)
        groups.append({"key": key, "label": label, "url": tab_url(client_id, tabs[0][1]), "on": on})
        if on:
            subs = _merge(client_id, tabs, tab)[0]
    if not any(g["on"] for g in groups):
        groups[0]["on"] = True
    return groups, subs if len(subs) > 1 else []


def client_parts(client_id: int, tab: str, hidden=()) -> list[dict]:
    """Hàng "phần" dưới thẻ gộp đang mở (vd. Web: Bài trên web · Điểm SEO · Liên kết nội bộ). Thẻ thường thì rỗng."""
    hidden = set(hidden or ())
    for _, _, tabs in CLIENT_GROUPS:
        if any(t[0] == tab for t in tabs):
            return _merge(client_id, _shown(tabs, hidden, tab), tab)[1]
    return []


# ---------- Menu trên ----------

MENU = [("dieu-hanh", "/dieu-hanh", "Điều hành"), ("noi-dung", "/noi-dung", "Nội dung"),
        ("ban-hang", "/ban-hang", "Bán hàng"), ("anh", "/xuong-anh", "Ảnh"), ("cai-dat", "/cai-dat", "Cài đặt")]

_SALES_TAILS = {tail.lstrip("/").split("/")[0] for g in CLIENT_GROUPS if g[0] in ("ban-hang", "uy-tin") for _, tail, _ in g[2]}
_CLIENT = re.compile(r"^/khach-hang/\d+(?:/([^/]+))?")


def section(path: str, query: str = "") -> str:
    """Mục menu trên đang sáng cho một đường dẫn."""
    if path.startswith("/dieu-hanh"):
        return "dieu-hanh"
    if path.startswith(("/xuong-anh", "/thu-vien", "/video-ngan")):
        return "anh"
    if path.startswith(("/ban-hang", "/chien-dich", "/san-pham", "/ghi-goi")) or path.endswith("/ghi-goi"):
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
    if path.startswith(("/cai-dat", "/suc-khoe", "/tu-dong", "/doi-ai", "/tai-khoan", "/chi-phi-ai", "/khoa-ai", "/huong-dan",
                        "/khach-hang")):
        return "cai-dat"
    return ""


# Mục menu Nội dung / Bán hàng mở thẳng vào thẻ này của khách (chỉ 1 khách thì bỏ bước danh sách).
SECTION_TAB = {"noi-dung": "/lich", "ban-hang": "/chien-dich"}


# ---------- Khung "Bàn làm việc" (thiết kế lại giao diện 09/12/2026, hướng A) ----------
# Máy tính: thanh bên trái (menu + khách đang làm + nhóm thẻ của khách). Điện thoại: thanh 5 mục dưới đáy.

ICONS = {  # nét SVG 24×24, vẽ bằng stroke
    "dieu-hanh": '<path d="M3 10.5 12 4l9 6.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    "noi-dung": '<path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    "ban-hang": '<path d="M5 8h14l-1 12H6z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/>',
    "anh": '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-8 8"/>',
    "cai-dat": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/>'
               '<circle cx="18" cy="18" r="2"/>',
}


def client_nav(client_id: int, path: str, query: str = "", hidden=()) -> list[dict]:
    """Nhóm thẻ của khách cho thanh bên: nhóm nào chứa trang đang mở thì sáng. Nhóm ẩn hết thẻ thì không hiện."""
    out, hit = [], False
    hidden = set(hidden or ())
    for key, label, all_tabs in CLIENT_GROUPS:
        on = False
        tabs = _shown(all_tabs, hidden)
        for _, tail, _ in all_tabs:
            url = tab_url(client_id, tail)
            u_path, _, u_query = url.partition("?")
            if tail == "":
                on = on or path.rstrip("/") == u_path
            elif u_query:
                on = on or (path.startswith(u_path) and u_query.split("=")[0] + "=" in query)
            else:
                on = on or path == u_path or path.startswith(u_path + "/")
        hit = hit or on
        if not tabs and not on:
            continue
        out.append({"key": key, "label": label, "url": tab_url(client_id, (tabs or all_tabs)[0][1]), "on": on})
    if not hit and path.startswith("/bai/"):
        for g in out:
            g["on"] = g["key"] == "noi-dung"  # trang bài thuộc nhóm Nội dung
    return out


# Đuôi dài xét trước: "/zalo-oa/bai-viet" không bị tính cho "/zalo-oa".
_TAILS = sorted(((tail, k) for _, _, tabs in CLIENT_GROUPS for k, tail, _ in tabs if tail.startswith("/") and "?" not in tail),
                key=lambda t: -len(t[0]))
_NUM = re.compile(r"/\d+(?=/|$)")


def view_key(path: str, query: str = "") -> str:
    """Khóa đếm lượt mở cho một đường dẫn: khóa thẻ của khách, hoặc "/đoạn-đầu" với trang chung. "" là không đếm."""
    m = re.match(r"^/khach-hang/\d+(/.*)?$", path)
    if m:
        rest = (m.group(1) or "").rstrip("/")
        if not rest:
            return "info"
        for tail, key in _TAILS:
            if rest == tail or rest.startswith(tail + "/"):
                return key
        return "/khach-hang" + _NUM.sub("", rest)[:40]
    if path.startswith("/doi-ai") and "khach=" in query:
        return "team"
    first = "/" + path.strip("/").split("/")[0]
    return "" if first in ("/", "/static", "/font", "/media", "/dang-nhap", "/dang-xuat", "/health") else first[:60]
