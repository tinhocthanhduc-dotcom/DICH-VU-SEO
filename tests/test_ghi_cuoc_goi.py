"""Ghi cuộc gọi hotline 3 chạm (lộ trình kênh 2027, T1 Google Business)."""
import re
from datetime import datetime, timezone

import pytest

from app import leads
from app.clients import ClientInput, create_client
from app.errors import BusinessError


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def test_ghi_cuoc_goi_kenh_la_noi_khach_biet(db, owner, td):
    at = datetime(2027, 1, 5, 3, tzinfo=timezone.utc)
    lead = leads.record_call(db, owner, td.id, {"source": "MAPS", "kind": "MUC"}, now=at)
    assert lead.channel == "MAPS" and lead.need == "Gọi hotline · Mực, vật tư" and lead.code == "L-2701-0001"
    more = leads.record_call(db, owner, td.id, {"source": "DIEN_THOAI", "kind": "SUA", "need": " máy  2900 kẹt giấy "},
                             now=at)
    assert more.need == "Gọi hotline · Sửa máy, bảo trì · máy 2900 kẹt giấy"


def test_ghi_cuoc_goi_bat_buoc_chon_va_chan_sdt(db, owner, td):
    with pytest.raises(BusinessError):
        leads.record_call(db, owner, td.id, {"kind": "MUC"})
    with pytest.raises(BusinessError):
        leads.record_call(db, owner, td.id, {"source": "MAPS", "kind": "XYZ"})
    with pytest.raises(BusinessError):
        leads.record_call(db, owner, td.id, {"source": "MAPS", "kind": "MUC", "need": "gọi lại 0909 123 456"})


def test_man_ghi_cuoc_goi_ba_cham(db, owner, td, browser):
    c = browser
    c.login("tuan")
    r = c.get("/ghi-goi", follow_redirects=False)
    assert r.headers["location"] == f"/khach-hang/{td.id}/ghi-goi"
    page = c.get(f"/khach-hang/{td.id}/ghi-goi")
    assert page.status_code == 200 and "Khách biết mình qua đâu" in page.text
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    r = c.post(f"/khach-hang/{td.id}/ghi-goi", data={"csrf": csrf, "source": "WEB", "kind": "MAY"},
               follow_redirects=True)
    assert "Đã ghi cuộc gọi" in r.text and "Cuộc gọi vừa ghi" in r.text
    bad = c.post(f"/khach-hang/{td.id}/ghi-goi", data={"csrf": csrf, "kind": "MAY"})
    assert bad.status_code == 400 and "Khách biết mình qua đâu" in bad.text
