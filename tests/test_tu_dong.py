"""Trang Tự động (rà soát màn hình Đợt 2, 17/11/2026): mọi công tắc máy tự làm ở một chỗ."""
import pytest

from app import auto_campaigns, automation, autopublish_switch, team
from app.clients import ClientInput, assign_member, create_client
from app.models import Client, FacebookConnection


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    c.team_on = True
    db.commit()
    return c


@pytest.fixture
def fb(db, td):
    conn = FacebookConnection(client_id=td.id, app_id="1", page_id="p1", page_token_enc="x", auto_reply=True)
    db.add(conn)
    db.commit()
    return conn


def test_tong_hop_moi_cong_tac(db, owner, td, fb):
    o = automation.build(db, owner)
    keys = {s.key: s for s in o.clients[0].switches}
    assert set(keys) == {"tu_dang", "nhap_cd", "tra_loi_fb", "tu_viet", "doi_ai"}
    assert keys["tu_dang"].on is False and keys["tra_loi_fb"].on is True and keys["doi_ai"].on is True
    assert o.outward_on == 1  # chỉ tự trả lời Facebook đang đưa ra ngoài


def test_khach_ngoai_khong_tu_dang_duoc_va_chua_noi_facebook(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm Ngoài", status="ACTIVE", package="SEO_DIA_PHUONG"))
    keys = {s.key: s for s in automation.for_client(db, c).switches}
    assert keys["tu_dang"].on is None and "nội bộ" in keys["tu_dang"].why_off
    assert keys["tra_loi_fb"].on is None and "Facebook" in keys["tra_loi_fb"].why_off


def test_nut_tren_trang(browser, db, owner, td, fb):
    browser.login("tuan")
    page = browser.get("/tu-dong")
    assert page.status_code == 200 and "Công tắc chung" in page.text and "Tự trả lời bình luận Facebook" in page.text
    r = browser.submit(f"/tu-dong/{td.id}/tu-dang", {"tu_dang": "1", "cho_sua": "24", "cho_moi": "48", "diem_moi": "75"},
                       page="/tu-dong")
    assert "ok=" in r.headers["location"] and r.headers["location"].endswith(f"#khach-{td.id}")
    db.expire_all()
    assert team.auto(db.get(Client, td.id))["tu_dang"] == 1
    browser.submit(f"/tu-dong/{td.id}/tra-loi-fb", {"on": "0"}, page="/tu-dong")
    browser.submit(f"/tu-dong/{td.id}/tu-viet", {"on": "0"}, page="/tu-dong")
    browser.submit(f"/tu-dong/{td.id}/doi-ai", {"on": "0"}, page="/tu-dong")
    browser.submit(f"/tu-dong/{td.id}/nhap-cd", {"so": "1"}, page="/tu-dong")  # bỏ tick Bật
    db.expire_all()
    c = db.get(Client, td.id)
    assert db.get(FacebookConnection, td.id).auto_reply is False and c.auto_write is False and c.team_on is False
    assert auto_campaigns.settings(db, td.id) == {"on": False, "per_week": 1, "tu_chay": True}
    r = browser.submit(f"/tu-dong/{td.id}/tu-dang", {"tu_dang": "1", "cho_sua": "1", "cho_moi": "48", "diem_moi": "75"},
                       page="/tu-dong")
    assert "loi=" in r.headers["location"]  # chờ quá ngắn: báo lỗi, không lưu


def test_dung_tat_ca_can_tick_chac(browser, db, owner, td, fb):
    browser.login("tuan")
    r = browser.submit("/tu-dong/dung-het", {}, page="/tu-dong")
    assert "loi=" in r.headers["location"] and not autopublish_switch.stopped(db)
    browser.submit("/tu-dong/dung-het", {"chac": "1"}, page="/tu-dong")
    db.expire_all()
    assert autopublish_switch.stopped(db) and db.get(FacebookConnection, td.id).auto_reply is False


def test_chi_chu_bat_tat(browser, db, owner, td, fb, make_user):
    nv = make_user("duyet", "approver")
    assign_member(db, owner, td.id, nv.id, True)
    browser.login("duyet")
    page = browser.get("/tu-dong").text
    assert "Dừng tất cả" not in page and "Lưu cài đặt tự đăng" not in page  # Người duyệt chỉ xem
    r = browser.submit(f"/tu-dong/{td.id}/tra-loi-fb", {"on": "0"}, page="/tu-dong")
    assert r.status_code == 403
    r = browser.submit("/tu-dong/dung-het", {"chac": "1"}, page="/tu-dong")
    assert r.status_code == 403


def test_doi_ai_luu_han_muc_khong_doi_tu_dang(db, owner, td):
    team.save_auto(db, owner, td.id, {"tu_dang": "1", "cho_sua": "24", "cho_moi": "48", "diem_moi": "75"})
    team.save_settings(db, owner, td.id, {"weekly_posts": "2", "anh_dd": "1", "bo_anh": "0", "link": "5"})
    c = db.get(Client, td.id)
    assert c.weekly_posts == 2 and team.auto(c)["tu_dang"] == 1 and team.auto(c)["version"] == 1


# ---------- Đợt 3: menu theo việc, thẻ khách theo nhóm, chiến dịch 1 lối vào ----------

def test_menu_5_muc_va_muc_dang_sang():
    from app.web.nav import MENU, section
    assert [m[2] for m in MENU] == ["Điều hành", "Nội dung", "Bán hàng", "Ảnh", "Cài đặt"]
    assert section("/dieu-hanh") == "dieu-hanh"
    assert section("/khach-hang/3/lich") == "noi-dung" and section("/bai/9") == "noi-dung"
    assert section("/khach-hang/3/chien-dich") == "ban-hang" and section("/chien-dich/4") == "ban-hang"
    assert section("/khach-hang/3/danh-gia") == "ban-hang"
    assert section("/thu-vien") == "anh" and section("/tu-dong") == "cai-dat" and section("/khach-hang") == "cai-dat"
    assert section("/khach-hang", "nhom=ban-hang") == "ban-hang" and section("/doi-ai", "khach=3") == "noi-dung"


def test_the_khach_theo_nhom():
    from app.web.nav import client_parts, client_tabs
    groups, subs = client_tabs(7, "diem")
    assert [g["label"] for g in groups if g["on"]] == ["Nội dung"]
    # Marketing 2.0 Đợt 1: Bài trên web, Điểm SEO, Liên kết nội bộ gộp thành thẻ Web; trang cũ là một "phần" của thẻ.
    assert [t["label"] for t in subs if t["on"]] == ["Web"]
    assert [t["label"] for t in client_parts(7, "diem") if t["on"]] == ["Điểm SEO"]
    assert any(t["url"] == "/doi-ai?khach=7" for t in subs)
    groups, subs = client_tabs(7, "info")
    assert groups[0]["on"] and subs == []


def test_noi_dung_ban_hang_vao_thang_khach(db, owner, td, browser):
    browser.login("tuan")
    r = browser.get("/noi-dung", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/khach-hang/{td.id}/lich"
    assert browser.get("/ban-hang", follow_redirects=False).headers["location"] == f"/khach-hang/{td.id}/chien-dich"
    create_client(db, owner, ClientInput(name="Khách thử", status="ACTIVE"))
    assert browser.get("/ban-hang", follow_redirects=False).headers["location"] == "/khach-hang?nhom=ban-hang"
    page = browser.get("/khach-hang?nhom=ban-hang").text
    assert "Bán hàng · chọn khách" in page and f'href="/khach-hang/{td.id}/chien-dich"' in page
    hub = browser.get("/cai-dat").text
    assert 'href="/tu-dong"' in hub and 'href="/khoa-ai"' in hub


def test_thanh_buoc_chien_dich():
    from types import SimpleNamespace as N
    from app.web.campaign_views import steps
    st = steps(N(status="NHAP"), N(status="NHAP"), {}, [], None)
    assert [s["label"] for s in st] == ["Kế hoạch", "Landing", "Bài và ảnh", "Chạy", "Kết quả"]
    assert st[0].get("now") and not st[0]["done"]
    st = steps(N(status="DANG_CHAY"), N(status="DA_DUYET"), {"status": "DA_DANG"}, [1, 2], None)
    assert [s["done"] for s in st] == [True, True, True, True, False] and st[4].get("now")
