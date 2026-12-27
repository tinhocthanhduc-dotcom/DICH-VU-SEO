"""Growth OS Đợt 4 (D4-3): chính sách tự đăng có phiên bản; bài/ảnh có giá, bảo hành, thông số không bao giờ tự đăng."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import autopublish_policy as ap
from app import content, team
from app.clients import ClientInput, create_client
from app.models import AuditLog, AutopublishPolicy, TeamTask
from tests.test_doi_ai_dot_2 import AI, MON

NOW = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)
    monkeypatch.setattr("app.opportunities.scan", lambda *a, **k: 0)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    c.team_on = True
    db.commit()
    return c


def _fix(db, owner, td, body=AI, hours_ago=30):
    item = content.create_item(db, owner, td.id, "Sửa bài cũ", update_ref=f"post:{hours_ago}")
    content.set_body(db, owner, item.id, pasted=body)
    item.ai_status = None
    t = TeamTask(client_id=td.id, week_start=MON, role="SEO", kind="BAI_SUA", ref=f"content:{item.id}",
                 title="Sửa bài", status="CHO_DUYET", ready_at=NOW - timedelta(hours=hours_ago))
    db.add(t)
    db.commit()
    return item, t

def test_moi_lan_doi_la_mot_phien_ban(db, owner, td):
    assert team.auto(td) == {"tu_dang": 0, "tu_dang_moi": 0, "tu_dang_mxh": 0, "tu_dang_oa": 0, "tu_dang_google": 0, "cho_sua": 24, "cho_moi": 24,
                             "diem_moi": 75, "version": 0}  # mặc định tắt; Đợt 2: bài mới 24 giờ, 75 điểm
    ap.save(db, owner, td, True, 24, 48, 70)
    ap.save(db, owner, td, True, 24, 48, 70)  # không đổi gì: không thêm phiên bản
    ap.save(db, owner, td, True, 12, 48, 75)
    db.commit()
    rows = db.scalars(select(AutopublishPolicy).order_by(AutopublishPolicy.version)).all()
    assert [(p.version, p.wait_edit_h, p.min_score) for p in rows] == [(1, 24, 70), (2, 12, 75)]
    assert team.auto(td)["version"] == 2 and team.auto(td)["cho_sua"] == 12
    assert db.scalar(select(AuditLog).where(AuditLog.action == "autopublish.policy")).detail["version"] == 1
    ngoai = create_client(db, owner, ClientInput(name="Tiệm Ngoài", status="ACTIVE", package="SEO_DIA_PHUONG"))
    assert ap.save(db, owner, ngoai, True, 24, 48, 70).enabled is False  # khách ngoài không bật được


@pytest.mark.parametrize("text,reason", [
    ("Nạp mực chỉ 50k mỗi lần.", "có giá tiền"),
    ("Giá bán: liên hệ", ""),  # 27/12/2026: "giá bán" không kèm con số không phải giá
    ("Giá từ 99 nghìn", "có giá tiền"),
    ("Xem cách nhận báo giá từ Thành Đức qua Zalo hoặc hotline.", ""),
    ("Máy được bảo hành 12 tháng.", "có nội dung bảo hành"),
    ("Hộp mực in khoảng 2.600 trang.", "có thông số sản phẩm"),
    ("Độ phân giải 1200 dpi, tốc độ 20 ppm.", "có thông số sản phẩm"),
    ("Xem tem thông số phía sau máy.", ""),          # chữ "thông số" không kèm con số: không chặn (09/12/2026)
    ("Mẹo giữ máy in bền: lau trục cuốn giấy mỗi tháng.", ""),
])
def test_nhan_ra_noi_dung_khong_tu_dang(text, reason):
    assert ap.text_reason(text) == reason


def test_bai_sua_chi_chan_so_moi_them():
    old = "Chai mực Ricoh 1 kg dùng cho MP 4000."
    assert ap.text_reason("Mực Ricoh MP 3590: chai 1 kg, đổ đầy hộp.", old) == ""
    assert ap.text_reason("Chai 1kg in khoảng 30.000 trang.", old) == "có thông số sản phẩm"
    assert ap.spec_hits("Chai 1kg in khoảng 30.000 trang.", old) == ["30.000 trang"]
    assert ap.text_reason("Chai 1 kg giá 450.000đ.", old) == "có giá tiền"   # giá luôn chặn


def test_bai_co_gia_hay_thong_so_khong_bao_gio_tu_dang(db, owner, td, monkeypatch):
    ap.save(db, owner, td, True, 24, 48, 70)
    db.commit()
    ok_item, ok_t = _fix(db, owner, td)
    _, price_t = _fix(db, owner, td, body=AI.replace("Bài ngắn.", "Nạp mực 100.000đ, bảo hành 6 tháng."), hours_ago=31)
    prod, prod_t = _fix(db, owner, td, hours_ago=32)
    prod.product_ref = "product:5"  # bài giới thiệu sản phẩm
    db.commit()
    done = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: done.append(i))
    r = team.autopublish(db, owner, NOW)
    assert [t.id for t, _ in r.upcoming] == [ok_t.id]  # chỉ bài không giá/thông số được báo trước
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert [t.id for t in r.published] == [ok_t.id] and done == [ok_item.id]
    for t in (price_t, prod_t):
        t = db.get(TeamTask, t.id)
        assert t.status == "CHO_DUYET" and t.notified_at is None and team.due_at(db, t, td) is None


def test_doi_chinh_sach_sau_khi_bao_thi_phai_bao_lai(db, owner, td, monkeypatch):
    ap.save(db, owner, td, True, 24, 48, 70)
    db.commit()
    item, t = _fix(db, owner, td)
    done = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: done.append(i))
    team.autopublish(db, owner, NOW)
    assert db.get(TeamTask, t.id).data["policy_version"] == 1
    ap.save(db, owner, td, True, 20, 48, 70)  # anh đổi giờ chờ sau khi Zalo đã báo
    db.commit()
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert r.published == [] and [x.id for x, _ in r.upcoming] == [t.id]  # báo lại theo phiên bản 2
    t = db.get(TeamTask, t.id)
    assert t.data["policy_version"] == 2 and t.notified_at == NOW + timedelta(hours=8)
    r = team.autopublish(db, owner, NOW + timedelta(hours=16))
    assert [x.id for x in r.published] == [t.id] and done == [item.id]
    t = db.get(TeamTask, t.id)
    assert t.data["policy_version"] == 2 and "phiên bản 2" in t.note
    log = db.scalar(select(AuditLog).where(AuditLog.action == "team.autopublish"))
    assert log.detail["policy_version"] == 2


def test_tat_tu_dang_la_phien_ban_moi(db, owner, td, monkeypatch):
    ap.save(db, owner, td, True, 24, 48, 70)
    db.commit()
    _, t = _fix(db, owner, td)
    team.autopublish(db, owner, NOW)
    ap.save(db, owner, td, False, 24, 48, 70)
    db.commit()
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert r.published == [] and r.upcoming == [] and team.auto(td)["version"] == 2
