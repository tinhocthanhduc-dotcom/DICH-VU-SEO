"""Chép nội dung + link để chia sẻ tay vào nhóm / trang cá nhân, và gợi ý bài nên chạy quảng cáo (12/12/2026)."""
from datetime import datetime, timedelta, timezone

from app import facebook_share
from app.models import Publication
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_facebook import connected  # noqa: F401
from tests.test_facebook_anh import _draft


def _pub(db, client, item=None, metrics=None, days=1, url="https://www.facebook.com/111_9"):
    p = Publication(client_id=client.id, content_id=item.id if item else None, channel="FACEBOOK", level=1,
                    status="DA_DANG", url=url, ext_id="111_9", metrics=metrics or {},
                    at=datetime.now(timezone.utc) - timedelta(days=days))
    db.add(p)
    db.commit()
    return p


def test_chep_noi_dung_va_link(browser, db, owner, noi_bo, connected):  # noqa: F811
    item = _draft(db, owner, noi_bo, "Nạp mực tại nhà")
    p = _pub(db, noi_bo, item)
    text = facebook_share.share_texts(db, [p])[p.id]
    assert "https://www.facebook.com/111_9" in text and "**" not in text and len(text) > 40
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/facebook").text
    assert "Chép nội dung + link" in page and "111_9" in page


def test_goi_y_quang_cao_khong_chi_tien(browser, db, owner, noi_bo, connected):  # noqa: F811
    a = _draft(db, owner, noi_bo, "Bài nhiều chia sẻ")
    b = _draft(db, owner, noi_bo, "Bài ít tương tác")
    c = _draft(db, owner, noi_bo, "Bài cũ")
    _pub(db, noi_bo, a, {"reactions": 10, "comments": 2, "shares": 3, "reach": 200})
    _pub(db, noi_bo, b, {"reactions": 2})
    _pub(db, noi_bo, c, {"reactions": 50, "shares": 10}, days=45)
    rows = facebook_share.ad_suggestions(db, noi_bo.id)
    assert [r["item"].id for r in rows] == [a.id] and "3 lượt chia sẻ" in rows[0]["why"]
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/facebook?goi_y=1").text
    sec = page.split('id="quang-cao"')[1]
    assert f"/bai/{a.id}" in sec and f"/bai/{c.id}" not in sec and "không</b> chi tiền" in sec
