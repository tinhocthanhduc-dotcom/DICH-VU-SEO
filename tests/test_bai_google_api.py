"""Đăng bài Google Business qua API (15/12/2026): thẻ Bài Google ở Điều hành có nút Duyệt & đăng lên Google."""
import json
from datetime import datetime, timezone

import httpx
import pytest

from app import clients, content, google_posts, ops_center, zalo_article
from app import google_business as gbp
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import ContentItem, GoogleBusinessConnection, Publication
from app.web_publish import encrypt, today_vn

PATH = "accounts/1/locations/9"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def connect(db, td):
    db.add(GoogleBusinessConnection(client_id=td.id, oauth_client_id="123-abc.apps.googleusercontent.com",
                                    oauth_secret_enc=encrypt("GOCSPX-abcdefghijklmnopqrstu"),
                                    refresh_token_enc=encrypt("r1"), account_name="accounts/1",
                                    location_name="locations/9", status="SAN_SANG"))
    db.commit()


def google_item(db, owner, td, body="Máy in báo hết mực? Thợ có mặt trong ngày. Bấm Gọi ngay để hẹn giờ.", url="",
                photo=True):
    i = content.create_item(db, owner, td.id, "Nạp mực tận nơi", channel="GOOGLE", planned_date=today_vn().isoformat())
    content.set_body(db, owner, i.id, pasted=body)
    i = db.get(ContentItem, i.id)
    i.ai_status = None
    i.target_url = url
    db.commit()
    if photo:
        _anh_kem(db, i)
    return i


def _anh_kem(db, item, color="red"):
    from PIL import Image

    from app import images
    from app.models import ContentImage
    rel = f"kh{item.client_id}/anh/gg-{item.id}-{color}.jpg"
    p = images.media_root() / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (400, 400), color).save(p)
    item.images.append(ContentImage(content_id=item.id, template="MEO", size="VUONG", headline="x", file=rel,
                                    created_by="t"))
    db.commit()


class FakeGoogle:
    def __init__(self, status=200):
        self.status, self.posts = status, []

    def __call__(self, req):
        if str(req.url).startswith(gbp.TOKEN_URL):
            return httpx.Response(200, json={"access_token": "a2"})
        assert req.method == "POST" and str(req.url) == f"{gbp.REVIEWS_API}/{PATH}/localPosts"
        self.posts.append(json.loads(req.content))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"code": self.status, "status": "INVALID_ARGUMENT",
                                                               "message": "phone number not allowed"}})
        return httpx.Response(200, json={"name": f"{PATH}/localPosts/77", "searchUrl": "https://local.google.com/p/77"})


def test_dang_qua_api_dung_noi_dung_mot_lan(db, owner, td):
    connect(db, td)
    i = google_item(db, owner, td)
    fake = FakeGoogle()
    http = httpx.Client(transport=httpx.MockTransport(fake))
    assert "Đã đăng" in google_posts.post(db, owner, i.id, http=http)
    assert fake.posts == [{"languageCode": "vi", "summary": i.body.strip(), "topicType": "STANDARD",
                           "callToAction": {"actionType": "CALL"},
                           "media": [{"mediaFormat": "PHOTO", "sourceUrl": zalo_article.cover_url(i)}]}]
    assert zalo_article.cover_url(i).startswith("https://")
    assert zalo_article.cover_path(db, i.id, zalo_article.cover_sig(i.id)) is not None  # Google tải được ảnh
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "PUBLISHED"
    pub = db.query(Publication).filter_by(content_id=i.id).one()
    assert pub.level == 1 and pub.ext_id == f"{PATH}/localPosts/77"[:60] and pub.url == "https://local.google.com/p/77"
    with pytest.raises(BusinessError):
        google_posts.post(db, owner, i.id, http=http)  # đã đăng: không đăng lần hai
    assert len(fake.posts) == 1


def test_co_link_thi_nut_tim_hieu_them(db, owner, td):
    connect(db, td)
    i = google_item(db, owner, td, url="https://thanhduc.vn/nap-muc")
    fake = FakeGoogle()
    google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(fake)))
    assert fake.posts[0]["callToAction"] == {"actionType": "LEARN_MORE", "url": "https://thanhduc.vn/nap-muc"}


def test_chua_ket_noi_cho_trong_gia_google_tu_choi(db, owner, td):
    i = google_item(db, owner, td)
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, i.id)
    assert e.value.code == "GBP_NOT_READY"
    connect(db, td)
    j = google_item(db, owner, td, body="Nạp mực. Giá: [điền giá] đ. Bấm Gọi ngay.")
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, j.id)
    assert e.value.code == "GBP_PRICE"
    fake = FakeGoogle(400)
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(fake)))
    assert e.value.code == "GBP_POST"
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "APPROVED"  # đã duyệt, chưa đăng: bấm lại được
    ok = FakeGoogle()
    google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(ok)))
    assert len(ok.posts) == 1


def test_the_dieu_hanh_hien_nut_khi_da_ket_noi(db, owner, td, browser):
    i = google_item(db, owner, td)
    [card] = [q for q in ops_center.queue(db, [td], datetime.now(timezone.utc)) if q.kind == "GOOGLE"]
    assert card.gbp_ready is False
    browser.login("tuan")
    assert "Duyệt &amp; đăng lên Google</button>" not in browser.get("/dieu-hanh").text
    connect(db, td)
    [card] = [q for q in ops_center.queue(db, [td], datetime.now(timezone.utc)) if q.kind == "GOOGLE"]
    assert card.gbp_ready is True and card.id == i.id
    assert "Duyệt &amp; đăng lên Google</button>" in browser.get("/dieu-hanh").text


@pytest.mark.parametrize("broken", ["timeout", 502])
def test_google_khong_ro_da_nhan_thi_khong_dang_lai(db, owner, td, broken):
    """Review #206 M1: Google có thể đã tạo bài dù app hết giờ chờ / Google 5xx. Không cho bấm đăng qua API lần hai."""
    connect(db, td)
    i = google_item(db, owner, td)
    calls = []

    def flaky(req):
        if str(req.url).startswith(gbp.TOKEN_URL):
            return httpx.Response(200, json={"access_token": "a2"})
        calls.append(req)
        if broken == "timeout":
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(502, json={"error": {"code": 502, "status": "UNAVAILABLE", "message": "m"}})
    http = httpx.Client(transport=httpx.MockTransport(flaky))
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, i.id, http=http)
    assert e.value.code == "GBP_UNSURE" and "Đã đăng lên Google" in e.value.message
    ok = FakeGoogle()
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(ok)))
    assert e.value.code == "GBP_UNSURE"
    assert len(calls) == 1 and ok.posts == []
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "APPROVED"
    content.mark_published(db, owner, i.id, "Đăng tay lên Google Business")  # anh kiểm Google rồi ghi tay: vẫn được
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "PUBLISHED"


def test_loi_lay_ma_dang_nhap_chua_gui_bai_thi_bam_lai_duoc(db, owner, td):
    connect(db, td)
    i = google_item(db, owner, td)

    def no_token(req):
        raise httpx.ConnectError("down")
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(no_token)))
    assert e.value.code == "GBP_POST"
    ok = FakeGoogle()
    google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(ok)))
    assert len(ok.posts) == 1


def test_nhan_vien_khong_duoc_dang_qua_api(db, owner, td, make_user):
    """Review #206 L1: server kiểm quyền duyệt, không chỉ ẩn nút."""
    connect(db, td)
    i = google_item(db, owner, td)
    content.approve_and_publish(db, owner, i.id, post_social=False, manual=True)
    ed = make_user("nhanvien", "editor")
    clients.assign_member(db, owner, td.id, ed.id, True)
    fake = FakeGoogle()
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, ed, i.id, http=httpx.Client(transport=httpx.MockTransport(fake)))
    assert e.value.code == "FORBIDDEN" and fake.posts == []


def test_bai_google_khong_co_anh_thi_chan(db, owner, td, browser):
    """Anh Tuấn 15/12/2026: bài Google đăng lên không có hình → bắt buộc có ảnh, chọn ở khung "Ảnh bài Google"."""
    connect(db, td)
    i = google_item(db, owner, td, photo=False)
    fake = FakeGoogle()
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(fake)))
    assert e.value.code == "NO_IMAGE" and fake.posts == []
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "DRAFT"  # chưa duyệt vì chặn trước
    browser.login("tuan")
    page = browser.get(f"/bai/{i.id}").text
    assert 'id="anh-bia"' in page and "Ảnh bài Google" in page and "Bài Google bắt buộc có ảnh" in page
    _anh_kem(db, db.get(ContentItem, i.id), "blue")
    google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(fake)))
    assert len(fake.posts) == 1 and fake.posts[0]["media"][0]["mediaFormat"] == "PHOTO"


def test_trang_bai_google_dang_va_sua_ngay_tai_trang(db, owner, td, browser, monkeypatch):
    """Anh Tuấn 24/12/2026: trang bài Google (đã duyệt) không có nút đăng, ô "Bản để chép" không gõ sửa được.
    Nay trang bài có nút Đăng lên Google ngay / Duyệt & đăng lên Google, và nút "Sửa bài" mở sẵn khung Sửa tay."""
    connect(db, td)
    i = google_item(db, owner, td, body="Nạp mực Ricoh. Giá: [điền giá] đ. Bấm Gọi ngay.")
    content.approve_and_publish(db, owner, i.id, post_social=False, manual=True)
    browser.login("tuan")
    page = browser.get(f"/bai/{i.id}").text
    assert "Sửa bài (đưa về nháp)" in page and "Ô này chỉ để chép" in page
    assert "Đăng lên Google ngay</button>" not in page and "chỗ trống [điền giá]" in page  # còn chỗ trống giá: chưa cho đăng
    # Bấm Sửa bài: về nháp, quay lại trang mở sẵn Sửa tay
    r = browser.post(f"/bai/{i.id}/ve-nhap", data={"csrf": browser.csrf(f"/bai/{i.id}"), "sau": "sua"},
                     follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith(f"/bai/{i.id}#sua-tay")
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "DRAFT"
    r = browser.post(f"/bai/{i.id}/noi-dung", data={"csrf": browser.csrf(f"/bai/{i.id}"), "title": i.title,
                                                    "body": "Nạp mực Ricoh. Giá: 350.000 đ. Bấm Gọi ngay."},
                     follow_redirects=False)
    assert r.status_code == 303
    page = browser.get(f"/bai/{i.id}").text
    assert "Duyệt &amp; đăng lên Google</button>" in page and f'action="/bai/{i.id}/duyet-dang"' not in page
    fake = FakeGoogle()
    real = google_posts.post
    monkeypatch.setattr(google_posts, "post", lambda s, u, item_id: real(
        s, u, item_id, http=httpx.Client(transport=httpx.MockTransport(fake))))
    r = browser.post(f"/bai/{i.id}/len-google", data={"csrf": browser.csrf(f"/bai/{i.id}")}, follow_redirects=False)
    assert r.status_code == 303, r.text
    assert len(fake.posts) == 1 and "350.000" in fake.posts[0]["summary"]
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "PUBLISHED"


def test_trang_bai_google_da_duyet_co_nut_dang_loi_hien_tai_trang(db, owner, td, browser, monkeypatch):
    connect(db, td)
    i = google_item(db, owner, td)
    content.approve_and_publish(db, owner, i.id, post_social=False, manual=True)
    browser.login("tuan")
    assert "Đăng lên Google ngay</button>" in browser.get(f"/bai/{i.id}").text
    fake = FakeGoogle(400)
    real = google_posts.post
    monkeypatch.setattr(google_posts, "post", lambda s, u, item_id: real(
        s, u, item_id, http=httpx.Client(transport=httpx.MockTransport(fake))))
    r = browser.post(f"/bai/{i.id}/len-google", data={"csrf": browser.csrf(f"/bai/{i.id}")}, follow_redirects=False)
    assert r.status_code == 400 and "Google chưa nhận bài" in r.text  # lỗi hiện ngay trên trang bài
    db.expire_all()
    assert db.get(ContentItem, i.id).status == "APPROVED"


def test_trang_bai_google_chua_noi_thi_chep_tay(db, owner, td, browser):
    i = google_item(db, owner, td)
    content.approve_and_publish(db, owner, i.id, post_social=False, manual=True)
    browser.login("tuan")
    page = browser.get(f"/bai/{i.id}").text
    assert "Đăng lên Google ngay</button>" not in page and "Nối Google Business" in page and "Đánh dấu đã đăng" in page
