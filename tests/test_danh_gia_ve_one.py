"""Đánh giá Google về ONE, trả lời anh duyệt ở ONE thì app đăng (15/12/2026, ONE-160)."""
import json

import httpx
import pytest

from app import google_business as gbp
from app import one_reviews
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import GoogleBusinessConnection
from app.web_publish import encrypt

KEY = "one_app_" + "k" * 43
PATH = "accounts/1/locations/9"
REVIEWER = "Nguyễn Văn Đánh Giá"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "one_feed_key", KEY)
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    monkeypatch.setattr(get_settings(), "erp_client_code", c.code)
    return c


@pytest.fixture
def connected(db, td):
    conn = GoogleBusinessConnection(client_id=td.id, oauth_client_id="123-abc.apps.googleusercontent.com",
                                    oauth_secret_enc=encrypt("GOCSPX-abcdefghijklmnopqrstu"),
                                    refresh_token_enc=encrypt("r1"), account_name="accounts/1",
                                    location_name="locations/9", location_title="Mực in Thành Đức", status="SAN_SANG")
    db.add(conn)
    db.commit()
    return conn


def review(n, stars="FIVE", comment="Tốt", reply=None):
    r = {"name": f"{PATH}/reviews/rev{n}", "reviewId": f"rev{n}", "starRating": stars,
         "reviewer": {"displayName": REVIEWER, "profilePhotoUrl": "https://lh3.example/p.jpg"},
         "createTime": "2026-12-14T03:00:00Z", "updateTime": "2026-12-14T03:00:00Z", "comment": comment}
    if reply:
        r["reviewReply"] = {"comment": reply, "updateTime": "2026-12-14T05:00:00Z", "reviewReplyState": "APPROVED"}
    return r


class FakeGoogle:
    def __init__(self, reviews=None, put_status=200):
        self.reviews = [review(1, "TWO", "Chậm"), review(2, reply="Cảm ơn"), {"reviewId": "bad id!", "starRating": "ONE",
                        "createTime": "2026-12-14T03:00:00Z"}] if reviews is None else reviews
        self.put_status, self.puts, self.calls = put_status, [], []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append((req.method, url))
        if url.startswith(gbp.TOKEN_URL):
            return httpx.Response(200, json={"access_token": "a2"})
        if req.method == "GET" and "/reviews/" in url:
            return httpx.Response(200, json=next((r for r in self.reviews if r.get("name") and url.endswith(r["name"])), {}))
        if req.method == "GET" and url.startswith(f"{gbp.REVIEWS_API}/{PATH}/reviews"):
            return httpx.Response(200, json={"reviews": self.reviews})
        if req.method == "PUT":
            self.puts.append((url, json.loads(req.content)))
            if self.put_status == 200:
                return httpx.Response(200, json={"comment": "x"})
            return httpx.Response(self.put_status, json={"error": {"code": self.put_status, "status": {
                429: "RESOURCE_EXHAUSTED", 404: "NOT_FOUND", 401: "UNAUTHENTICATED"}.get(self.put_status, "X"),
                "message": "m"}})
        return httpx.Response(404, json={})


class FakeOne:
    def __init__(self, replies=None, status=200):
        self.replies, self.status, self.sent, self.results = replies or [], status, [], []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == f"Bearer {KEY}"
        path = req.url.path
        if path == "/ext/v1/reviews":
            body = json.loads(req.content)
            self.sent.append(body)
            return httpx.Response(self.status, json={"created": len(body["items"]), "updated": 0, "skipped": 0})
        if path == "/ext/v1/review-replies/take":
            return httpx.Response(self.status, json={"items": self.replies})
        if path.startswith("/ext/v1/review-replies/") and path.endswith("/result"):
            self.results.append((path.split("/")[4], json.loads(req.content)))
            return httpx.Response(200, json={"status": json.loads(req.content)["result"]})
        return httpx.Response(404)


def _one(fake):
    return httpx.Client(base_url="http://one-api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": f"Bearer {KEY}"})


def _google(fake):
    return httpx.Client(transport=httpx.MockTransport(fake))


def test_gui_danh_gia_khong_ten_nguoi_danh_gia(db, connected):
    one, google = FakeOne(), FakeGoogle()
    assert one_reviews.send_reviews(db, http=_one(one), google=_google(google)) == {"created": 2, "updated": 0,
                                                                                    "skipped": 0}
    items = one.sent[0]["items"]
    assert [(i["id"], i["rating"], i["replied"]) for i in items] == [("rev1", 2, False), ("rev2", 5, True)]
    assert items[0] == {"id": "rev1", "location": PATH, "rating": 2, "comment": "Chậm",
                        "created_at": "2026-12-14T03:00:00Z", "replied": False, "replied_at": None, "reply_state": None}
    assert items[1]["reply_state"] == "APPROVED"
    assert REVIEWER not in json.dumps(one.sent) and "lh3.example" not in json.dumps(one.sent)


def test_chua_noi_hoac_chua_san_sang_thi_khong_goi(db, td, monkeypatch):
    one, google = FakeOne(), FakeGoogle()
    assert one_reviews.send_reviews(db, http=_one(one), google=_google(google)) == {}  # chưa kết nối Google
    assert one.sent == [] and google.calls == []
    monkeypatch.setattr(get_settings(), "one_feed_key", "")
    assert one_reviews.post_replies(db, http=_one(one), google=_google(google)) == {}


def test_dang_dung_chu_da_duyet_roi_bao_one(db, connected):
    text = "Dạ cửa hàng xin lỗi anh/chị, mời gọi 028 1234 5678."
    one = FakeOne([{"id": "u1", "review_id": "rev1", "location": PATH, "text": text, "queued_at": "x"}])
    google = FakeGoogle()
    assert one_reviews.post_replies(db, http=_one(one), google=_google(google)) == {"posted": 1, "failed": 0, "later": 0}
    assert google.puts == [(f"{gbp.REVIEWS_API}/{PATH}/reviews/rev1/reply", {"comment": text})]
    assert one.results == [("u1", {"result": "posted"})]


@pytest.mark.parametrize(("status", "code"), [(429, "quota"), (404, "not_found"), (401, "auth")])
def test_google_tu_choi_bao_failed(db, connected, status, code):
    one = FakeOne([{"id": "u1", "review_id": "rev1", "location": PATH, "text": "Cảm ơn", "queued_at": "x"}])
    assert one_reviews.post_replies(db, http=_one(one), google=_google(FakeGoogle(put_status=status)))["failed"] == 1
    assert one.results == [("u1", {"result": "failed", "error": code})]


def test_dia_diem_doi_hoac_mat_ket_noi_khong_dang(db, connected):
    one = FakeOne([{"id": "u1", "review_id": "rev1", "location": "accounts/1/locations/10", "text": "Cảm ơn",
                    "queued_at": "x"}])
    google = FakeGoogle()
    one_reviews.post_replies(db, http=_one(one), google=_google(google))
    assert google.puts == [] and one.results == [("u1", {"result": "failed", "error": "location_changed"})]
    connected.status = "LOI"
    db.commit()
    one.results.clear()
    one.replies[0]["location"] = PATH
    one_reviews.post_replies(db, http=_one(one), google=_google(google))
    assert google.puts == [] and one.results == [("u1", {"result": "failed", "error": "not_connected"})]


def test_mang_loi_thi_de_one_giao_lai(db, connected):
    def broken(req):
        if str(req.url).startswith(gbp.TOKEN_URL):
            return httpx.Response(200, json={"access_token": "a2"})
        raise httpx.ConnectError("down")
    one = FakeOne([{"id": "u1", "review_id": "rev1", "location": PATH, "text": "Cảm ơn", "queued_at": "x"}])
    assert one_reviews.post_replies(db, http=_one(one), google=_google(broken)) == {"posted": 0, "failed": 0, "later": 1}
    assert one.results == []


@pytest.mark.parametrize("status", [500, 503])
def test_google_loi_may_chu_thi_de_one_giao_lai(db, connected, status):
    one = FakeOne([{"id": "u1", "review_id": "rev1", "location": PATH, "text": "Cảm ơn", "queued_at": "x"}])
    google = FakeGoogle(put_status=status)
    assert one_reviews.post_replies(db, http=_one(one), google=_google(google)) == {"posted": 0, "failed": 0, "later": 1}
    assert len(google.puts) == 1 and one.results == []


def test_one_tu_choi_bao_loi_de_hieu(db, connected):
    with pytest.raises(BusinessError) as e:
        one_reviews.send_reviews(db, http=_one(FakeOne(status=401)), google=_google(FakeGoogle()))
    assert "Gửi đánh giá Google" in e.value.message


def test_to_item_bo_muc_la():
    assert one_reviews.to_item({"reviewId": "r", "starRating": "ZERO", "createTime": "t"}, PATH) is None
    assert one_reviews.to_item(review(1) | {"name": "accounts/2/locations/3/reviews/rev1"}, PATH) is None
    long = one_reviews.to_item(review(1, comment="x" * 9000), PATH)
    assert len(long["comment"]) == one_reviews.MAX_COMMENT
    assert one_reviews.to_item(review(1, comment="  "), PATH)["comment"] is None


def test_chua_tung_noi_google_thi_khong_hoi_one(db, td):
    one = FakeOne([{"id": "u1", "review_id": "rev1", "location": PATH, "text": "Cảm ơn", "queued_at": "x"}])
    assert one_reviews.post_replies(db, http=_one(one), google=_google(FakeGoogle())) == {}
    assert one.results == []


# ---- ADR-0009 ONE chỗ chồng 4: đánh giá đang chảy sang ONE thì app tắt dán tay ----

def _sent(db, td, hours_ago=1):
    from datetime import datetime, timedelta, timezone

    from app.models import AuditLog
    db.add(AuditLog(client_id=td.id, action="one.reviews_out", detail={},
                    at=datetime.now(timezone.utc) - timedelta(hours=hours_ago)))
    db.commit()


def test_dan_tay_luon_dung_duoc(db, owner, td, connected):
    """29/12/2026: app chạy độc lập; đánh giá đang sang ONE vẫn dán, nhờ máy soạn trong app được."""
    from app import review_replies
    _sent(db, td, hours_ago=one_reviews.FLOWING_HOURS + 1)
    assert not one_reviews.flowing(db, td)
    _sent(db, td)
    assert one_reviews.flowing(db, td)
    assert review_replies.add(db, owner, td.id, "Bình", "4", "Ổn").client_id == td.id


def test_trang_danh_gia_luon_co_form(browser, db, owner, td, connected):
    browser.login("tuan")
    r = browser.get(f"/khach-hang/{td.id}/danh-gia")
    assert "App tự lấy đánh giá mới từ Google" in r.text and "cũng sang ONE" not in r.text and "Nhờ máy soạn trả lời" in r.text
    _sent(db, td)
    r = browser.get(f"/khach-hang/{td.id}/danh-gia")
    assert r.status_code == 200 and "Các đánh giá này cũng sang ONE" in r.text and "Nhờ máy soạn trả lời" in r.text


def test_da_tra_loi_tren_google_thi_khong_ghi_de(db, connected):
    one = FakeOne([{"id": "u1", "review_id": "rev2", "location": PATH, "text": "Câu ONE duyệt", "queued_at": "x"}])
    google = FakeGoogle()   # rev2 đã có câu "Cảm ơn" do người trả lời tay
    assert one_reviews.post_replies(db, http=_one(one), google=_google(google))["failed"] == 1
    assert google.puts == [] and one.results == [("u1", {"result": "failed", "error": "already_replied"})]
    # ONE giao lại đúng câu đã lên (lần trước đăng được mà chưa báo được): ghi nhận đã đăng, không đăng lần nữa.
    one.replies[0]["text"], one.results = " Cảm ơn ", []
    assert one_reviews.post_replies(db, http=_one(one), google=_google(google))["posted"] == 1
    assert google.puts == [] and one.results == [("u1", {"result": "posted"})]
