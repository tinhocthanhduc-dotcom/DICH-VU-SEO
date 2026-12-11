"""Đợt 2 kế hoạch nội dung: từ khóa đã có bài thì sửa bài cũ, chưa có thì viết mới theo ô trống, khu vực ưu tiên."""
from datetime import date

import pytest

from app import content, content_plan, planner, seo_score
from app.clients import ClientInput, create_client, save_brand
from app.models import ContentItem, Keyword, WebItem

MON = date(2026, 11, 16)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="3",
                                             website="https://thanhduc.vn"))
    save_brand(db, owner, c.id, {"areas": "Bình Tân\nTân Phú\nQuận 6",
                                 "services": "Nạp mực máy in tận nơi\nSửa máy in: mọi hãng\nMáy in cũ có bảo hành"})
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


def _web(db, c, wp_id, title, slug, score=70, queries=()):
    w = WebItem(client_id=c.id, kind="post", wp_id=wp_id, title=title, slug=slug, link=f"https://thanhduc.vn/{slug}/",
                content=f"<p>{title}</p><h2>Mục</h2>", score=score,
                score_detail=[{"group": "Nội dung", "name": "Độ dài", "got": 3, "max": 15, "note": "120 chữ, nên từ 1000 chữ"}],
                gsc={"at": "2026-11-10", "impr": 50, "clicks": 1, "pos": 12, "query": "",
                     "queries": [[q, 30, 12.0] for q in queries]})
    db.add(w)
    db.commit()
    return w


def _kw(db, c, text, area="", status="CHOSEN"):
    k = Keyword(client_id=c.id, keyword=text, keyword_plain=text.lower(), area=area, status=status)
    db.add(k)
    db.commit()
    return k


def test_nhan_dich_vu_va_khu_vuc(db, td):
    t = content_plan.Topics.of(td)
    assert [n for n, _ in t.services] == ["Nạp mực máy in tận nơi", "Sửa máy in", "Máy in cũ có bảo hành"]
    assert t.service_of("Nạp mực máy in Brother tại Bình Tân") == "Nạp mực máy in tận nơi"
    assert t.service_of("sửa máy in canon quận 6") == "Sửa máy in"
    assert t.service_of("Mẹo giữ máy in bền") == content_plan.OTHER
    assert t.area_of("Sửa máy in tại Tân Phú") == "Tân Phú" and t.area_rank("Bình Tân") == 0


def test_tu_khoa_da_co_bai_tren_web(db, td):
    _web(db, td, 1, "Nạp mực máy in tại Bình Tân, có mặt trong ngày", "nap-muc-binh-tan", queries=["đổ mực máy in gần đây"])
    _kw(db, td, "đổ mực máy in gần đây")
    cov = content_plan.Coverage(db, td)
    hit = cov.match("đổ mực máy in gần đây")
    assert hit.where == "WEB" and hit.web.wp_id == 1 and "Google" in hit.how and hit.action == "Sửa bài cũ"
    assert cov.match("nạp mực máy in bình tân").where == "WEB"        # trùng tiêu đề
    assert cov.match("sửa máy in tân phú").where == ""                 # chưa có bài


def test_lap_lich_tron_bai_sua_va_bai_moi(db, owner, td):
    _web(db, td, 1, "Nạp mực máy in tại Bình Tân, có mặt trong ngày", "nap-muc-binh-tan", score=40)
    _web(db, td, 2, "Sửa máy in Brother báo lỗi", "sua-may-in-brother", score=90)
    _kw(db, td, "nạp mực máy in bình tân", "Bình Tân")     # đã có bài 1 → sửa bài cũ, không viết mới
    _kw(db, td, "sửa máy in quận 6", "Quận 6")
    _kw(db, td, "sửa máy in bình tân", "Bình Tân")           # khu vực đầu, ô Sửa máy in × Bình Tân còn trống
    _kw(db, td, "máy in cũ tân phú", "Tân Phú")
    r = planner.plan_week(db, owner, td.id, MON)
    got = [(i.planned_date, i.title, bool(i.update_ref)) for i in r.items]
    assert got == [(date(2026, 11, 18), "Nạp mực máy in tại Bình Tân, có mặt trong ngày", True),
                   (MON, "Sửa máy in bình tân", False),
                   (date(2026, 11, 20), "Máy in cũ tân phú", False)]
    upd = r.items[0]
    assert upd.update_ref == "post:1" and upd.keyword.keyword == "nạp mực máy in bình tân"
    assert "Chuẩn SEO bài cũ (điểm hiện tại 40/100)" in upd.request_note and "nên từ 1000 chữ" in upd.request_note
    assert "Nạp mực máy in tại Bình Tân" in upd.update_source
    # Chạy lại: đủ bài thì không tạo thêm; bài 1 đang sửa thì không đề xuất lại.
    assert planner.plan_week(db, owner, td.id, MON).items == []
    assert all(u.web.wp_id != 1 for u in content_plan.build(db, td, MON).updates)


def test_khong_ket_noi_web_thi_chi_viet_moi(db, owner, td):
    from app.models import WebConnection
    db.delete(db.get(WebConnection, td.id))
    db.commit()
    _web(db, td, 1, "Nạp mực máy in tại Bình Tân", "nap-muc-binh-tan", score=30)
    _kw(db, td, "nạp mực máy in bình tân", "Bình Tân")
    _kw(db, td, "sửa máy in tân phú", "Tân Phú")
    r = planner.plan_week(db, owner, td.id, MON)
    assert [i.title for i in r.items] == ["Sửa máy in tân phú"] and r.missing == 2


def test_y_dinh_tu_khoa():
    it = content_plan.intent
    assert [it(k) for k in ("máy in cũ giá rẻ", "bán máy in cũ", "hộp mực máy in brother", "nạp mực máy in quận 8",
                            "sửa lỗi máy in canon")] == [content_plan.BUY] * 5
    assert [it(k) for k in ("driver canon 2900", "tải driver máy in cũ", "cách reset máy in brother",
                            "máy in báo lỗi E000")] == [content_plan.INFO] * 4
    assert it("máy in canon 2900") == content_plan.MIXED


def test_tu_khoa_y_mua_viet_truoc(db, owner, td):
    """Anh Tuấn 11/12/2026: từ khóa có ý mua xếp viết trước, kể cả khi khu vực đứng sau; driver/lỗi xếp cuối."""
    from app.models import WebConnection
    db.delete(db.get(WebConnection, td.id))
    db.commit()
    _kw(db, td, "driver canon 2900 bình tân", "Bình Tân")
    _kw(db, td, "máy in canon bình tân", "Bình Tân")
    _kw(db, td, "máy in cũ giá rẻ quận 6", "Quận 6")
    r = planner.plan_week(db, owner, td.id, MON)
    assert [i.title for i in r.items] == ["Máy in cũ giá rẻ quận 6", "Máy in canon bình tân",
                                          "Driver canon 2900 bình tân"]


def test_trang_ke_hoach_va_tu_khoa(browser, db, owner, td):
    w = _web(db, td, 1, "Nạp mực máy in tại Bình Tân", "nap-muc-binh-tan", score=30)
    k = _kw(db, td, "nạp mực máy in bình tân", "Bình Tân")
    _kw(db, td, "sửa máy in tân phú", "Tân Phú")
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{td.id}/ke-hoach").text
    assert "Sửa bài cũ (1)" in page and "Viết mới (1)" in page and "sửa máy in tân phú" in page
    kw_page = browser.get(f"/khach-hang/{td.id}/tu-khoa").text
    assert "Sửa bài cũ" in kw_page and "Viết mới" in kw_page and "Ý mua" in kw_page
    # Đưa từ khóa đã có bài vào lịch → thành bài sửa bài cũ.
    r = browser.submit(f"/khach-hang/{td.id}/tu-khoa/xu-ly", {"action": "len-lich", "channel": "WEB", "ids": str(k.id)},
                       page=f"/khach-hang/{td.id}/tu-khoa")
    assert r.status_code == 303
    item = db.query(ContentItem).filter_by(keyword_id=k.id).one()
    assert item.update_ref == "post:1"
    # Nút Tạo bài sửa ở trang Kế hoạch (bài khác).
    w2 = _web(db, td, 2, "Mẹo giữ máy in bền", "meo-giu-may-in", score=20)
    r = browser.submit(f"/khach-hang/{td.id}/ke-hoach/sua-bai", {"web_id": str(w2.id), "reason": "Điểm SEO 20/100"},
                       page=f"/khach-hang/{td.id}/ke-hoach")
    assert r.status_code == 303 and r.headers["location"].startswith("/bai/")
    assert db.query(ContentItem).filter_by(update_ref="post:2").count() == 1


def test_luu_tu_khoa_google_theo_trang(db, td):
    db.add(WebItem(client_id=td.id, kind="post", wp_id=9, title="A", link="https://thanhduc.vn/a/"))
    db.commit()
    rows = [{"keys": ["nạp mực", "https://thanhduc.vn/a/"], "impressions": 40, "clicks": 1, "position": 9.0},
            {"keys": ["đổ mực", "https://thanhduc.vn/a/"], "impressions": 80, "clicks": 2, "position": 5.0}]
    seo_score.apply_gsc(db, td, rows, [], "2026-11-10")
    w = db.query(WebItem).filter_by(wp_id=9).one()
    assert w.gsc["queries"] == [["đổ mực", 80, 5.0], ["nạp mực", 40, 9.0]]
