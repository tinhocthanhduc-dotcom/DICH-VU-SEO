"""Nút Bỏ bài (10/12/2026): bài trùng chưa lên web ẩn khỏi Lịch, không tự viết/đăng, không xóa, Lấy lại được."""
import pytest

from app import chat_import, content, team, web_index
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import AuditLog, ContentItem, TeamTask

LONG = "\n\n".join(f"NGƯỜI HỎI:\nLaptop Snapdragon cắm máy in Canon LBP6030 nhận USB nhưng không cài được driver, "
                   f"thử cách {i} vẫn lỗi, làm sao?\n\nCHATGPT:\nKết luận {i}: dùng driver ARM64 hoặc in qua máy khác."
                   for i in range(4))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    c.team_on, c.auto_write = True, True
    db.commit()
    return c


def test_bo_bai_an_khoi_lich_va_lay_lai(db, owner, td, browser):
    item = content.create_item(db, owner, td.id, "Laptop Snapdragon không cài được driver Canon LBP6030",
                               planned_date="2026-12-10")
    item.body, item.status, item.ai_status = "## Nội dung\nBài viết.", "DRAFT", None
    db.commit()
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/lich?thang=2026-12"
    assert "Canon LBP6030" in browser.get(page).text

    r = browser.submit(f"/bai/{item.id}/bo-bai", {"reason": "trùng bài 147"}, page=f"/bai/{item.id}")
    assert r.status_code == 303
    db.expire_all()
    it = db.get(ContentItem, item.id)
    assert it.status == "DROPPED" and it.body  # không xóa nội dung
    assert any(e.action == "Bỏ bài" and "147" in e.note for e in it.events)
    assert db.query(AuditLog).filter_by(action="content.drop").count() == 1

    html = browser.get(page).text
    assert "Canon LBP6030" not in html and "Đã bỏ 1" in html
    assert "Canon LBP6030" in browser.get(page + "&trang_thai=DROPPED").text
    assert "Bài này đã bỏ" in browser.get(f"/bai/{item.id}").text
    # bài đã bỏ không làm bài mới bị báo trùng
    assert not [m for m in web_index.similar(db, td.id, it.title) if m.is_dup]

    browser.submit(f"/bai/{item.id}/lay-lai", {}, page=f"/bai/{item.id}")
    db.expire_all()
    assert db.get(ContentItem, item.id).status == "DRAFT"


def test_chi_bo_duoc_bai_chua_len_web(db, owner, td):
    item = content.create_item(db, owner, td.id, "Bài đã đăng")
    item.status = "PUBLISHED"
    db.commit()
    with pytest.raises(BusinessError):
        content.drop(db, owner, item.id)


def test_bo_bai_chat_trung_thi_phieu_doi_ai_bo_va_dan_lai_khong_bi_chan_boi_bai_da_bo(db, owner, td):
    td.team_on = True
    db.commit()
    first = chat_import.create(db, owner, td.id, text=LONG)
    content.drop(db, owner, first.id, "nhập nhầm")
    t = db.query(TeamTask).filter_by(ref=f"content:{first.id}").one()
    assert team._state(db, t)[0] == "BO"
    db.expire_all()
    assert db.get(ContentItem, first.id).ai_status is None  # máy không viết bài đã bỏ
    again = chat_import.create(db, owner, td.id, text=LONG)  # bài cũ đã bỏ: dán lại được
    assert again.dup_note == ""
