"""Đợt 3: tự lập lịch tuần từ từ khóa Đã chọn, ưu tiên khu vực đứng đầu, rải Thứ 2/4/6."""
import json
import os
from datetime import date

import pytest

from app import n8n_api, planner
from app.clients import ClientInput, create_client, save_brand
from app.errors import BusinessError
from app.models import ContentItem, Keyword

MON = date(2026, 11, 16)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="3"))
    save_brand(db, owner, c.id, {"areas": "Bình Tân\nQuận 6\nTân Phú"})
    return c


def _kw(db, c, text, area, status="CHOSEN"):
    k = Keyword(client_id=c.id, keyword=text, keyword_plain=text.lower(), area=area, status=status)
    db.add(k)
    db.commit()
    return k


def test_ngay_rai_deu_va_thu_hai_tuan_sau():
    assert planner.next_monday(date(2026, 11, 9)) == MON           # Thứ 2 → Thứ 2 tuần sau
    assert planner.next_monday(date(2026, 11, 15)) == MON          # Chủ nhật
    assert planner._slots(MON, 3, set()) == [MON, date(2026, 11, 18), date(2026, 11, 20),
                                              date(2026, 11, 17), date(2026, 11, 19), date(2026, 11, 21)]
    assert planner._slots(MON, 3, {MON})[0] == date(2026, 11, 18)


def test_lap_lich_uu_tien_khu_vuc_dau_va_khong_tao_thua(db, owner, td, monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    _kw(db, td, "sửa máy in tân phú", "Tân Phú")
    _kw(db, td, "nạp mực quận 6", "Quận 6")
    _kw(db, td, "nạp mực bình tân", "Bình Tân")
    _kw(db, td, "mực in bình tân", "Bình Tân", status="NEW")   # chưa chọn thì không lấy
    _kw(db, td, "máy in quận 12", "")
    r = planner.plan_week(db, owner, td.id, MON)
    got = [(i.planned_date, i.title) for i in r.items]
    assert got == [(MON, "Nạp mực bình tân"), (date(2026, 11, 18), "Nạp mực quận 6"),
                   (date(2026, 11, 20), "Sửa máy in tân phú")]
    assert all(i.ai_status == "QUEUED" for i in r.items)  # tự vào hàng chờ viết như bài tạo tay
    # Chạy lại cùng tuần: đã đủ 3 bài thì không tạo thêm.
    assert planner.plan_week(db, owner, td.id, MON).items == []


def test_bai_chua_xep_ngay_duoc_xep_truoc_roi_bao_thieu_chu_de(db, owner, td, monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    loose = ContentItem(client_id=td.id, title="Bài anh tự thêm", channel="WEB")
    db.add(loose)
    db.commit()
    _kw(db, td, "nạp mực bình tân", "Bình Tân")
    r = planner.plan_week(db, owner, td.id, MON)
    assert [i.title for i in r.items] == ["Bài anh tự thêm", "Nạp mực bình tân"] and r.missing == 1
    assert db.get(ContentItem, loose.id).planned_date == MON


def test_tin_zalo_lap_lich(db, owner, td, monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr(n8n_api, "today_vn", lambda: date(2026, 11, 9))
    _kw(db, td, "nạp mực bình tân", "Bình Tân")
    out = n8n_api.plan(db, "https://app")
    assert out["co_tin"] and out["so_bai"] == 1
    assert "tuần 16/11" in out["tin"] and "Thiếu 2 chủ đề" in out["tin"] and "https://app/bai/" in out["tin"]
    # Khách tắt tự lập lịch thì không đụng tới.
    other = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG"))
    _kw(db, other, "sửa máy in", "")
    n8n_api.plan(db, "https://app")
    assert db.query(ContentItem).filter_by(client_id=other.id).count() == 0


def test_so_bai_moi_tuan_hop_le(db, owner):
    with pytest.raises(BusinessError):
        create_client(db, owner, ClientInput(name="X", weekly_posts="20"))


def test_nut_lap_lich_tren_trang_lich(browser, db, owner, td, monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    _kw(db, td, "nạp mực bình tân", "Bình Tân")
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/lich"
    assert "Lập lịch tuần sau ngay" in browser.get(page).text
    r = browser.submit(f"/khach-hang/{td.id}/lap-lich-tuan", {}, page=page)
    assert r.status_code == 303
    assert db.query(ContentItem).filter_by(client_id=td.id).count() == 1


def test_workflow_lap_lich_hop_le():
    path = os.path.join(os.path.dirname(__file__), "..", "deploy", "n8n", "lap-lich-tuan.json")
    wf = json.load(open(path, encoding="utf-8"))
    names = {n["name"] for n in wf["nodes"]}
    for src, links in wf["connections"].items():
        assert src in names and all(c["node"] in names for b in links["main"] for c in b)
    text = json.dumps(wf, ensure_ascii=False)
    assert "/n8n/lap-lich" in text and "0 6 * * 1" in text and "duyet-dang" not in text
