"""Tự tạo nháp chiến dịch từ Cơ hội bán: mẫu hợp, mục tiêu từ nhịp bán, giới hạn mỗi tuần, nút Chạy / Bỏ, Zalo báo."""
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app import auto_campaigns, campaigns, sales_opps
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.models import Campaign, ContentItem, ErpOrder, Product, SalesOpportunity, WebItem

TODAY = date(2027, 3, 1)


@pytest.fixture(autouse=True)
def clean_state(engine, monkeypatch):
    monkeypatch.setattr(sales_opps, "today_vn", lambda: TODAY)
    monkeypatch.setattr(auto_campaigns, "today_vn", lambda: TODAY)
    monkeypatch.setattr("app.campaign_templates.next_monday", lambda today=None: date(2027, 3, 8))
    with engine.begin() as conn:
        conn.execute(text("truncate sync_state"))


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def web(db, td, wp_id, title):
    w = WebItem(client_id=td.id, kind="product", wp_id=wp_id, title=title, slug=f"sp-{wp_id}",
                link=f"https://thanhduc.vn/san-pham/sp-{wp_id}/", specs=[["20 trang/phút", "Tốc độ in"]])
    db.add(w)
    db.flush()
    return w


def prod(db, td, code, name, stock, band=None, w=None, price=500000):
    p = Product(client_id=td.id, source="ERP", ext_code=code, name=name, unit="cái", sale_price=price,
                stock_available=stock, margin_band=band, web_item_id=w.id if w else None)
    db.add(p)
    db.flush()
    return p


def sold(db, td, n, code, qty, day=TODAY - timedelta(days=10)):
    db.add(ErpOrder(client_id=td.id, ext_id=f"DB-{n}", kind="DON", status="XAC_NHAN", order_date=day,
                    net_revenue=qty * 500000, lines=[{"ma": code, "sl": qty, "tien": qty * 500000}],
                    source_system="ERP"))
    db.flush()


@pytest.fixture
def data(db, td):
    prod(db, td, "TD-GOOD", "Máy in HP Laser 108w", 20, band="CAO", w=web(db, td, 11, "Máy in HP Laser 108w"))
    prod(db, td, "TD-INK", "Hộp mực HP 107A", 30, band="CAO", w=web(db, td, 12, "Hộp mực HP 107A"))
    prod(db, td, "TD-SLOW", "Máy scan cũ", 24)  # tồn chậm, chưa ghép trang web
    sold(db, td, 1, "TD-GOOD", 14)
    sold(db, td, 2, "TD-INK", 7)
    sold(db, td, 3, "TD-SLOW", 3)
    sold(db, td, 4, "TD-GOOD", 1, day=TODAY - timedelta(days=120))
    db.commit()
    sales_opps.scan(db, td, today=TODAY)


def _auto(db, td):
    return list(db.query(Campaign).filter(Campaign.client_id == td.id, Campaign.auto.has_key("opp_id"))
                .order_by(Campaign.id))


def test_nhan_dien_hop_muc():
    assert auto_campaigns.is_ink("Hộp mực HP 107A") and auto_campaigns.is_ink("Drum Brother DR-2385")
    assert not auto_campaigns.is_ink("Máy in HP Laser 108w")


def test_muc_tieu_ban_kem_va_ton_cham():
    o = SalesOpportunity(kind="BAN_KEM", numbers={"cung_don": 6, "ngay": 180})
    assert auto_campaigns.target(o)[0] == 2  # 6 đơn / 180 ngày ≈ 0,9 mỗi 4 tuần, gấp rưỡi, tối thiểu 2
    o = SalesOpportunity(kind="TON_CHAM", numbers={"ton": 24, "ngay": 90})
    assert auto_campaigns.target(o) == (5, "Mục tiêu: bán được 5 trong số 24 đang tồn (khoảng 20%) trong 4 tuần.")


def test_tu_tao_nhap_du_phan(db, owner, td, data):
    run = auto_campaigns.run_client(db, owner, td)
    made = _auto(db, td)
    assert len(run.made) == 2 and len(made) == 2  # mặc định tối đa 2 nháp / tuần
    by_code = {campaigns.products_of(db, c)[0].ext_code: c for c in made}
    may, muc = by_code["TD-GOOD"], by_code["TD-INK"]
    assert may.status == "NHAP" and may.goal == "LOI_NHUAN" and may.start_date == date(2027, 3, 8)
    assert "Tạo từ mẫu: Đẩy một mã sản phẩm" not in may.note and "Nháp tự tạo từ Cơ hội bán" in may.note
    assert may.name.startswith("Đẩy ") and muc.name.startswith("Hộp mực")  # máy dùng mẫu mới, mực dùng mẫu hộp mực
    # 14 cái / 90 ngày ≈ 4,4 mỗi 4 tuần, tăng 30% → 6 đơn
    assert may.kpi == {"don": 6, "khach_hoi": 12}
    plan = campaigns.latest_plan(db, may).plan
    assert plan["cost_note"].startswith("Ngân sách gợi ý: 0đ") and plan["kpi_note"].startswith("Mục tiêu: 6 đơn")
    assert may.landing["status"] == "NHAP"
    item = db.get(ContentItem, may.auto["content_id"])
    assert item.channel == "FACEBOOK" and item.product_ref == "product:11" and item.planned_date == date(2027, 3, 8)
    o = db.get(SalesOpportunity, may.auto["opp_id"])
    assert o.status == "DA_TAO_CD" and o.campaign_id == may.id
    # Chạy lại trong tuần: đã đủ 2 nháp thì không làm thêm.
    assert auto_campaigns.run_client(db, owner, td).made == []


def test_ma_chua_ghep_web_va_cong_tac(db, owner, td, data):
    auto_campaigns.save_settings(db, owner, td.id, True, 3)
    run = auto_campaigns.run_client(db, owner, td)
    assert len(run.made) == 2 and any("chưa ghép trang sản phẩm" in n for n in run.notes)
    slow = db.query(SalesOpportunity).filter_by(client_id=td.id, key="TD-SLOW").one()
    assert slow.status == "MOI"  # vẫn là đề xuất thường


def test_tat_thi_khong_tao(db, owner, td, data):
    auto_campaigns.save_settings(db, owner, td.id, False, 2)
    assert auto_campaigns.run_client(db, owner, td).made == [] and _auto(db, td) == []
    auto_campaigns.save_settings(db, owner, td.id, True, 1)
    assert len(auto_campaigns.run_client(db, owner, td).made) == 1


def test_nut_chay_va_bo(db, owner, td, data, browser):
    auto_campaigns.run_client(db, owner, td)
    may, muc = _auto(db, td)
    browser.login("tuan")
    page = f"/chien-dich/{may.id}"
    html = browser.get(page).text
    assert "Nháp tự tạo từ Cơ hội bán" in html and "Bỏ nháp này" in html
    r = browser.submit(f"{page}/chay", {}, page=page)
    assert r.status_code == 303
    db.refresh(may)
    assert may.status == "DANG_CHAY" and may.auto.get("ran_by")
    html = browser.get(r.headers["location"]).text
    assert "Đã duyệt kế hoạch" in html and "Bỏ nháp này" not in html
    # Bỏ: xóa nháp, ẩn đề xuất 4 tuần, bài giữ lại nhưng bỏ ngày đăng.
    cid, oid, iid = muc.id, muc.auto["opp_id"], muc.auto["content_id"]
    page = f"/chien-dich/{cid}"
    r = browser.submit(f"{page}/bo-nhap", {}, page=page)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/khach-hang/{td.id}/co-hoi-ban")
    db.expire_all()
    assert db.get(Campaign, cid) is None
    o = db.get(SalesOpportunity, oid)
    assert o.status == "BO_QUA" and o.snooze_until == TODAY + timedelta(days=28)
    assert db.get(ContentItem, iid).planned_date is None


def test_trang_co_hoi_ban_luu_cong_tac(db, owner, td, data, browser):
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/co-hoi-ban"
    assert "Tự tạo nháp chiến dịch" in browser.get(page).text
    r = browser.submit(f"{page}/tu-tao", {"bat": "1", "so": "3"}, page=page)
    assert r.status_code == 303 and auto_campaigns.settings(db, td.id) == {"on": True, "per_week": 3, "tu_chay": True}
    r = browser.submit(f"{page}/tu-tao", {"so": "2"}, page=page)
    assert auto_campaigns.settings(db, td.id)["on"] is False


def test_n8n_thu_hai_zalo_bao_nhap(db, owner, td, data, browser, monkeypatch):
    monkeypatch.setattr(get_settings(), "n8n_key", "khoa-n8n")
    out = browser.post("/n8n/lap-lich", headers={"Authorization": "Bearer khoa-n8n"}).json()
    assert "Nháp chiến dịch mới" in out["tin"] and "#nhap-tu-dong" in out["tin"]


def test_tu_duyet_bo_anh_va_dua_len_web(db, make_user):
    from app import product_sets, studio
    from app.clients import ClientInput as CI
    from app.clients import create_client as cc
    from app import content
    from tests.test_bo_anh import _woo
    boss = make_user("chu", "owner")
    c = cc(db, boss, CI(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    content.save_connection(db, boss, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    state = {"images": [11], "uploads": []}
    http = _woo(state)
    pr = studio.products(db, boss, c.id, "108w", http=http)[0]
    sheet = product_sets.create_set(db, boss, c.id, pr, http=http)
    assert auto_campaigns.confirm_web_specs(db, boss, sheet.id) > 0
    assert product_sets.confirmed(db.get(type(sheet), sheet.id))
    a = {"sheet_id": sheet.id}
    note, wait = auto_campaigns._images_part(db, boss, a, http)
    assert wait and note == ""  # ảnh 04 còn chờ Codex soạn chữ: chưa đưa lên web
    assert state["uploads"] == []
    p04 = product_sets.set_projects(db, db.get(type(sheet), sheet.id))["04"]  # Codex trên Z2 soạn chữ xong
    product_sets.apply_choose(db, p04, {"phu_hop": ["Văn phòng nhỏ"]}, "Codex")
    db.commit()
    note, wait = auto_campaigns._images_part(db, boss, a, http)
    assert not wait and "lên trang sản phẩm" in note, note
    assert len(state["uploads"]) >= 3 and state["images"][-1] == 11
    assert all(p.status == "DONE" for p in product_sets.set_projects(db, db.get(type(sheet), sheet.id)).values())


def test_bai_cho_may_viet_thi_lam_noi_moi_gio(db, owner, td, data, browser):
    auto_campaigns.run_client(db, owner, td)
    may = _auto(db, td)[0]
    item = db.get(ContentItem, may.auto["content_id"])
    item.ai_status = "QUEUED"
    db.commit()
    notes = auto_campaigns.run(db, owner, may.id)
    db.refresh(may)
    assert may.status == "DANG_CHAY" and may.auto["pending"] and any("tự duyệt" in n for n in notes)
    item = db.get(ContentItem, may.auto["content_id"])
    item.ai_status, item.status, item.body = None, "DRAFT", "Máy in HP Laser 108w in 20 trang/phút."
    db.commit()
    assert auto_campaigns.follow_up(db, owner) == 1
    db.refresh(may)
    assert may.auto["pending"] is False and may.auto["post_done"]
    db.refresh(item)
    # Bài đã duyệt, hoặc bị chặn chờ duyệt tay (thông số chưa kiểm): không còn chờ máy nữa.
    assert item.status == "APPROVED" or any("duyệt tay" in n for n in may.auto["notes"])


# ---------- Soát trùng (22/11/2026) ----------

def test_ban_kem_bo_qua_ma_dang_trong_chien_dich(db, owner, td, data):
    from app.models import Product
    run = auto_campaigns.run_client(db, owner, td)
    assert len(run.made) == 2
    good = db.query(Product).filter_by(client_id=td.id, ext_code="TD-GOOD").one()
    ink = db.query(Product).filter_by(client_id=td.id, ext_code="TD-INK").one()
    busy = sales_opps._in_campaign(db, td.id, TODAY)
    assert {good.id, ink.id} <= busy
    assert sales_opps._pairs(db, td.id, TODAY, [good, ink], busy) == []


def test_mot_ma_mot_nhap(db, owner, td, data):
    auto_campaigns.run_client(db, owner, td)
    may = next(c for c in _auto(db, td) if campaigns.products_of(db, c)[0].ext_code == "TD-GOOD")
    good = campaigns.products_of(db, may)[0]
    o = SalesOpportunity(client_id=td.id, kind="BAN_KEM", key="TD-GOOD+TD-INK", codes=["TD-GOOD", "TD-INK"],
                         title="Máy + mực", reason="", numbers={"cung_don": 6, "ngay": 180}, score=9, status="MOI")
    db.add(o)
    db.commit()
    with pytest.raises(Exception) as e:
        auto_campaigns.make_draft(db, owner, td, o.id)
    assert "không tạo nháp trùng mã" in str(e.value.message)
    assert len(_auto(db, td)) == 2 and good.ext_code == "TD-GOOD"


def test_bai_fb_vua_dang_thi_dung_lai(db, owner, td, data):
    old = ContentItem(client_id=td.id, title="Máy in HP Laser 108w", channel="FACEBOOK", status="PUBLISHED",
                      product_ref="product:11", planned_date=TODAY - timedelta(days=5))
    db.add(old)
    db.commit()
    auto_campaigns.run_client(db, owner, td)
    may = next(c for c in _auto(db, td) if campaigns.products_of(db, c)[0].ext_code == "TD-GOOD")
    assert may.auto["content_id"] == old.id
    assert any("không viết bài mới" in n for n in may.auto["notes"])
    assert db.query(ContentItem).filter_by(client_id=td.id, product_ref="product:11").count() == 1


def test_bai_fb_cu_hon_30_ngay_van_viet_moi(db, owner, td, data):
    old = ContentItem(client_id=td.id, title="Máy in HP Laser 108w", channel="FACEBOOK", status="PUBLISHED",
                      product_ref="product:11", planned_date=TODAY - timedelta(days=40))
    db.add(old)
    db.commit()
    auto_campaigns.run_client(db, owner, td)
    may = next(c for c in _auto(db, td) if campaigns.products_of(db, c)[0].ext_code == "TD-GOOD")
    assert may.auto["content_id"] != old.id


def test_chay_kiem_lai_va_chay_du_trung(db, owner, td, data, browser):
    auto_campaigns.run_client(db, owner, td)
    may = next(c for c in _auto(db, td) if campaigns.products_of(db, c)[0].ext_code == "TD-GOOD")
    # Sau khi tạo nháp, có người đăng tay một bài FB cho chính sản phẩm này.
    db.add(ContentItem(client_id=td.id, title="Bài đăng tay 108w", channel="FACEBOOK", status="PUBLISHED",
                       product_ref="product:11", planned_date=TODAY - timedelta(days=1)))
    db.commit()
    browser.login("tuan")
    page = f"/chien-dich/{may.id}"
    html = browser.get(page).text
    assert "Có chỗ trùng" in html and "Chạy dù trùng" in html
    r = browser.submit(f"{page}/chay", {}, page=page)
    assert r.status_code == 400 and "Chưa chạy vì có chỗ trùng" in r.text
    db.refresh(may)
    assert may.status == "NHAP"
    r = browser.submit(f"{page}/chay", {"du_trung": "1"}, page=page)
    assert r.status_code == 303
    db.refresh(may)
    assert may.status == "DANG_CHAY" and may.auto.get("ran_despite")


# ---------- Tự động hoàn toàn (22/11/2026) ----------

def _zalo(monkeypatch, ok=True):
    from app import zalo
    sent = []
    monkeypatch.setattr(zalo, "owner_chat", lambda session: "chat-anh")
    monkeypatch.setattr(zalo, "send", lambda session, chat, text, http=None: (sent.append(text), ok)[1])
    return sent


def test_nut_tao_nhap_tay_ra_du_bo(db, owner, td, data, browser):
    good = db.query(SalesOpportunity).filter_by(client_id=td.id, key="TD-GOOD").one()
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/co-hoi-ban"
    assert "Tự chạy nháp" in browser.get(page).text
    r = browser.submit(f"{page}/tao-chien-dich", {"ma": str(good.id)}, page=page)
    assert r.status_code == 303 and "#nhap-tu-dong" in r.headers["location"]
    c = _auto(db, td)[0]
    assert c.auto.get("by_hand") and c.auto.get("content_id") and c.landing["status"] == "NHAP"
    assert campaigns.latest_plan(db, c) is not None
    # Nháp tay không ăn vào suất tự tạo sáng Thứ 2.
    assert auto_campaigns.made_this_week(db, td.id) == 0
    html = browser.get(r.headers["location"]).text
    assert "Tự chạy:" in html and "Chờ báo Zalo" in html and "Hoãn, không tự chạy" in html


def test_nut_tao_nhap_ma_chua_ghep_web_ra_nhap_trong(db, owner, td, data, browser):
    slow = db.query(SalesOpportunity).filter_by(client_id=td.id, key="TD-SLOW").one()
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/co-hoi-ban"
    r = browser.submit(f"{page}/tao-chien-dich", {"ma": str(slow.id)}, page=page)
    assert r.status_code == 303
    db.refresh(slow)
    c = db.get(Campaign, slow.campaign_id)
    assert c.status == "NHAP" and not auto_campaigns.is_auto(c)


def test_tu_chay_sau_24h(db, owner, td, data, monkeypatch):
    from datetime import datetime, timezone
    sent = _zalo(monkeypatch)
    monkeypatch.setattr(auto_campaigns, "auto_blockers", lambda session, c: [])
    auto_campaigns.run_client(db, owner, td)
    now = datetime(2027, 3, 1, 2, tzinfo=timezone.utc)
    assert auto_campaigns.run_due(db, owner, "https://app", now=now) == {"bao": 2, "chay": 0}
    assert "TỰ CHẠY" in sent[0] and "/hoan-chien-dich/" in sent[0]
    # Chưa đủ 24 giờ: không chạy, không báo lại.
    assert auto_campaigns.run_due(db, owner, "https://app", now=now + timedelta(hours=23)) == {"bao": 0, "chay": 0}
    may, muc = _auto(db, td)
    auto_campaigns.set_hold(db, owner, muc.id, True)
    assert auto_campaigns.run_due(db, owner, "https://app", now=now + timedelta(hours=25)) == {"bao": 0, "chay": 1}
    db.expire_all()
    may, muc = db.get(Campaign, may.id), db.get(Campaign, muc.id)
    assert may.status == "DANG_CHAY" and may.auto["auto_ran"] and muc.status == "NHAP"
    assert any("Đã tự chạy" in t for t in sent)


def test_zalo_loi_thi_khong_tu_chay(db, owner, td, data, monkeypatch):
    from datetime import datetime, timezone
    _zalo(monkeypatch, ok=False)
    monkeypatch.setattr(auto_campaigns, "auto_blockers", lambda session, c: [])
    auto_campaigns.run_client(db, owner, td)
    now = datetime(2027, 3, 1, 2, tzinfo=timezone.utc)
    for h in (0, 30, 60):
        assert auto_campaigns.run_due(db, owner, "https://app", now=now + timedelta(hours=h)) == {"bao": 0, "chay": 0}
    assert all(c.status == "NHAP" for c in _auto(db, td))


def test_tat_tu_chay_va_con_trung(db, owner, td, data, monkeypatch):
    from datetime import datetime, timezone
    sent = _zalo(monkeypatch)
    auto_campaigns.run_client(db, owner, td)
    may = next(c for c in _auto(db, td) if campaigns.products_of(db, c)[0].ext_code == "TD-GOOD")
    db.add(ContentItem(client_id=td.id, title="Bài đăng tay 108w", channel="FACEBOOK", status="PUBLISHED",
                       product_ref="product:11", planned_date=TODAY - timedelta(days=1)))
    db.commit()
    assert any("đăng" in b or "trùng" in b.lower() for b in auto_campaigns.auto_blockers(db, may))
    now = datetime(2027, 3, 1, 2, tzinfo=timezone.utc)
    auto_campaigns.run_due(db, owner, "https://app", now=now)
    auto_campaigns.run_due(db, owner, "https://app", now=now + timedelta(hours=48))
    db.refresh(may)
    assert may.status == "NHAP" and may.auto.get("blocked")
    assert any("CHƯA tự chạy" in t for t in sent)
    auto_campaigns.save_auto_run(db, owner, td.id, False)
    assert auto_campaigns.auto_run_state(db, may)["state"] == "TAT"


def test_link_hoan_tu_zalo(db, owner, td, data, browser):
    auto_campaigns.run_client(db, owner, td)
    c = _auto(db, td)[0]
    link = auto_campaigns.hold_link("", c.id)
    assert browser.get(link.replace("k=", "k=sai")).status_code == 403
    assert "Hoãn tự chạy" in browser.get(link).text
    db.refresh(c)
    assert not c.auto.get("hold")  # mở link chưa hoãn (máy xem trước link của Zalo không tự bấm)
    r = browser.post(link)
    assert r.status_code == 200 and "Đã hoãn" in r.text
    db.refresh(c)
    assert c.auto["hold"] and auto_campaigns.auto_run_state(db, c)["state"] == "HOAN"


def test_nhap_tay_du_bo_co_nut_chay_khong_tu_chay():
    """Nháp đủ bộ anh yêu cầu tạo tay (auto.tay, không opp_id): có nút Chạy, không vào lượt tự chạy 24h."""
    tay = Campaign(auto={"tay": True, "content_id": 1, "sheet_id": 2, "wp_id": 3})
    assert auto_campaigns.is_auto(tay)
    assert auto_campaigns.is_auto(Campaign(auto={"opp_id": 5}))
    assert not auto_campaigns.is_auto(Campaign(auto={}))
    assert not auto_campaigns.is_auto(Campaign(auto=None))
    assert auto_campaigns.auto_run_state(None, tay) == {"state": "TAY"}


def _blank(db, td, owner, key):
    """Nháp trống như nút Tạo nháp cũ (trước 22/11/2026): chỉ tên + sản phẩm."""
    o = db.query(SalesOpportunity).filter_by(client_id=td.id, key=key).one()
    sales_opps.create_campaign(db, owner, td.id, o.id)
    db.refresh(o)
    return db.get(Campaign, o.campaign_id), o


def test_nhap_trong_lam_du_bo_va_chay_mot_nut(db, owner, td, data, browser):
    c, o = _blank(db, td, owner, "TD-INK")
    assert auto_campaigns.blank_opp(db, c).id == o.id
    browser.login("tuan")
    page = f"/chien-dich/{c.id}"
    html = browser.get(page).text
    assert "Nháp trống từ Cơ hội bán" in html and "Làm đủ bộ và Chạy" in html
    cid = c.id
    r = browser.submit(f"{page}/lam-du-bo", {}, page=page)
    assert r.status_code == 303
    db.expunge_all()
    assert db.query(Campaign).filter_by(id=cid).first() is None
    o = db.query(SalesOpportunity).filter_by(client_id=td.id, key="TD-INK").one()
    new = db.get(Campaign, o.campaign_id)
    assert new.status == "DANG_CHAY" and new.auto.get("opp_id") == o.id and new.auto.get("by_hand")
    assert new.auto.get("content_id") and campaigns.latest_plan(db, new) is not None


def test_nhap_trong_chua_ghep_web_bao_loi_giu_nguyen(db, owner, td, data):
    c, o = _blank(db, td, owner, "TD-SLOW")
    with pytest.raises(Exception) as e:
        auto_campaigns.fill_blank(db, owner, c.id)
    assert "chưa có trang sản phẩm" in str(e.value.message)
    db.rollback()
    assert db.get(Campaign, c.id) is not None


def test_nhap_trong_tu_ghep_web_theo_sku(db, owner, td, data):
    w = web(db, td, 99, "Máy scan cũ")
    w.sku = "td-slow"
    db.commit()
    c, o = _blank(db, td, owner, "TD-SLOW")
    new = auto_campaigns.fill_blank(db, owner, c.id)
    assert db.query(Product).filter_by(client_id=td.id, ext_code="TD-SLOW").one().web_item_id == w.id
    assert new.auto["wp_id"] == 99


def test_bo_nhap_trong(db, owner, td, data, browser):
    c, o = _blank(db, td, owner, "TD-SLOW")
    browser.login("tuan")
    page = f"/chien-dich/{c.id}"
    cid, oid = c.id, o.id
    r = browser.submit(f"{page}/bo-nhap", {}, page=page)
    assert r.status_code == 303
    db.expunge_all()
    assert db.query(Campaign).filter_by(id=cid).first() is None
    o = db.get(SalesOpportunity, oid)
    assert o.status == "BO_QUA" and o.campaign_id is None


def test_landing_khong_trung_duong_dan_trang_san_pham(db, owner, td, data):
    """Mẫu Hộp mực đặt tên chiến dịch theo sản phẩm: đường dẫn landing không được trùng trang sản phẩm."""
    from app import campaign_landing, campaign_templates
    w = db.query(WebItem).filter_by(client_id=td.id, wp_id=12).one()
    p = db.query(Product).filter_by(client_id=td.id, ext_code="TD-INK").one()
    c = campaign_templates.create_from(db, owner, td.id, {"mau": "DAY_MA_HOP_MUC"},
                                       lambda k: [str(p.id)] if k == "product_ids" else [])
    w.slug = campaign_landing.slugify(c.name)
    db.commit()
    assert any("trùng trang có sẵn" in x for x in campaign_landing.problems(db, c))
    assert campaign_landing.free_slug(db, td.id, w.slug) == w.slug + "-giao-tan-noi"
    c2 = campaign_templates.create_from(db, owner, td.id, {"mau": "DAY_MA_HOP_MUC"},
                                        lambda k: [str(p.id)] if k == "product_ids" else [])
    assert c2.landing["data"]["slug"] == w.slug + "-giao-tan-noi"


# ---------- AI tick "Đã kiểm thông số" cho bài chiến dịch (08/12/2026) ----------

def _ket_vi_thong_so(db, owner, td, body):
    """Giả lập chiến dịch đã chạy trước 08/12: bài Facebook bị kẹt vì chưa tick "Đã kiểm thông số"."""
    auto_campaigns.run_client(db, owner, td)
    may = next(c for c in _auto(db, td) if campaigns.products_of(db, c)[0].ext_code == "TD-GOOD")
    item = db.get(ContentItem, may.auto["content_id"])
    item.ai_status, item.status, item.body, item.specs_checked = None, "DRAFT", body, False
    specs = [["20 trang/phút", "Tốc độ in"], ["A4", "Khổ giấy"], ["Wi-Fi", "Kết nối"]]
    w = db.query(WebItem).filter_by(client_id=td.id, wp_id=11).one()
    w.specs = specs
    from app.product_post import fingerprint
    item.specs, item.product_data = specs, {**(item.product_data or {}), "fp": fingerprint(w)}
    may.status = "DANG_CHAY"
    from datetime import datetime, timezone
    may.auto = {**may.auto, "post_done": True, "pending": False, "ran_at": datetime.now(timezone.utc).isoformat()}
    db.commit()
    return may, item


def test_ai_tick_thong_so_bai_chien_dich_bi_ket(db, owner, td, data):
    may, item = _ket_vi_thong_so(db, owner, td, "Máy in HP Laser 108w in 20 trang/phút.")
    from app.autopublish_policy import never_reason
    assert item.product_ref and never_reason(db, f"content:{item.id}") == ""
    assert auto_campaigns.follow_up(db, owner) == 1
    db.refresh(item)
    db.refresh(may)
    assert item.specs_checked, may.auto.get("notes")
    # còn chặn lý do khác (ảnh, link) thì ghi đúng lý do đó, không còn "Đã kiểm thông số"
    assert not any("Đã kiểm thông số" in n for n in may.auto["notes"])
    assert auto_campaigns.follow_up(db, owner) == 0  # không lặp lại


def test_bai_co_gia_van_cho_duyet_tay(db, owner, td, data):
    may, item = _ket_vi_thong_so(db, owner, td, "Máy in HP Laser 108w in 20 trang/phút, giá 2.500.000đ.")
    assert not auto_campaigns.ai_check_specs(db, item)
    assert auto_campaigns.follow_up(db, owner) == 0
    db.refresh(item)
    assert not item.specs_checked and item.status == "DRAFT"


def test_ghi_dung_ly_do_cho_duyet_tay(db, owner, td, data):
    may, item = _ket_vi_thong_so(db, owner, td, "Máy in HP Laser 108w in 20 trang/phút, bảo hành 12 tháng.")
    note, wait = auto_campaigns._post_part(db, owner, {"content_id": item.id})
    assert not wait and "duyệt tay" in note and "Đã kiểm thông số" not in note, note
