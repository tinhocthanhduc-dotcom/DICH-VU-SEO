"""Marketing 2.0 Đợt 1: ẩn/hiện thẻ theo khách và đếm lượt người mở từng màn hình."""
from sqlalchemy import select

from app import tab_views
from app.clients import ClientInput, create_client
from app.models import AuditLog, Client, ClientMember, TabView
from app.web import nav


def _client(db, user):
    return create_client(db, user, ClientInput(name="Cửa hàng Thử"))


def test_khoa_dem_theo_duong_dan():
    assert nav.view_key("/khach-hang/1") == "info"
    assert nav.view_key("/khach-hang/1/lich") == "cal"
    assert nav.view_key("/khach-hang/1/lich-da-kenh") == "cal_all"
    assert nav.view_key("/khach-hang/1/zalo-oa/bai-viet") == "zalo_bai"
    assert nav.view_key("/khach-hang/1/zalo-oa") == "zalo_oa"
    assert nav.view_key("/khach-hang/12/email/thu/5") == "email"
    assert nav.view_key("/doi-ai", "khach=1") == "team"
    assert nav.view_key("/video-ngan/7/xem") == "/video-ngan"
    assert nav.view_key("/dieu-hanh/don-15-phut") == "/dieu-hanh"
    assert nav.view_key("/static/app.css") == ""
    assert nav.view_key("/") == ""


def test_menu_bo_the_an_va_nhom_rong():
    groups, subs = nav.client_tabs(1, "campaigns", hidden=["email", "san"])
    assert "email" not in [t["key"] for t in subs] and "campaigns" in [t["key"] for t in subs]
    # Ẩn hết thẻ của nhóm Số liệu thì nhóm không còn trên menu.
    groups, _ = nav.client_tabs(1, "info", hidden=["report", "ra_khach", "analyst"])
    assert "so-lieu" not in [g["key"] for g in groups]
    side = nav.client_nav(1, "/khach-hang/1", hidden=["report", "ra_khach", "analyst"])
    assert "so-lieu" not in [g["key"] for g in side]
    # Thẻ đầu nhóm bị ẩn thì nhóm dẫn tới thẻ còn hiện kế tiếp.
    side = nav.client_nav(1, "/khach-hang/1", hidden=["campaigns"])
    assert next(g for g in side if g["key"] == "ban-hang")["url"] == "/khach-hang/1/email"


def test_the_an_dang_mo_van_hien_va_the_khoa_khong_an_duoc():
    _, subs = nav.client_tabs(1, "email", hidden=["email"])
    assert "email" in [t["key"] for t in subs]
    groups, _ = nav.client_tabs(1, "info", hidden=["info", "the"])
    assert {"tong-quan", "cai-dat"} <= {g["key"] for g in groups}
    side = nav.client_nav(1, "/khach-hang/1/bao-cao", hidden=["report", "analyst"])
    assert next(g for g in side if g["key"] == "so-lieu")["on"]


def test_dem_luot_mo_khi_nguoi_mo_trang(browser, make_user, db):
    owner = make_user("chu", "owner")
    c = _client(db, owner)
    browser.login("chu")
    browser.get(f"/khach-hang/{c.id}/tu-khoa")
    browser.get(f"/khach-hang/{c.id}/tu-khoa")
    browser.get(f"/khach-hang/{c.id}")
    browser.get("/health")
    seen = tab_views.totals(db)
    assert seen["kw"] == 2 and seen["info"] == 1
    assert "/health" not in seen
    # Chưa đăng nhập: bị đưa về trang đăng nhập, không đếm.
    browser.cookies.clear()
    browser.get(f"/khach-hang/{c.id}/tu-khoa", follow_redirects=False)
    assert tab_views.totals(db)["kw"] == 2


def test_chu_an_the_thi_menu_doi_va_co_nhat_ky(browser, make_user, db):
    owner = make_user("chu", "owner")
    c = _client(db, owner)
    browser.login("chu")
    page = f"/khach-hang/{c.id}/the"
    html = browser.get(page).text
    assert "Thẻ hiển thị" in html and f"/khach-hang/{c.id}/email" in browser.get(f"/khach-hang/{c.id}/chien-dich").text
    shown = [k for k in nav.TAB_LABELS if k not in ("email", "san")]
    r = browser.submit(page, {"hien": shown}, page=page)
    assert r.status_code == 303
    db.expire_all()
    assert db.get(Client, c.id).hidden_tabs == ["email", "san"]
    assert f"/khach-hang/{c.id}/email" not in browser.get(f"/khach-hang/{c.id}/chien-dich").text
    # Link cũ vẫn mở được: chỉ ẩn lối vào.
    assert browser.get(f"/khach-hang/{c.id}/email").status_code == 200
    log = db.scalars(select(AuditLog).where(AuditLog.action == "client.hidden_tabs")).one()
    assert log.detail == {"truoc": [], "sau": ["email", "san"]}
    # Tick lại là hiện như cũ.
    browser.submit(page, {"hien": list(nav.TAB_LABELS)}, page=page)
    db.expire_all()
    assert db.get(Client, c.id).hidden_tabs == []


def test_nhan_vien_khong_an_duoc_the(browser, make_user, db):
    owner = make_user("chu", "owner")
    c = _client(db, owner)
    nv = make_user("nhanvien")
    db.add(ClientMember(client_id=c.id, user_id=nv.id))
    db.commit()
    browser.login("nhanvien")
    page = f"/khach-hang/{c.id}/the"
    r = browser.submit(page, {"hien": []}, page=page)
    assert r.status_code == 403
    db.expire_all()
    assert db.get(Client, c.id).hidden_tabs == []
    assert db.scalar(select(TabView.views).where(TabView.key == "the")) >= 1


def test_gop_the_con_12_the_sau_khi_an():
    """Sau khi ẩn 8 thẻ anh chốt 29/12/2026, menu khách còn 12 thẻ, thẻ Việc ONE giao (chỉ khách nối ONE) + trang Thẻ hiển thị."""
    hidden = ["analyst", "email", "leads", "orders", "plan", "review", "sales_opps", "san"]
    seen = []
    for _, _, tabs in nav.CLIENT_GROUPS:
        seen += [t["label"] for t in nav._merge(1, nav._shown(tabs, set(hidden)), "")[0]]
    assert seen == ["Tổng quan", "Lịch", "Từ khóa", "Web", "Đội AI", "Việc ONE giao", "Chiến dịch", "Sản phẩm", "Kênh", "Báo cáo",
                    "Thông tin", "Hồ sơ thương hiệu", "Kết nối web", "Thẻ hiển thị"]


def test_the_gop_co_hang_phan_va_bo_phan_an():
    _, subs = nav.client_tabs(1, "links")
    assert [t["key"] for t in subs if t["on"]] == ["web"]
    parts = nav.client_parts(1, "links")
    assert [(p["label"], p["on"]) for p in parts] == [("Bài trên web", False), ("Điểm SEO", False), ("Liên kết nội bộ", True)]
    # Ẩn một phần thì hàng phần bỏ nó; thẻ gộp dẫn tới phần còn hiện đầu tiên.
    _, subs = nav.client_tabs(1, "kw", hidden=["web"])
    assert next(t for t in subs if t["key"] == "web")["url"] == "/khach-hang/1/diem-seo"
    assert [p["key"] for p in nav.client_parts(1, "diem", hidden=["web"])] == ["diem", "links"]
    # Thẻ thường không có hàng phần; thẻ gộp chỉ còn một phần cũng không.
    assert nav.client_parts(1, "kw") == []
    assert nav.client_parts(1, "cal", hidden=["cal_all"]) == []


def test_migration_an_san_cho_khach_noi_bo(db):
    """Khóa ẩn sẵn trong migration 0088 phải là khóa thẻ có thật."""
    import importlib.util
    import json
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "migrations", "versions", "0088_the_an_va_luot_mo.py")
    spec = importlib.util.spec_from_file_location("m0088", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    keys = json.loads(mod.AN_SAN)
    assert keys == sorted(keys) and all(k in nav.TAB_LABELS and k not in nav.ALWAYS_SHOWN for k in keys)
