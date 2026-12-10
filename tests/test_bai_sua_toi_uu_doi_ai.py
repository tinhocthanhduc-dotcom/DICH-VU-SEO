"""10/12/2026: bài sửa tạo từ "Nên tối ưu" (nút Tạo bài cập nhật) vào Đội AI để tự đăng như bài sửa khác;
không tạo bản sửa thứ hai cho cùng bài cũ; "Sẽ tự đăng trong 24 giờ tới" tính trần mỗi ngày."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import autopublish_policy, content, opportunities, ops_center, team
from app.errors import BusinessError
from app.models import ContentItem, SeoOpportunity, TeamTask, WebItem
from tests.test_doi_ai_dot_2 import AI, MON
from tests.test_toi_uu_google import TODAY, FakeGoogle, _wp


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def tiem(db, owner):
    from app.clients import ClientInput, create_client
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="NOI_BO"))
    c.auto_write, c.gsc_site, c.team_on = False, "sc-domain:tiema.vn", True
    db.add(WebItem(client_id=c.id, kind="post", wp_id=11, title="Sửa máy in tại nhà", link="https://tiema.vn/sua-may-in/"))
    db.commit()
    content.save_connection(db, owner, c.id, "https://tiema.vn", "admin", "abcd")
    opportunities.scan(db, c, FakeGoogle(), today=TODAY)
    autopublish_policy.save(db, owner, c, True, 24, 24, 75)
    db.commit()
    return c


def _near(db, client):
    return next(o for o in opportunities.listing(db, client.id) if o.kind == "SAT_TOP")


def _task_of(db, item):
    return db.scalar(select(TeamTask).where(TeamTask.ref == f"content:{item.id}"))


def test_tao_bai_cap_nhat_vao_doi_ai_va_tu_dang(db, owner, tiem):
    item = opportunities.create_update(db, owner, _near(db, tiem).id, http=_wp([]))
    t = _task_of(db, item)
    assert t is not None and t.kind == "BAI_SUA" and (t.data or {}).get("nguon") == "toi_uu"
    assert "vị trí 11.4" in t.reason
    content.set_body(db, owner, item.id, pasted=AI)
    db.get(ContentItem, item.id).ai_status = None
    db.commit()
    team.refresh(db, [tiem.id])
    db.expire_all()
    t = db.get(TeamTask, t.id)
    assert t.status == "CHO_DUYET" and team.due_at(db, t, tiem) is not None   # có hẹn tự đăng (24 giờ bài sửa)


def test_khong_tao_ban_sua_thu_hai_cho_cung_bai_cu(db, owner, tiem):
    first = opportunities.create_update(db, owner, _near(db, tiem).id, http=_wp([]))
    o2 = SeoOpportunity(client_id=tiem.id, kind="IT_BAM", query="sửa máy in tại nhà", page="https://tiema.vn/sua-may-in/",
                        wp_ref="post:11", title="Sửa máy in tại nhà", impressions=50, clicks=1, position=9.0)
    db.add(o2)
    db.commit()
    with pytest.raises(BusinessError) as e:
        opportunities.create_update(db, owner, o2.id, http=_wp([]))
    assert f"bài #{first.id}" in e.value.message
    assert db.get(SeoOpportunity, o2.id).status == "NEW"


def test_bai_cu_chua_co_phieu_duoc_nhan_vao_doi_ai_tru_bai_trung(db, owner, tiem):
    tiem.team_on = False  # như bài tạo trước bản sửa: không có phiếu
    db.commit()
    item = opportunities.create_update(db, owner, _near(db, tiem).id, http=_wp([]))
    content.set_body(db, owner, item.id, pasted=AI)
    db.get(ContentItem, item.id).ai_status = None
    # một bản sửa khác cho cùng bài cũ, tạo tay, đã duyệt chưa đăng (như bài 54 và 142)
    dup = content.create_item(db, owner, tiem.id, "Bản sửa cũ", update_ref="post:11")
    dup.status = "APPROVED"
    db.commit()
    card = next(q for q in ops_center.queue(db, [tiem], datetime.now(timezone.utc), owner)
                if q.kind == "BAI" and q.id == item.id)
    assert f"bài #{dup.id}" in card.not_auto

    tiem.team_on = True
    db.commit()
    team.refresh(db, [tiem.id])
    assert _task_of(db, item) is None            # trùng bản sửa khác: không tự nhận, chờ anh chọn một
    dup.status = "PUBLISHED"
    db.commit()
    team.refresh(db, [tiem.id])
    t = _task_of(db, item)
    assert t is not None and t.kind == "BAI_SUA" and t.status == "CHO_DUYET"
    team.refresh(db, [tiem.id])
    assert len(db.scalars(select(TeamTask).where(TeamTask.ref == f"content:{item.id}")).all()) == 1


def test_sap_tu_dang_tinh_tran_moi_ngay(db, owner, tiem):
    now = datetime.now(timezone.utc)
    for k in range(5):
        i = content.create_item(db, owner, tiem.id, f"Sửa bài {k}", update_ref=f"post:{100 + k}")
        content.set_body(db, owner, i.id, pasted=AI)
        db.get(ContentItem, i.id).ai_status = None
        db.add(TeamTask(client_id=tiem.id, week_start=MON, role="SEO", kind="BAI_SUA", ref=f"content:{i.id}",
                        title=f"Sửa bài {k}", status="CHO_DUYET", ready_at=now - timedelta(hours=30 + k)))
    db.commit()
    cards = ops_center.queue(db, [tiem], now, owner)
    queue, soon = ops_center.split_auto(cards, now, {tiem.id: {"BAI_SUA": 1}})
    assert len(soon) == 2                                   # trần 3 bài sửa/ngày, hôm nay đã tự đăng 1
    capped = [q for q in queue if q.capped]
    assert len(capped) == 3 and all(q.capped == team.DAILY_CAP["BAI_SUA"] for q in capped)
