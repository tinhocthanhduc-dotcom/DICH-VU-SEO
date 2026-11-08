"""Alt ảnh chuẩn SEO: tên file / alt khi đưa ảnh lên web, máy trên Z2 tự quét ảnh trên web, viết alt và ghi lên web."""
import base64
import json
import re
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import alt_seo, content
from app.clients import ClientInput, create_client
from app.models import Client, ImageAlt, WebItem
from tests.test_anh import _jpeg

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
POST_HTML = ('<p>Mở đầu</p><!-- wp:image {"id":12} --><figure><img src="https://tiema.vn/up/IMG_1234-300x200.jpg"'
             ' alt="" class="wp-image-12"/></figure><img src="https://tiema.vn/up/khac.jpg" alt="">')


def test_ten_file_va_alt():
    assert alt_seo.slug("Nạp mực máy in Brother tại Bình Tân") == "nap-muc-may-in-brother-tai-binh-tan"
    assert alt_seo.seo_filename("Thợ thay trục từ!", 7, "png") == "tho-thay-truc-tu-7.png"
    assert alt_seo.seo_filename("", 7, fallback="Đổ mực") == "do-muc-7.jpg"
    assert len(alt_seo.slug("chữ " * 40)) <= alt_seo.MAX_SLUG
    assert alt_seo.clean_alt('Ảnh: "Thợ [nạp] mực".') == "Thợ nạp mực"
    assert len(alt_seo.clean_alt("rất dài " * 40)) <= alt_seo.MAX_ALT
    assert alt_seo.with_keyword("Thợ nạp mực tại nhà", "nạp mực Bình Tân") == "Thợ nạp mực tại nhà – nạp mực Bình Tân"
    assert alt_seo.with_keyword("Nạp mực Bình Tân giá tốt", "nap muc binh tan") == "Nạp mực Bình Tân giá tốt"


@pytest.mark.parametrize("alt,file,expect", [
    ("", "a.jpg", "THIEU"), ("IMG_1234", "IMG_1234.jpg", "TEN_FILE"), ("anh-1", "x.jpg", "TEN_FILE"),
    ("may-in-brother", "may-in-brother.jpg", "TEN_FILE"), ("hộp.jpg", "", "TEN_FILE"), ("Máy", "", "NGAN"),
    ("chữ " * 60, "", "DAI"), ("Máy in Brother HL-L2321D mặt trước", "IMG_1.jpg", ""),
])
def test_danh_gia_alt(alt, file, expect):
    assert alt_seo.problem_of(alt, file) == expect


def test_dat_alt_trong_noi_dung():
    new, old = alt_seo.set_inline_alt(POST_HTML, 12, "https://tiema.vn/up/IMG_1234.jpg", 'Thợ "nạp" mực',
                                      lambda a: not a)
    assert old == [""] and 'alt="Thợ &quot;nạp&quot; mực" class="wp-image-12"' in new
    assert new.endswith('<img src="https://tiema.vn/up/khac.jpg" alt="">')  # ảnh khác không đụng
    no_alt = '<img src="https://x.vn/up/IMG_1234.jpg">'
    assert alt_seo.set_inline_alt(no_alt, 99, "https://tiema.vn/up/IMG_1234.jpg", "Máy in", lambda a: True)[0] == \
        '<img alt="Máy in" src="https://x.vn/up/IMG_1234.jpg">'
    assert alt_seo.set_inline_alt(POST_HTML, 12, "", "x y", lambda a: a == "khác")[1] == []


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm A", status="ACTIVE", package="SEO_DIA_PHUONG",
                                             website="https://tiema.vn"))
    content.save_connection(db, owner, c.id, "https://tiema.vn", "admin", "abcd efgh ijkl")
    c.ai_writer = "CLAUDE"
    c.web_synced_at = datetime.now(timezone.utc)  # dữ liệu bài còn mới: không lấy lại
    db.add(WebItem(client_id=c.id, kind="post", wp_id=5, title="Nạp mực máy in tại Bình Tân", link="https://tiema.vn/a",
                   body_images=["https://tiema.vn/up/IMG_1234-300x200.jpg"]))
    db.add(WebItem(client_id=c.id, kind="product", wp_id=8, title="Hộp mực Brother TN-2385",
                   featured_image="https://tiema.vn/up/z123.jpg"))
    db.commit()
    return c


class FakeWeb:
    def __init__(self):
        self.log = []
        self.media = {
            11: {"id": 11, "source_url": "https://tiema.vn/up/dep.jpg", "alt_text": "Cửa hàng Tiệm A ở Bình Tân",
                 "title": {"rendered": "dep"}, "post": 0},
            12: {"id": 12, "source_url": "https://tiema.vn/up/IMG_1234.jpg", "alt_text": "",
                 "title": {"raw": "IMG_1234"}, "post": 5},
            13: {"id": 13, "source_url": "https://tiema.vn/up/z123.jpg", "alt_text": "z123",
                 "title": {"raw": "Hộp mực chính hãng"}, "post": 0},
            14: {"id": 14, "source_url": "http://tiema.vn/up/cu.jpg", "alt_text": "", "title": "", "post": 0},
        }
        self.post = POST_HTML

    def handler(self, req: httpx.Request):
        path = req.url.path
        if req.url.host == "tiema.vn" and path.startswith("/up/"):
            return httpx.Response(200, content=_jpeg(size=(1600, 1200)))
        if path.endswith("/wp/v2/media") and req.method == "GET":
            return httpx.Response(200, json=list(self.media.values()))
        if m := re.search(r"/wp/v2/media/(\d+)$", path):
            mid = int(m.group(1))
            if req.method == "GET":
                return httpx.Response(200, json=self.media[mid])
            sent = json.loads(req.content)
            self.log.append(("media", mid, sent))
            self.media[mid]["alt_text"] = sent["alt_text"]
            if "title" in sent:
                self.media[mid]["title"] = {"raw": sent["title"]}
            return httpx.Response(200, json={})
        if path.endswith("/wp/v2/posts/5"):
            if req.method == "GET":
                return httpx.Response(200, json={"content": {"raw": self.post}})
            self.post = json.loads(req.content)["content"]
            self.log.append(("post", 5))
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"message": "không có"})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def test_may_tu_quet_viet_alt_va_ghi_len_web(db, khach):
    web = FakeWeb()
    http = web.client()
    assert alt_seo.take(db, "codex", http=http) == []  # khách dùng Claude: máy Codex không nhận, cũng không quét
    jobs = alt_seo.take(db, "claude", http=http)
    rows = {r.wp_media_id: r for r in db.query(ImageAlt)}
    assert rows[11].status == "OK" and rows[12].problem == "THIEU" and rows[13].problem == "TEN_FILE"
    assert rows[12].used_in[0]["slot"] == "INLINE" and rows[13].used_in[0]["kind"] == "product"
    assert [j["id"] for j in jobs] == [rows[13].id, rows[12].id]  # ảnh đang dùng trước, mã mới trước
    j = jobs[1]
    assert j["loai"] == "ALT" and j["ten_file"] in j["lenh"] and "Nạp mực máy in tại Bình Tân" in j["lenh"]
    assert max(__import__("PIL.Image", fromlist=["Image"]).open(
        __import__("io").BytesIO(base64.b64decode(j["anh_base64"]))).size) == alt_seo.AI_SIDE

    out = alt_seo.submit(db, j["id"], '```json\n{"alt": "Thợ nạp mực máy in Brother tại Bình Tân"}\n```', http=http)
    assert out["ok"]
    assert ("media", 12, {"alt_text": "Thợ nạp mực máy in Brother tại Bình Tân",
                          "title": "Thợ nạp mực máy in Brother tại Bình Tân"}) in web.log
    assert 'alt="Thợ nạp mực máy in Brother tại Bình Tân" class="wp-image-12"' in web.post
    db.refresh(rows[12])
    assert rows[12].status == "DA_SUA" and rows[12].applied["old_alt"] == "" and rows[12].applied["inline"]

    # Alt hỏng: không ghi, đếm lần thử; quá MAX_TRIES thì thôi.
    for _ in range(alt_seo.MAX_TRIES):
        db.query(ImageAlt).filter_by(id=jobs[0]["id"]).update({"ai_status": "RUNNING"})
        db.commit()
        assert alt_seo.submit(db, jobs[0]["id"], '{"alt": "IMG_9"}', http=http)["ok"] is False
    db.refresh(rows[13])
    assert rows[13].ai_status == "FAILED" and rows[13].alt == "z123" and not any(x[1] == 13 for x in web.log)

    # Ngày hôm sau quét lại: ảnh đã sửa giữ nguyên, không giao lại.
    db.query(Client).update({"alt_scanned_at": datetime.now(timezone.utc) - timedelta(days=2)})
    db.commit()
    assert all(x["id"] != rows[12].id for x in alt_seo.take(db, "claude", http=http))
    db.refresh(rows[12])
    db.refresh(rows[14])
    assert rows[12].status == "DA_SUA"
    assert rows[14].ai_status is None and rows[14].ai_tries == 1  # ảnh http: không tải được, thử lại lần sau

    # Hoàn tác: trả alt cũ ở thư viện và trong bài, không tự sửa lại nữa.
    r = alt_seo.undo(db, rows[12].id, http=http)
    assert web.media[12]["alt_text"] == "" and web.media[12]["title"] == {"raw": "IMG_1234"}
    assert 'alt="" class="wp-image-12"' in web.post and r.status == "BO_QUA"
    db.query(Client).update({"alt_scanned_at": None})
    db.commit()
    alt_seo.take(db, "claude", http=http)
    db.refresh(r)
    assert r.status == "BO_QUA"


def test_khong_ghi_de_alt_vua_sua_tay(db, khach):
    web = FakeWeb()
    http = web.client()
    jobs = alt_seo.take(db, "claude", http=http)
    web.media[12]["alt_text"] = "Anh Tuấn tự sửa trên wp-admin"
    alt_seo.submit(db, next(j["id"] for j in jobs if "IMG_1234" in j["ten"]), '{"alt": "Thợ nạp mực tại nhà"}', http=http)
    assert web.media[12]["alt_text"] == "Anh Tuấn tự sửa trên wp-admin"
    assert db.query(ImageAlt).filter_by(wp_media_id=12).one().status == "OK"


def test_cong_may_ai(db, khach):
    from fastapi.testclient import TestClient

    from app.main import app
    api = TestClient(app)
    assert api.get("/ai/alt/viec?may=claude").status_code == 401
    assert api.get("/ai/alt/viec?may=abc", headers=KEY).status_code == 400
    assert api.post("/ai/alt/viec/999/tra-loi", headers=KEY, json={"tra_loi": "{}"}).status_code == 409


def test_dang_bai_ten_file_va_alt_theo_tu_khoa(db, owner, khach):
    from app import images, inline_images
    from app.models import ContentItem
    from tests.test_anh_trong_bai import AI_RESULT, _wp
    item = content.create_item(db, owner, khach.id, "Nạp mực Bình Tân", "WEB")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    images.create_images(db, owner, item.id, "MEO", ["NGANG"], "Ưu đãi tháng 11")
    a = __import__("app.studio", fromlist=["save_raw"]).save_raw(db, khach.id, "Tuấn", _jpeg(), "ảnh", "Thợ thay trục từ")
    a.kind, a.status = "GOC", "READY"
    db.commit()
    inline_images.insert(db, owner, item.id, a.id, alt="Thợ thay trục từ máy in Brother")
    item = db.get(ContentItem, item.id)
    item.status = "APPROVED"
    db.commit()
    log = []
    content.push_to_web(db, owner, item.id, http=_wp(log))
    names = [x[2] for x in log if x[0] == "upload"]
    assert any('filename="nap-muc-may-in-tai-binh-tan-a' in n for n in names)  # ảnh đại diện: theo tên bài
    assert any(f'filename="tho-thay-truc-tu-may-in-brother-{a.id}.jpg"' in n for n in names)
    alts = [x[1] for x in log if x[0] == "alt"]
    assert "Nạp mực máy in tại Bình Tân" in alts and "Ưu đãi tháng 11" not in alts


def test_script_z2_viec_alt(monkeypatch, tmp_path):
    from scripts import may_ai as w
    calls, seen = [], {}

    def fake_call(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return [{"id": 7, "loai": "ALT", "ten": "a", "lenh": "xem alt-7.jpg", "ten_file": "alt-7.jpg",
                     "anh_base64": base64.b64encode(_jpeg()).decode()}]
        return {}

    def fake_claude(lenh, thu_muc, anh=None):
        seen["anh"] = anh.exists() and anh.name
        return '{"alt": "Máy in Brother"}'
    monkeypatch.setattr(w, "call", fake_call)
    monkeypatch.setattr(w, "hoi_claude", fake_claude)
    monkeypatch.setattr(w, "HOME", tmp_path)
    assert w.viec_alt("claude") == 1
    assert calls[0] == ("GET", "/ai/alt/viec?may=claude", None) and seen["anh"] == "alt-7.jpg"
    assert ("POST", "/ai/alt/viec/7/tra-loi", {"tra_loi": '{"alt": "Máy in Brother"}'}) in calls
    assert not (tmp_path / ".dichvuseo-claude" / "alt-7.jpg").exists()
