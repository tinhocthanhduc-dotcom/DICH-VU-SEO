"""Đợt A API kênh: nối Facebook Page, bài Facebook đã duyệt bấm một nút lên Page, đọc số tương tác về."""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from PIL import Image

from app import content, facebook, images
from app.config import get_settings
from app.errors import BusinessError
from app.models import ContentImage, FacebookConnection, Publication
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401

APP_ID = "1724004382257742"
SECRET = "a" * 32
POST = """TIÊU ĐỀ: Nạp mực tận nơi Bình Tân
NỘI DUNG:
Máy in **mờ chữ**? Thợ Thành Đức có mặt trong ngày.
"""


def _fb(log, pages=None, fail=None):
    pages = pages if pages is not None else [{"id": "111", "name": "Thành Đức", "access_token": "PAGE_TOKEN",
                                               "tasks": ["CREATE_CONTENT", "MANAGE"]}]

    def handler(req: httpx.Request):
        path = req.url.path.split("/", 2)[2] if req.url.path.count("/") >= 2 else req.url.path
        body = req.content.decode("utf-8", "ignore") if req.method == "POST" else ""
        log.append((req.method, path, dict(req.url.params), body))
        if fail and fail(req.method, path):
            return httpx.Response(400, json={"error": {"message": "Error validating access token", "code": 190}})
        if path == "oauth/access_token":
            tok = "LONG" if req.url.params.get("grant_type") == "fb_exchange_token" else "SHORT"
            return httpx.Response(200, json={"access_token": tok})
        if path == "me/accounts":
            return httpx.Response(200, json={"data": pages})
        if path == "111/photos":
            return httpx.Response(200, json={"id": f"ph{len(log)}"})
        if path == "111/feed":
            return httpx.Response(200, json={"id": "111_999"})
        if path == "111_999" and "permalink_url" in req.url.params.get("fields", ""):
            return httpx.Response(200, json={"permalink_url": "https://www.facebook.com/thanhduc/posts/999"})
        if path == "111_999":
            return httpx.Response(200, json={"shares": {"count": 2}, "reactions": {"summary": {"total_count": 15}},
                                             "comments": {"summary": {"total_count": 3}}})
        if path == "111_999/insights":
            v = 420 if req.url.params["metric"] == "post_impressions_unique" else None
            if v is None:
                return httpx.Response(400, json={"error": {"message": "metric deprecated", "code": 100}})
            return httpx.Response(200, json={"data": [{"values": [{"value": v}]}]})
        return httpx.Response(404, json={"error": {"message": "unknown", "code": 803}})
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def connected(db, owner, noi_bo):  # noqa: F811
    facebook.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    url = facebook.login_url(db, owner, noi_bo.id)
    state = parse_qs(urlparse(url).query)["state"][0]
    facebook.finish_login(db, owner, state, "CODE", http=_fb([]))
    _thu_vien(db, noi_bo)
    return facebook.connection(db, noi_bo.id)


def _thu_vien(db, client):
    """Ảnh Thư viện khớp tiêu đề bài mẫu: bài Facebook chưa có ảnh đăng kèm thì máy lấy ảnh này (22/11/2026)."""
    from app.models import MediaAsset
    rel = f"kh{client.id}/goc/nap-muc-binh-tan.jpg"
    path = images.media_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 40), "green").save(path)
    db.add(MediaAsset(client_id=client.id, kind="GOC", file=rel, headline="Nạp mực tận nơi Bình Tân", status="READY",
                      tags=["Nạp mực"]))
    db.commit()


def _approved(db, owner, client):  # noqa: F811
    item = content.create_item(db, owner, client.id, "Nạp mực tận nơi Bình Tân", "FACEBOOK", "")
    content.set_body(db, owner, item.id, pasted=POST)
    return content.approve_and_publish(db, owner, item.id, post_social=False)


def test_luu_app_va_link_dang_nhap(db, owner, noi_bo):  # noqa: F811
    with pytest.raises(BusinessError):
        facebook.save_app(db, owner, noi_bo.id, "abc", SECRET)
    conn = facebook.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    assert SECRET not in conn.app_secret_enc and facebook.decrypt(conn.app_secret_enc) == SECRET
    q = parse_qs(urlparse(facebook.login_url(db, owner, noi_bo.id)).query)
    assert q["client_id"] == [APP_ID] and "pages_manage_posts" in q["scope"][0]
    assert q["redirect_uri"] == ["https://marketing.quanlythanhduc.com/ket-noi/facebook/callback"]


def test_dang_nhap_mot_page_thi_chon_luon(db, owner, noi_bo, connected):  # noqa: F811
    assert facebook.ready(connected) and connected.page_name == "Thành Đức"
    assert facebook.decrypt(connected.page_token_enc) == "PAGE_TOKEN"
    assert connected.oauth_state == ""  # link trả về chỉ dùng một lần


def test_state_sai_bi_chan(db, owner, noi_bo):  # noqa: F811
    facebook.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    facebook.login_url(db, owner, noi_bo.id)
    with pytest.raises(BusinessError) as e:
        facebook.finish_login(db, owner, f"{noi_bo.id}.gia-mao", "CODE", http=_fb([]))
    assert e.value.code == "BAD_STATE"


def test_nhieu_page_thi_chon(db, owner, noi_bo):  # noqa: F811
    pages = [{"id": "111", "name": "Thành Đức", "access_token": "T1", "tasks": ["CREATE_CONTENT"]},
             {"id": "222", "name": "Page khác", "access_token": "T2", "tasks": ["ANALYZE"]}]
    facebook.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    state = parse_qs(urlparse(facebook.login_url(db, owner, noi_bo.id)).query)["state"][0]
    conn = facebook.finish_login(db, owner, state, "CODE", http=_fb([], pages))
    assert not facebook.ready(conn)
    with pytest.raises(BusinessError) as e:
        facebook.choose_page(db, owner, noi_bo.id, "222", http=_fb([], pages))
    assert e.value.code == "NO_PAGE_ROLE"
    assert facebook.choose_page(db, owner, noi_bo.id, "111", http=_fb([], pages)).page_id == "111"


def test_dang_bai_da_duyet_len_page(db, owner, noi_bo, connected):  # noqa: F811
    item = _approved(db, owner, noi_bo)
    assert item.status == "APPROVED"
    log = []
    item = facebook.publish(db, owner, item.id, http=_fb(log))
    assert item.status == "PUBLISHED"
    feed = [x for x in log if x[1] == "111/feed"][0]
    assert "PAGE_TOKEN" in feed[3] and "**" not in feed[3]  # chữ thuần, không còn dấu Markdown
    pub = db.query(Publication).filter_by(content_id=item.id).one()
    assert pub.level == 1 and pub.ext_id == "111_999" and pub.url.endswith("/posts/999")
    with pytest.raises(BusinessError):  # bấm lại không đăng lần hai
        facebook.publish(db, owner, item.id, http=_fb(log))
    assert len([x for x in log if x[1] == "111/feed"]) == 1


def test_dang_kem_anh(db, owner, noi_bo, connected):  # noqa: F811
    item = content.create_item(db, owner, noi_bo.id, "Có ảnh", "FACEBOOK", "")
    content.set_body(db, owner, item.id, pasted=POST)
    rel = f"kh{noi_bo.id}/test/fb.jpg"
    path = images.media_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 40), "red").save(path)
    db.add(ContentImage(content_id=item.id, template="T", size="VUONG", headline="Ảnh", file=rel))
    db.commit()
    content.approve_and_publish(db, owner, item.id, post_social=False)
    log = []
    facebook.publish(db, owner, item.id, http=_fb(log))
    assert [x[1] for x in log][:2] == ["111/photos", "111/feed"]
    assert "attached_media" in [x for x in log if x[1] == "111/feed"][0][3]


def test_chua_duyet_hoac_sua_sau_duyet_thi_khong_dang(db, owner, noi_bo, connected):  # noqa: F811
    item = content.create_item(db, owner, noi_bo.id, "Nháp", "FACEBOOK", "")
    content.set_body(db, owner, item.id, pasted=POST)
    with pytest.raises(BusinessError) as e:
        facebook.publish(db, owner, item.id, http=_fb([]))
    assert e.value.code == "BAD_STEP"
    item = content.approve_and_publish(db, owner, item.id, post_social=False)
    item.title = "Đổi tiêu đề sau khi duyệt"
    db.commit()
    with pytest.raises(BusinessError) as e:
        facebook.publish(db, owner, item.id, http=_fb([]))
    assert e.value.code == "BUNDLE_CHANGED"


def test_ban_thu_khong_dang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    item = _approved(db, owner, noi_bo)
    monkeypatch.setenv("SEO_ENV", "staging")
    get_settings.cache_clear()
    try:
        log = []
        with pytest.raises(BusinessError):
            facebook.publish(db, owner, item.id, http=_fb(log))
        assert not [x for x in log if x[0] == "POST"]
    finally:
        monkeypatch.delenv("SEO_ENV")
        get_settings.cache_clear()
    assert content.get_item(db, owner, item.id).status == "APPROVED"


def test_ma_het_han_ghi_loi_ket_noi(db, owner, noi_bo, connected):  # noqa: F811
    item = _approved(db, owner, noi_bo)
    with pytest.raises(BusinessError):
        facebook.publish(db, owner, item.id, http=_fb([], fail=lambda m, p: p == "111/feed"))
    db.expire_all()
    assert "Kết nối lại" in db.get(FacebookConnection, noi_bo.id).error
    assert content.get_item(db, owner, item.id).events[0].action == facebook.PUBLISH_FAILED
    facebook.publish(db, owner, item.id, http=_fb([]))  # lỗi thì cho bấm lại


def test_doc_so_tuong_tac(db, owner, noi_bo, connected):  # noqa: F811
    item = _approved(db, owner, noi_bo)
    facebook.publish(db, owner, item.id, http=_fb([]))
    assert facebook.refresh_due(db, http=_fb([])) == 1
    pub = db.query(Publication).filter_by(content_id=item.id).one()
    assert pub.metrics == {"reactions": 15, "comments": 3, "shares": 2, "reach": 420}
    assert facebook.refresh_due(db, http=_fb([])) == 0  # chưa tới hạn đọc lại
    later = datetime.now(timezone.utc) + timedelta(hours=21)
    assert facebook.refresh_due(db, http=_fb([]), now=later) == 1


def test_trang_facebook_va_nut_dang(db, owner, noi_bo, connected, browser):  # noqa: F811
    item = _approved(db, owner, noi_bo)
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/facebook").text
    assert "Đã nối Page" in page and "/ket-noi/facebook/callback" in page and SECRET not in page
    assert f"/bai/{item.id}/len-facebook" in browser.get(f"/bai/{item.id}").text
    r = browser.get(f"/ket-noi/facebook/callback?state={noi_bo.id}.sai&code=x", follow_redirects=False)
    assert r.status_code == 303 and "loi=" in r.headers["location"]


def test_page_trong_doanh_nghiep_va_khong_co_page(db, owner, noi_bo, browser):  # noqa: F811
    facebook.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    state = parse_qs(urlparse(facebook.login_url(db, owner, noi_bo.id)).query)["state"][0]
    biz_page = {"id": "111", "name": "Thành Đức", "access_token": "BIZ_TOKEN", "tasks": ["CREATE_CONTENT"]}

    def handler(req: httpx.Request):
        path = req.url.path.split("/", 2)[2]
        if path == "oauth/access_token":
            return httpx.Response(200, json={"access_token": "LONG"})
        if path == "me/accounts":
            return httpx.Response(200, json={"data": []})
        if path == "me/businesses":
            return httpx.Response(200, json={"data": [{"id": "900", "name": "Thành Đức"}]})
        if path == "900/owned_pages":
            return httpx.Response(200, json={"data": [biz_page]})
        return httpx.Response(200, json={"data": []})
    conn = facebook.finish_login(db, owner, state, "CODE", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert conn.page_id == "111" and facebook.decrypt(conn.page_token_enc) == "BIZ_TOKEN"
    # Không thấy Page nào: trang báo rõ cách xử lý
    facebook.disconnect(db, owner, noi_bo.id)
    conn = facebook.connection(db, noi_bo.id)
    conn.user_token_enc = facebook.encrypt("LONG")
    db.commit()
    import app.facebook as fbmod
    orig = fbmod.Graph.__init__
    fbmod.Graph.__init__ = lambda self, http=None: orig(self, _fb([], pages=[]))
    try:
        browser.login("tuan")
        page = browser.get(f"/khach-hang/{noi_bo.id}/facebook").text
    finally:
        fbmod.Graph.__init__ = orig
    assert "không cho app thấy Page nào" in page


def test_duyet_xong_tu_len_facebook(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    # Không có ngày đăng: bấm Duyệt và đăng là lên Page luôn
    item = content.create_item(db, owner, noi_bo.id, "Bài hôm nay", "FACEBOOK", "")
    content.set_body(db, owner, item.id, pasted=POST)
    assert "lên Facebook ngay" in content.publish_when(item, True)
    item = content.approve_and_publish(db, owner, item.id)
    assert item.status == "PUBLISHED" and [x for x in log if x[1] == "111/feed"]


def test_ngay_sau_thi_hen_1930_roi_tu_chuyen_da_dang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    from app.web_publish import today_vn
    log = []
    real = facebook.Graph
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    day = today_vn() + timedelta(days=2)
    item = content.create_item(db, owner, noi_bo.id, "Bài hẹn", "FACEBOOK", day.isoformat())
    content.set_body(db, owner, item.id, pasted=POST)
    assert "19:30" in content.publish_when(item, True)
    item = content.approve_and_publish(db, owner, item.id)
    assert item.status == "ON_WEB_DRAFT"
    feed = [x for x in log if x[1] == "111/feed"][0][3]
    want = int(datetime(day.year, day.month, day.day, 19, 30, tzinfo=facebook.VN).timestamp())
    assert f"scheduled_publish_time={want}" in feed and "published=false" in feed
    pub = db.query(Publication).filter_by(content_id=item.id).one()
    assert pub.status == "LEN_LICH"
    # Facebook đã đăng theo giờ hẹn: lượt mỗi giờ chuyển Đã đăng

    def published(req: httpx.Request):
        return httpx.Response(200, json={"is_published": True, "permalink_url": "https://www.facebook.com/p/1"})
    monkeypatch.setattr(facebook, "Graph", lambda http=None: real(httpx.Client(transport=httpx.MockTransport(published))))
    assert facebook.run_due(db)["da_len"] == 1
    db.expire_all()
    assert content.get_item(db, owner, item.id).status == "PUBLISHED"
    assert db.query(Publication).filter_by(content_id=item.id).one().status == "DA_DANG"


def test_luot_moi_gio_hen_bai_da_duyet_truoc_khi_noi_page(db, owner, noi_bo, monkeypatch):  # noqa: F811
    from app.web_publish import today_vn
    item = content.create_item(db, owner, noi_bo.id, "Duyệt trước", "FACEBOOK", (today_vn() + timedelta(days=1)).isoformat())
    content.set_body(db, owner, item.id, pasted=POST)
    item = content.approve_and_publish(db, owner, item.id)  # chưa nối Page: chỉ Đã duyệt
    assert item.status == "APPROVED"
    facebook.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    state = parse_qs(urlparse(facebook.login_url(db, owner, noi_bo.id)).query)["state"][0]
    facebook.finish_login(db, owner, state, "CODE", http=_fb([]))
    log = []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    assert facebook.run_due(db)["hen"] == 0   # chưa có ảnh nào: không đăng chữ trơn, chờ thêm ảnh
    _thu_vien(db, noi_bo)
    assert facebook.run_due(db)["hen"] == 1
    db.expire_all()
    assert content.get_item(db, owner, item.id).status == "ON_WEB_DRAFT"
    assert facebook.run_due(db)["hen"] == 0  # không hẹn lần hai


def test_may_tu_duyet_khong_tu_len_facebook(db, owner, noi_bo, connected):  # noqa: F811
    item = content.create_item(db, owner, noi_bo.id, "Máy duyệt", "FACEBOOK", "")
    content.set_body(db, owner, item.id, pasted=POST)
    assert content.approve_and_publish(db, owner, item.id, post_social=False).status == "APPROVED"
