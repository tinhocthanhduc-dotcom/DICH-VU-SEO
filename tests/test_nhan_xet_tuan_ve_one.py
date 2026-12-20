"""ADR-0009 chỗ 6: nhận xét tuần của trợ lý phân tích gửi về bản tin sáng ONE, mỗi tuần một lần."""
import httpx
import pytest

from app import one_work
from app.models import SyncState
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_bai_ke_hoach_one import TODAY, FakeOne, _calls, _http, td  # noqa: F401

TEXT = "Anh nên dồn sức cho Google Maps vì tuần qua kênh này ra nhiều khách hỏi nhất, Facebook chưa ra khách."


class NoteOne(FakeOne):
    def __init__(self, note=200):
        super().__init__()
        self.note = note

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ext/v1/notes":
            super().__call__(request)  # ghi lại lời gọi
            return httpx.Response(self.note, json={"created": True})
        return super().__call__(request)


def _state(db, td, status="XONG", week="2027-01-04", **ai):  # noqa: F811
    db.merge(SyncState(key=f"analyst:{td.id}", value={"found": 1, "so": {"tuan": week},
                                                       "ai": {"status": status, "text": TEXT, **ai}}))
    db.commit()


def test_gui_nhan_xet_tuan_mot_lan(db, owner, td):  # noqa: F811
    _state(db, td)
    fake = NoteOne()
    counts = one_work.run(db, owner, _http(fake), TODAY)
    [call] = _calls(fake, "/notes")
    assert call[3] == {"kind": "week", "period": "2027-01-04", "text": TEXT}
    assert counts["nhan_xet"] == 1 and "nhận xét tuần" in one_work.summary(counts)
    db.expire_all()
    assert db.get(SyncState, f"analyst:{td.id}").value["ai"]["one_sent"] == "2027-01-04"
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), TODAY)["nhan_xet"] == 0 and not _calls(fake, "/notes")


@pytest.mark.parametrize("status", ["CHO", "DANG", "LOI"])
def test_chua_xong_thi_khong_gui(db, owner, td, status):  # noqa: F811
    _state(db, td, status=status)
    fake = NoteOne()
    one_work.run(db, owner, _http(fake), TODAY)
    assert not _calls(fake, "/notes")


def test_one_cu_404_thu_lai_one_tu_choi_422_thi_thoi(db, owner, td):  # noqa: F811
    _state(db, td)
    assert one_work.run(db, owner, _http(NoteOne(note=404)), TODAY)["nhan_xet"] == 0
    db.expire_all()
    assert "one_sent" not in db.get(SyncState, f"analyst:{td.id}").value["ai"]
    assert one_work.run(db, owner, _http(NoteOne(note=422)), TODAY)["nhan_xet"] == 0
    db.expire_all()
    ai = db.get(SyncState, f"analyst:{td.id}").value["ai"]
    assert ai["one_sent"] == "2027-01-04" and ai["one_refused"] is True
