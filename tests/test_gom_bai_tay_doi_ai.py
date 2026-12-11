"""11/12/2026 rà soát luồng: bài web tạo tay (Lịch, Từ khóa, Kế hoạch, Điểm SEO, dán link, Sản phẩm) vào Đội AI để
không bài nào nằm ngoài luồng tự đăng; bài có thể trùng / đề xuất trang sản phẩm thì không; lập lịch bỏ bài Đã bỏ."""
from sqlalchemy import select

from app import content, planner, team
from app.models import ContentItem, TeamTask
from tests.test_bai_sua_toi_uu_doi_ai import no_network, owner, tiem  # noqa: F401
from tests.test_doi_ai_dot_2 import AI, MON


def _task_of(db, item):
    return db.scalar(select(TeamTask).where(TeamTask.ref == f"content:{item.id}"))


def test_bai_moi_tao_tay_vao_doi_ai(db, owner, tiem):
    item = content.create_item(db, owner, tiem.id, "Đổ mực máy in Bình Tân", planned_date="2026-12-11")
    content.set_body(db, owner, item.id, pasted=AI)
    db.get(ContentItem, item.id).ai_status = None
    db.commit()
    team.refresh(db, [tiem.id])
    t = _task_of(db, item)
    assert t is not None and t.kind == "BAI_MOI" and (t.data or {}).get("nguon") == "tay"
    assert t.status == "CHO_DUYET" and t.week_start.weekday() == 0
    team.refresh(db, [tiem.id])
    assert len(db.scalars(select(TeamTask).where(TeamTask.ref == f"content:{item.id}")).all()) == 1


def test_bai_sua_tao_tay_vao_doi_ai(db, owner, tiem):
    item = content.create_item(db, owner, tiem.id, "Sửa máy in tại nhà", update_ref="post:11",
                               request_note="Anh dán link trang để viết lại")
    team.refresh(db, [tiem.id])
    t = _task_of(db, item)
    assert t is not None and t.kind == "BAI_SUA" and "dán link" in t.reason


def test_khong_nhan_bai_trung_de_xuat_san_pham_facebook(db, owner, tiem):
    dup = content.create_item(db, owner, tiem.id, "Bài có thể trùng")
    dup.dup_note = "Sửa máy in tại nhà (WEB)"
    prop = content.create_item(db, owner, tiem.id, "Đề xuất trang sản phẩm")
    prop.purpose = "CAP_NHAT"
    fb = content.create_item(db, owner, tiem.id, "Bài Facebook tay", channel="FACEBOOK")
    db.commit()
    team.refresh(db, [tiem.id])
    assert _task_of(db, dup) is None and _task_of(db, prop) is None and _task_of(db, fb) is None
    card_why = team.why_not_auto(db, None, tiem, dup)
    assert "Bỏ bài" in card_why


def test_doi_ai_tat_thi_khong_nhan(db, owner, tiem):
    tiem.team_on = False
    db.commit()
    item = content.create_item(db, owner, tiem.id, "Bài khi Đội AI tắt")
    team.refresh(db, [tiem.id])
    assert _task_of(db, item) is None


def test_lap_lich_bo_qua_bai_da_bo(db, owner, tiem):
    tiem.weekly_posts = 2
    db.commit()
    dropped = content.create_item(db, owner, tiem.id, "Bài đã bỏ")
    content.drop(db, owner, dropped.id)
    keep = content.create_item(db, owner, tiem.id, "Bài còn dùng")
    db.commit()
    planner.plan_week(db, owner, tiem.id, MON)
    db.expire_all()
    assert db.get(ContentItem, dropped.id).planned_date is None
    assert db.get(ContentItem, keep.id).planned_date is not None
