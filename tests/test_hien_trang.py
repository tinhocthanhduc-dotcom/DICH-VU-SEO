"""Đợt 1 Growth OS (D1-1, D1-2): biên bản hiện trạng chỉ đọc, chỉ in số tổng hợp, tính đúng baseline."""
from datetime import datetime, timedelta, timezone

from app import hien_trang
from app.clients import ClientInput, create_client
from app.models import ContentEvent, ContentItem, WorkerHeartbeat

NOW = datetime(2026, 11, 20, 3, 0, tzinfo=timezone.utc)


def _item(db, c, title, events, status="PUBLISHED", body="NỘI DUNG BÍ MẬT"):
    it = ContentItem(client_id=c.id, title=title, status=status, body=body)
    db.add(it)
    db.flush()
    for hours_ago, action in events:
        db.add(ContentEvent(content_id=it.id, actor="x", action=action, at=NOW - timedelta(hours=hours_ago)))
    db.commit()
    return it


def test_bien_ban_dem_dung_va_khong_lo_noi_dung(db, make_user):
    owner = make_user("tuan", "owner")
    td = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="4"))
    other = create_client(db, owner, ClientInput(name="Khách B", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    # Bài 1: đạt soát chéo ngay, duyệt sau 10 giờ, đăng.
    _item(db, td, "Bài 1", [(50, "Gửi Codex viết"), (40, "Đạt soát chéo"), (30, "Nhóm duyệt"), (29, "Đăng lên web")])
    # Bài 2: lần đầu chưa đạt, lần sau đạt, duyệt sau 2 giờ.
    _item(db, td, "Bài 2", [(60, "Tự gửi Claude viết"), (55, "Chưa đạt soát chéo, gửi viết lại"),
                             (20, "Đạt soát chéo"), (18, "Duyệt (khách nội bộ)")], status="APPROVED")
    # Bài 3: máy viết lỗi; sự kiện cũ hơn cửa sổ 30 ngày không tính.
    _item(db, td, "Bài 3", [(10, "Gửi Claude viết"), (9, "Không viết được"), (24 * 40, "Đăng lên web")], status="IDEA")
    # Khách khác: không lẫn số.
    _item(db, other, "Bài B", [(5, "Đăng lên web")])
    db.add(WorkerHeartbeat(name="codex", seen_at=NOW - timedelta(hours=2)))
    db.commit()

    d = hien_trang.collect(db, 30, now=NOW)
    a = next(c for c in d["clients"] if c["name"] == "Thành Đức")
    assert a["writes"] == 3 and a["write_fail"] == 1
    assert a["published"] == 1
    assert a["qc_first"] == (1, 2)
    assert sorted(a["waits"]) == [2.0, 10.0]
    assert a["auto"]["tu_dang"] == 0
    b = next(c for c in d["clients"] if c["name"] == "Khách B")
    assert b["published"] == 1 and b["writes"] == 0

    text = hien_trang.render(d)
    assert "50% (1/2)" in text and "6.0 giờ (trung vị, 2 bài)" in text
    assert "codex" in text and "tắt" in text
    assert "NỘI DUNG BÍ MẬT" not in text and "Bài 1" not in text
