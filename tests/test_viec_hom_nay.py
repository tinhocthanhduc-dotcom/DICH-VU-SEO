from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import update

from app import content, dashboard
from app.clients import ClientInput, assign_member, create_client
from app.models import ContentEvent, ContentItem, WorkerHeartbeat

BASE = "https://marketing.test"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG",
                                             contact_name="Nam", phone="0909"))
    c.auto_write = False
    db.commit()
    return c


def _item(db, owner, client, title, status="IDEA", planned="", **kw):
    i = content.create_item(db, owner, client.id, title, planned_date=planned)
    i.status = status
    for k, v in kw.items():
        setattr(i, k, v)
    db.commit()
    return i


def test_gom_viec_theo_buoc(db, owner, tiem):
    today = date(2026, 11, 8)
    now = datetime(2026, 11, 8, 3, 0, tzinfo=timezone.utc)
    nhap = _item(db, owner, tiem, "Bài nháp", "DRAFT")
    _item(db, owner, tiem, "Đang viết", "DRAFT", ai_status="RUNNING")      # máy đang viết: chưa tới lượt duyệt
    gui = _item(db, owner, tiem, "Chờ gửi", "TEAM_OK")
    sua = _item(db, owner, tiem, "Khách sửa", "CHANGES", client_feedback="Thêm địa chỉ")
    len_web = _item(db, owner, tiem, "Đã duyệt", "APPROVED", planned="2026-11-01")
    _item(db, owner, tiem, "Đã đăng", "PUBLISHED", planned="2026-11-01")
    tre = _item(db, owner, tiem, "Trễ hạn", "IDEA", planned="2026-11-05")
    sap = _item(db, owner, tiem, "Sắp tới", "IDEA", planned="2026-11-12")
    _item(db, owner, tiem, "Còn xa", "IDEA", planned="2026-12-20")
    loi = _item(db, owner, tiem, "Máy lỗi", "IDEA", ai_status="FAILED", ai_error="Hết lượt")

    t = dashboard.build(db, owner, BASE, today=today, now=now)
    assert [i.id for i in t.to_review] == [nhap.id]
    assert [i.id for i in t.to_send] == [gui.id]
    assert [i.id for i in t.changes] == [sua.id]
    assert [i.id for i in t.to_publish] == [len_web.id]  # trễ ngày nhưng đã duyệt: không tính trễ
    assert [i.id for i in t.overdue] == [tre.id]
    assert [i.id for i in t.soon] == [sap.id]
    assert [i.id for i in t.ai_failed] == [loi.id]


def test_khach_chua_duyet_qua_3_ngay_co_tin_nhac(db, owner, tiem):
    moi = _item(db, owner, tiem, "Mới gửi", "TEAM_OK")
    cu = _item(db, owner, tiem, "Gửi lâu rồi", "TEAM_OK")
    content.send_to_client(db, owner, moi.id)
    content.send_to_client(db, owner, cu.id)
    db.execute(update(ContentEvent).where(ContentEvent.content_id == cu.id, ContentEvent.action == "Gửi khách duyệt")
               .values(at=datetime.now(timezone.utc) - timedelta(days=4)))
    db.commit()

    t = dashboard.build(db, owner, BASE)
    assert [(w.item.id, w.days) for w in t.waiting] == [(cu.id, 4), (moi.id, 0)]
    assert t.remind_count == 1
    w = t.waiting[0]
    assert w.review_url == f"{BASE}/duyet/{cu.review_token}"
    assert "Chào anh/chị Nam" in w.reminder and w.review_url in w.reminder and "Gửi lâu rồi" in w.reminder


def test_may_z2_khong_chay_thi_canh_bao(db, owner, tiem):
    now = datetime.now(timezone.utc)
    i = _item(db, owner, tiem, "Chờ viết")
    i.ai_status = "QUEUED"
    db.add(WorkerHeartbeat(name="codex-z2", seen_at=now - timedelta(hours=2)))
    db.commit()
    m = {x.code: x for x in dashboard.build(db, owner, BASE).machines}
    assert m["CODEX"].late and m["CODEX"].queued == 1
    assert "CLAUDE" not in m  # không khách nào dùng, chưa từng chạy: không hiện

    db.add(WorkerHeartbeat(name="codex-anh-z2", seen_at=now - timedelta(minutes=2)))  # máy vẽ ảnh vừa hỏi việc
    db.commit()
    assert not dashboard.build(db, owner, BASE).machines[0].late


def test_bien_tap_chi_thay_khach_duoc_giao(db, owner, tiem, make_user):
    ed = make_user("lan")
    khac = create_client(db, owner, ClientInput(name="Tiệm B", status="ACTIVE"))
    khac.auto_write = False
    db.commit()
    _item(db, owner, tiem, "Của A", "DRAFT")
    _item(db, owner, khac, "Của B", "DRAFT")
    assign_member(db, owner, tiem.id, ed.id, True)
    assert [i.title for i in dashboard.build(db, ed, BASE).to_review] == ["Của A"]


def test_trang_chu_la_dieu_hanh_gom_viec_hom_nay(browser, db, owner, tiem):
    """Trang "Việc hôm nay" đã gộp vào Điều hành (17/11/2026): mở / là vào Điều hành, không mất việc nào."""
    _item(db, owner, tiem, "Bài cần duyệt", "DRAFT", body="Nội dung bài.")
    cu = _item(db, owner, tiem, "Chờ khách lâu", "TEAM_OK")
    content.send_to_client(db, owner, cu.id)
    db.execute(update(ContentEvent).where(ContentEvent.content_id == cu.id).values(at=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    _item(db, owner, tiem, "Máy lỗi", ai_status="FAILED", ai_error="Hết lượt", planned="2026-01-02")
    db.commit()
    browser.login("tuan")
    r = browser.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dieu-hanh"
    r = browser.get("/dieu-hanh")
    assert r.status_code == 200 and "Việc hôm nay" not in r.text
    assert "Cần anh quyết (1)" in r.text and "Bài cần duyệt" in r.text
    assert "Tin nhắc khách qua Zalo" in r.text and "Hết lượt" in r.text and "Quá ngày đăng" in r.text
    db.execute(update(ContentItem).values(status="PUBLISHED"))
    db.commit()
    page = browser.get("/dieu-hanh").text
    assert "Không có gì chờ anh quyết" in page and "Việc khác đang chờ" not in page


def test_dang_nhap_xong_vao_viec_hom_nay(browser, owner):
    r = browser.login("tuan")
    assert r.headers["location"] == "/"


def test_may_ve_loi_thoi_bao_khi_bai_da_duyet(db, owner, tiem):
    """25/12/2026: bài đã duyệt / đã đăng / đã bỏ thì không Vẽ lại được nữa, nên "Máy vẽ lỗi" thôi báo."""
    from app.models import ImageJob
    jobs = {}
    for st in ("DRAFT", "TEAM_OK", "APPROVED", "PUBLISHED", "DROPPED"):
        i = _item(db, owner, tiem, f"Bài {st}", st)
        j = ImageJob(template="MEO", sizes=["NGANG"], headline=f"Ảnh {st}", status="FAILED", error="Hết lượt")
        i.image_jobs.append(j)
        db.commit()
        jobs[st] = j.id
    t = dashboard.build(db, owner, BASE)
    assert sorted(j.id for j in t.image_failed) == sorted([jobs["DRAFT"], jobs["TEAM_OK"]])
