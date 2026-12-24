"""Bài viết thường lên Zalo OA từ Lịch nội dung (việc #9, 15/12/2026): người duyệt bấm rồi mới đăng, không ghi giá,
create → verify → getdetail, danh sách bài OA (getslice), ẩn / hiện, soạn từ bài web, số oa_posts gửi ONE."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import content, one_work, zalo_article as zart
from app.config import get_settings
from app.errors import BusinessError
from app.models import Publication, WebItem, ZaloOaArticle
from app.web_publish import today_vn
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_facebook import _thu_vien
from tests.test_video_zalo import FakeZalo, _connect, _use

BAI = """TIÊU ĐỀ: Nạp mực tận nơi Bình Tân
MÔ TẢ: Thợ có mặt trong ngày, nạp mực tại văn phòng.
NỘI DUNG:
Máy in **mờ chữ**? Thợ Thành Đức có mặt trong ngày.

- Nạp mực tận nơi
- Kiểm tra máy miễn phí
"""
CO_GIA = BAI.replace("miễn phí", "chỉ 80.000đ")


class FakeOA(FakeZalo):
    """Thêm getslice, update và verify bài thường."""

    def __init__(self, art="ART7", medias=None, **kw):
        super().__init__(art=art, **kw)
        self.medias = medias if medias is not None else []
        self.created, self.updated, self.create_fail = [], [], 0

    def __call__(self, req):
        url = str(req.url)
        if url.startswith(zart.LIST_URL):
            self.calls.append((req.method, url, b"", {}))
            kind = req.url.params.get("type")
            off = int(req.url.params.get("offset"))
            rows = [m for m in self.medias if m.get("type", "normal") == kind][off:off + 50]
            return httpx.Response(200, json={"error": 0, "data": {"medias": rows, "total": len(rows)}})
        if url.startswith(zart.UPDATE_URL):
            self.updated.append(json.loads(req.content))
            return httpx.Response(200, json={"error": 0, "data": {"token": "UPD"}})
        if url.startswith(zart.vzl.CREATE_URL):
            if self.create_fail:
                return httpx.Response(200, json={"error": self.create_fail, "message": "invalid body"})
            self.created.append(json.loads(req.content))
        if url.startswith(zart.vzl.DETAIL_URL) and "id=ART5" in url:
            return httpx.Response(200, json={"error": 0, "data": {
                "id": "ART5", "type": "normal", "title": "Bài cũ", "author": "Mực in Thành Đức",
                "cover": {"cover_type": "photo", "photo_url": "https://x/a.jpg", "status": "show"},
                "description": "mô tả", "body": [{"type": "text", "content": "<p>chữ</p>"}], "status": "show",
                "comment": "show", "link_view": "https://zalo.me/oa/bai/ART5"}})
        return super().__call__(req)


@pytest.fixture
def oa(db, owner, noi_bo, monkeypatch):  # noqa: F811
    fake = _use(monkeypatch, FakeOA())
    _connect(db, owner, noi_bo.id)
    _thu_vien(db, noi_bo)  # ảnh Thư viện khớp tiêu đề: bài chưa có ảnh đăng kèm thì máy lấy làm ảnh bìa
    fake.calls.clear()
    return fake


def _draft(db, owner, client, body=BAI, planned=""):  # noqa: F811
    item = content.create_item(db, owner, client.id, "Nạp mực tận nơi Bình Tân", "ZALO", planned)
    item.target_url = "https://thanhduc.vn/nap-muc-binh-tan/"
    db.commit()
    return content.set_body(db, owner, item.id, pasted=body)


def test_nguoi_duyet_bam_thi_len_oa_ngay(db, owner, noi_bo, oa):  # noqa: F811
    item = _draft(db, owner, noi_bo)
    assert "lên Zalo OA ngay" in content.publish_when(item, True)
    item = content.approve_and_publish(db, owner, item.id, manual=True)
    assert item.status == "PUBLISHED"
    sent = oa.created[0]
    assert sent["type"] == "normal" and sent["title"] == "Nạp mực tận nơi Bình Tân" and sent["author"]
    assert sent["description"].startswith("Thợ có mặt") and sent["status"] == "show"
    assert sent["cover"]["cover_type"] == "photo" and "/cong-khai/zalo-bai-bia/" in sent["cover"]["photo_url"]
    html = sent["body"][0]["content"]
    assert "<b>mờ chữ</b>" in html or "<strong>mờ chữ</strong>" in html
    assert 'href="https://thanhduc.vn/nap-muc-binh-tan/"' in html
    pub = db.query(Publication).filter_by(content_id=item.id).one()
    assert pub.channel == "ZALO" and pub.status == "DA_DANG" and pub.level == 1 and pub.ext_id == "ART7"
    assert pub.url == "https://zalo.me/oa/bai/ART1"
    row = db.query(ZaloOaArticle).filter_by(zl_id="ART7").one()
    assert row.content_id == item.id and row.status == "show"
    # ảnh bìa công khai có chữ ký, ≤1 MB
    p = zart.cover_path(db, item.id, zart.cover_sig(item.id))
    assert p is not None and p.stat().st_size <= zart.COVER_MAX
    assert zart.cover_path(db, item.id, "sai") is None
    # bấm lại không đăng lần hai
    with pytest.raises(BusinessError):
        zart.publish(db, owner, item.id)
    assert len(oa.created) == 1


def test_may_duyet_thi_khong_len_oa(db, owner, noi_bo, oa):  # noqa: F811
    """Đội AI / chiến dịch gọi approve_and_publish không có manual: bài Đã duyệt nhưng không lên OA, lượt giờ cũng không."""
    item = _draft(db, owner, noi_bo)
    item = content.approve_and_publish(db, owner, item.id)
    assert item.status == "APPROVED" and not oa.created
    assert zart.run_due(db)["dang"] == 0 and not oa.created
    with pytest.raises(BusinessError) as e:
        zart.publish(db, owner, item.id)
    assert e.value.code == "NEED_HUMAN"
    assert zart.state(db, item)["nguoi"] is False
    # người duyệt bấm "Đăng lên Zalo OA ngay" thì là người duyệt đăng
    assert zart.publish_now(db, owner, item.id) == "Đã đăng bài lên Zalo OA."
    assert len(oa.created) == 1


def test_bai_co_gia_bi_chan_luc_duyet(db, owner, noi_bo, oa):  # noqa: F811
    item = _draft(db, owner, noi_bo, CO_GIA)
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, owner, item.id, manual=True)
    assert e.value.code == "ZL_BAD_POST" and "không ghi giá" in e.value.message
    db.rollback()
    assert content.get_item(db, owner, item.id).status == "DRAFT" and not oa.created


def test_ngay_sau_thi_cho_gio_dang_roi_luot_moi_gio_dang(db, owner, noi_bo, oa):  # noqa: F811
    later = today_vn() + timedelta(days=2)
    item = _draft(db, owner, noi_bo, planned=later.isoformat())
    item = content.approve_and_publish(db, owner, item.id, manual=True)
    assert item.status == "APPROVED" and not oa.created
    assert zart.state(db, item)["hen"].endswith(later.strftime("%d/%m"))
    assert zart.run_due(db)["dang"] == 0
    at = datetime(later.year, later.month, later.day, 13, 0, tzinfo=timezone.utc)  # 20:00 giờ VN, quá 19:30
    assert zart.run_due(db, now=at)["dang"] == 1
    assert content.get_item(db, owner, item.id).status == "PUBLISHED" and len(oa.created) == 1


def test_zalo_dang_xu_ly_thi_luot_sau_ghi_link(db, owner, noi_bo, oa):  # noqa: F811
    oa.art = ""  # Zalo chưa xử lý xong
    item = _draft(db, owner, noi_bo, planned=(today_vn() + timedelta(days=3)).isoformat())
    content.approve_and_publish(db, owner, item.id, manual=True)  # hẹn ngày sau; bấm Đăng ngay bỏ qua giờ hẹn
    msg = zart.publish_now(db, owner, item.id)
    assert "đang xử lý" in msg
    item = content.get_item(db, owner, item.id)
    assert item.status == "ON_WEB_DRAFT" and zart.state(db, item)["xu_ly"]
    oa.art = "ART9"
    assert zart.run_due(db)["buoc"] == 1
    item = content.get_item(db, owner, item.id)
    assert item.status == "PUBLISHED"
    assert db.query(Publication).filter_by(content_id=item.id, ext_id="ART9").count() == 1


def test_loi_zalo_thi_ghi_lich_su_va_luot_sau_thu_lai(db, owner, noi_bo, oa):  # noqa: F811
    oa.create_fail = -201
    item = _draft(db, owner, noi_bo)
    item = content.approve_and_publish(db, owner, item.id, manual=True)  # duyệt vẫn được, đăng lỗi
    assert item.status == "APPROVED"
    assert any(e.action == "Lỗi đăng Zalo OA" for e in item.events)
    st = zart.state(db, item)
    assert "Zalo từ chối" in st["loi"] and st["tries"] == 1
    oa.create_fail = 0
    assert zart.run_due(db)["dang"] == 1
    assert content.get_item(db, owner, item.id).status == "PUBLISHED"


def test_ban_thu_khong_dang(db, owner, noi_bo, oa, monkeypatch):  # noqa: F811
    item = _draft(db, owner, noi_bo)
    content.approve_and_publish(db, owner, item.id, post_social=False)
    zart.mark_human(db, owner, content.get_item(db, owner, item.id))
    db.commit()
    monkeypatch.setattr(type(get_settings()), "is_staging", property(lambda self: True))
    with pytest.raises(BusinessError) as e:
        zart.publish(db, owner, item.id)
    assert e.value.code == "ZL_STAGING" and not oa.created


def test_dong_bo_va_an_hien(db, owner, noi_bo, oa):  # noqa: F811
    oa.medias = [{"id": "ART5", "type": "normal", "title": "Bài cũ", "status": "show", "total_view": 12,
                  "total_share": 1, "create_date": 1765000000000, "link_view": "https://zalo.me/oa/bai/ART5",
                  "thumb": "https://x/t.jpg"},
                 {"id": "V1", "type": "video", "title": "Video nạp mực", "status": "hide", "total_view": 40}]
    assert "2 bài" in zart.sync_now(db, owner, noi_bo.id)
    rows = {r.zl_id: r for r in zart.articles(db, owner, noi_bo.id)}
    assert rows["ART5"].views == 12 and rows["ART5"].created_on.year == 2025 and rows["V1"].status == "hide"
    assert zart.last_sync(db, noi_bo.id) is not None
    assert "ẩn" in zart.set_visible(db, owner, noi_bo.id, rows["ART5"].id, False)
    up = oa.updated[-1]
    assert up["id"] == "ART5" and up["type"] == "normal" and up["status"] == "hide"
    assert up["title"] == "Bài cũ" and up["body"] and up["cover"]["photo_url"]
    assert db.get(ZaloOaArticle, rows["ART5"].id).status == "hide"
    # đọc lại lần nữa không nhân đôi
    zart.sync_now(db, owner, noi_bo.id)
    assert db.query(ZaloOaArticle).filter_by(client_id=noi_bo.id).count() == 2


def test_nhan_vien_khong_an_hien_duoc(db, owner, noi_bo, oa, make_user):  # noqa: F811
    oa.medias = [{"id": "ART5", "type": "normal", "title": "Bài cũ", "status": "show"}]
    zart.sync_now(db, owner, noi_bo.id)
    nv = make_user("nhanvien", "editor")
    from app.models import ClientMember
    db.add(ClientMember(client_id=noi_bo.id, user_id=nv.id))
    db.commit()
    row = zart.articles(db, owner, noi_bo.id)[0]
    with pytest.raises(BusinessError) as e:
        zart.set_visible(db, nv, noi_bo.id, row.id, False)
    assert e.value.status == 403 and not oa.updated


def test_soan_tu_bai_web(db, owner, noi_bo, oa):  # noqa: F811
    w = WebItem(client_id=noi_bo.id, kind="post", wp_id=77, title="Cách nạp mực Brother", link="https://thanhduc.vn/nap-muc-brother/",
                excerpt="Hướng dẫn nạp mực Brother tại nhà.", modified_at=datetime.now(timezone.utc))
    db.add(w)
    db.commit()
    assert [x.id for x in zart.web_sources(db, owner, noi_bo.id)] == [w.id]
    item = zart.draft_from_web(db, owner, noi_bo.id, w.id)
    assert item.channel == "ZALO" and item.ai_status == "QUEUED" and item.target_url == w.link
    assert "Không ghi giá" in item.request_note and w.link in item.request_note
    prompt = content.build_prompt(item)
    assert "Zalo OA" in prompt and "không ghi giá" in prompt
    assert zart.web_sources(db, owner, noi_bo.id) == []
    with pytest.raises(BusinessError):
        zart.draft_from_web(db, owner, noi_bo.id, w.id)


def test_one_nhan_oa_posts(db, owner, noi_bo, oa):  # noqa: F811
    item = _draft(db, owner, noi_bo)
    content.approve_and_publish(db, owner, item.id, manual=True)
    first = today_vn().replace(day=1)
    rows = one_work.results(db, noi_bo, [first])
    bai = next(r for r in rows if r["id"] == "BAI-DANG")
    assert bai["metrics"]["oa_posts"] == 1 and bai["metrics"]["posts_zalo"] == 1


def test_trang_bai_viet_oa_va_nut_tren_trang_bai(db, owner, noi_bo, oa, browser):  # noqa: F811
    oa.medias = [{"id": "ART5", "type": "normal", "title": "Bài cũ", "status": "show", "total_view": 3}]
    zart.sync_now(db, owner, noi_bo.id)
    item = _draft(db, owner, noi_bo, planned=(today_vn() + timedelta(days=3)).isoformat())
    content.approve_and_publish(db, owner, item.id, manual=True)  # hẹn ngày sau: chưa đăng
    browser.login("tuan")
    page = browser.get(f"/khach-hang/{noi_bo.id}/zalo-oa/bai-viet").text
    assert "Bài cũ" in page and "Đồng bộ từ OA" in page and "Bài viết OA" in page
    assert f"/bai/{item.id}/len-zalo" in browser.get(f"/bai/{item.id}").text
    r = browser.submit(f"/bai/{item.id}/len-zalo", {}, page=f"/bai/{item.id}")
    assert r.status_code == 303
    db.expire_all()
    assert content.get_item(db, owner, item.id).status == "PUBLISHED"
    r = browser.get(f"/cong-khai/zalo-bai-bia/{item.id}/{zart.cover_sig(item.id)}.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert browser.get(f"/cong-khai/zalo-bai-bia/{item.id}/sai.jpg").status_code == 404


@pytest.mark.parametrize("gia", ["1.200.000₫", "Giá 1.500.000", "chỉ 1tr5", "2,5 tr", "350.000 d", "300k",
                                 "Trọn gói 1.200.000 gồm VAT", "chỉ 1.500.000 giảm còn ít", "1.200.000 gửi tận nơi",
                                 "Giá thuê 350.000 tháng", "Phí nạp mực 80.000 lần đầu", "Phí 150.000 máy",
                                 "nạp mực 120.000 hộp", "350.000 mỗi lần"])
def test_cac_cach_viet_gia_deu_bi_chan(db, owner, noi_bo, gia):  # noqa: F811
    item = _draft(db, owner, noi_bo, BAI.replace("miễn phí", gia))
    assert "không ghi giá" in zart.problem(item)


@pytest.mark.parametrize("chu", ["cho Canon LBP2900, HP 107a, Brother 6030", "Báo giá mực HP 12A",
                                 "Nhận báo giá trong 5 phút", "giá tốt, nhanh 24/7", "hộp mực in được 1.000 trang",
                                 "công suất 20.000 trang/tháng", "máy in 3d", "nhắn OA để được báo giá 24/7",
                                 "Hơn 1.000 sản phẩm", "gọi 0909.123.456", "tổng đài 1900.1234"])
def test_khong_bat_nham_so_model(db, owner, noi_bo, chu):  # noqa: F811
    item = _draft(db, owner, noi_bo, BAI.replace("miễn phí", chu))
    assert zart.problem(item) == ""


def test_loi_may_chu_khi_tao_bai_thi_khong_tu_dang_lai(db, owner, noi_bo, oa):  # noqa: F811
    real = FakeOA.__call__

    def bad_gateway(self, req):
        if str(req.url).startswith(zart.vzl.CREATE_URL):
            return httpx.Response(502, text="Bad Gateway")
        return real(self, req)
    FakeOA.__call__ = bad_gateway
    try:
        item = _draft(db, owner, noi_bo)
        content.approve_and_publish(db, owner, item.id, manual=True)
    finally:
        FakeOA.__call__ = real
    item = content.get_item(db, owner, item.id)
    assert zart.state(db, item)["tries"] == zart.AUTO_TRIES
    assert zart.run_due(db)["dang"] == 0 and not oa.created


def test_loi_ghi_anh_bia_khong_ket_dang_lam(db, owner, noi_bo, oa, monkeypatch):  # noqa: F811
    item = _draft(db, owner, noi_bo)
    content.approve_and_publish(db, owner, item.id, post_social=False, manual=True)
    zart.mark_human(db, owner, content.get_item(db, owner, item.id))
    db.commit()

    def boom(*a, **k):
        raise OSError("đĩa đầy")
    monkeypatch.setattr(zart, "_small_jpeg", boom)
    with pytest.raises(BusinessError):
        zart.publish(db, owner, item.id)
    a = zart.action(db, content.get_item(db, owner, item.id))
    assert a.status == "LOI" and a.tries == 1
    monkeypatch.undo()
    _use(monkeypatch, oa)
    assert zart.run_due(db)["dang"] == 1


def test_qua_han_van_tra_ve_khi_mat_ket_noi(db, owner, noi_bo, oa):  # noqa: F811
    oa.art = ""
    item = _draft(db, owner, noi_bo)
    content.approve_and_publish(db, owner, item.id, manual=True)
    conn = zart.vzl.connection(db, noi_bo.id)
    conn.status = "LOI"
    db.commit()
    zart.run_due(db, now=datetime.now(timezone.utc) + timedelta(days=zart.WATCH_DAYS + 1))
    assert content.get_item(db, owner, item.id).status == "APPROVED"


def test_dang_xu_ly_thi_khong_ve_nhap_khong_ghi_tay(db, owner, noi_bo, oa):  # noqa: F811
    oa.art = ""
    item = _draft(db, owner, noi_bo)
    content.approve_and_publish(db, owner, item.id, manual=True)
    assert content.get_item(db, owner, item.id).status == "ON_WEB_DRAFT"
    for fn in (lambda: content.back_to_draft(db, owner, item.id), lambda: content.mark_published(db, owner, item.id)):
        with pytest.raises(BusinessError) as e:
            fn()
        assert e.value.code == "ZL_BUSY"
        db.rollback()


def test_loi_mang_sau_khi_gui_lenh_tao_thi_khong_tu_dang_lai(db, owner, noi_bo, oa):  # noqa: F811
    real = FakeOA.__call__

    def timeout(self, req):
        if str(req.url).startswith(zart.vzl.CREATE_URL):
            raise httpx.ReadTimeout("chậm", request=req)
        return real(self, req)
    FakeOA.__call__ = timeout
    try:
        item = _draft(db, owner, noi_bo)
        content.approve_and_publish(db, owner, item.id, manual=True)
    finally:
        FakeOA.__call__ = real
    item = content.get_item(db, owner, item.id)
    assert item.status == "APPROVED" and zart.state(db, item)["tries"] == zart.AUTO_TRIES
    assert zart.run_due(db)["dang"] == 0 and not oa.created
    assert any("Không tự đăng lại" in e.action for e in item.events)


def test_zalo_xu_ly_qua_lau_thi_tra_ve_da_duyet(db, owner, noi_bo, oa):  # noqa: F811
    oa.art = ""
    item = _draft(db, owner, noi_bo)
    content.approve_and_publish(db, owner, item.id, manual=True)
    zart.run_due(db, now=datetime.now(timezone.utc) + timedelta(days=zart.WATCH_DAYS + 1))
    item = content.get_item(db, owner, item.id)
    assert item.status == "APPROVED" and "quá" in zart.state(db, item)["loi"]


def test_dang_lam_bi_ngat_thi_bao_loi_khong_tu_dang_lai(db, owner, noi_bo, oa):  # noqa: F811
    from app import bundles
    from app.models import Action
    item = _draft(db, owner, noi_bo, planned=(today_vn() + timedelta(days=3)).isoformat())
    content.approve_and_publish(db, owner, item.id, manual=True)
    item = content.get_item(db, owner, item.id)
    b = bundles.current(db, item)
    bundles.start(db, item.client_id, zart.key(b), zart.KIND)  # máy chết giữa chừng: còn DANG_LAM
    a = db.query(Action).filter_by(business_key=zart.key(b)).one()
    a.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db.commit()
    zart.run_due(db)
    db.refresh(a)
    assert a.status == "LOI" and a.tries == zart.AUTO_TRIES and not oa.created


# ---------- Khung "Ảnh bìa Zalo" (anh Tuấn 15/12: "chọn ảnh bài đăng ở đâu?" → "làm thêm") ----------

def _anh_kem(db, item, color):
    from PIL import Image

    from app import images
    from app.models import ContentImage
    rel = f"kh{item.client_id}/anh/zl-{item.id}-{color}.jpg"
    p = images.media_root() / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (60, 60), color).save(p)
    im = ContentImage(content_id=item.id, template="MEO", size="VUONG", headline="x", file=rel, created_by="t")
    item.images.append(im)
    db.commit()
    return im


def _mau_bia(db, item):
    from PIL import Image
    return Image.open(zart.cover_path(db, item.id, zart.cover_sig(item.id))).convert("RGB").getpixel((5, 5))


def test_anh_bia_tu_chon_roi_nguoi_chon(db, owner, noi_bo, oa):  # noqa: F811
    from app import inline_images
    from app.models import MediaAsset
    item = _draft(db, owner, noi_bo)
    c = zart.cover_choice(db, item)
    assert c["kind"] == "file" and not c["chosen"] and c["note"].startswith("máy tự chọn") and c["preview"].startswith("/media/")
    a1 = _anh_kem(db, item, "red")
    a2 = _anh_kem(db, item, "blue")
    c = zart.cover_choice(db, item)
    assert (c["kind"], c["id"], c["chosen"]) == ("anh", a1.id, False)
    # chọn ảnh đăng kèm thứ hai
    inline_images.set_featured(db, owner, item.id, ref=f"anh:{a2.id}")
    c = zart.cover_choice(db, item)
    assert (c["kind"], c["id"], c["chosen"], c["preview"]) == ("anh", a2.id, True, f"/anh/{a2.id}")
    zart.make_cover(db, item)
    assert _mau_bia(db, item)[2] > 200  # xanh dương
    # chọn ảnh Thư viện thay ảnh đăng kèm
    asset = db.query(MediaAsset).filter_by(client_id=noi_bo.id).first()
    inline_images.set_featured(db, owner, item.id, asset_id=asset.id)
    c = zart.cover_choice(db, item)
    assert (c["kind"], c["id"], c["chosen"]) == ("thu-vien", asset.id, True)
    assert zart.make_cover(db, item) == c["note"]
    assert _mau_bia(db, item)[1] > 100  # xanh lá
    # để app tự chọn: về ảnh đăng kèm đầu tiên
    inline_images.set_featured(db, owner, item.id, ref="")
    assert zart.cover_choice(db, item)["id"] == a1.id


def test_anh_bia_nguoi_chon_duoc_dung_khi_dang(db, owner, noi_bo, oa):  # noqa: F811
    from app import inline_images
    item = _draft(db, owner, noi_bo)
    _anh_kem(db, item, "red")
    a2 = _anh_kem(db, item, "blue")
    inline_images.set_featured(db, owner, item.id, ref=f"anh:{a2.id}")
    item = content.approve_and_publish(db, owner, item.id, manual=True)
    assert item.status == "PUBLISHED" and len(oa.created) == 1
    assert _mau_bia(db, item)[2] > 200


def test_khung_anh_bia_tren_trang_bai(db, owner, noi_bo, oa, browser):  # noqa: F811
    from app.models import MediaAsset
    item = _draft(db, owner, noi_bo)
    a1 = _anh_kem(db, item, "red")
    a2 = _anh_kem(db, item, "blue")
    browser.login("tuan")
    page = browser.get(f"/bai/{item.id}").text
    assert 'id="anh-bia"' in page and "Ảnh bìa Zalo" in page and "App tự chọn (ảnh đăng kèm đầu tiên)" in page
    assert f'value="anh:{a2.id}"' in page and "Làm ảnh bìa" in page
    r = browser.submit(f"/bai/{item.id}/dai-dien", {"ref": f"anh:{a2.id}", "back": "anh-bia"}, page=f"/bai/{item.id}")
    assert r.status_code == 303 and r.headers["location"].endswith("#anh-bia")
    db.expire_all()
    page = browser.get(f"/bai/{item.id}").text
    assert "Anh/chị đã chọn ảnh đăng kèm." in page and "Để app tự chọn" in page
    asset = db.query(MediaAsset).filter_by(client_id=noi_bo.id).first()
    r = browser.submit(f"/bai/{item.id}/chen-anh", {"asset_id": str(asset.id), "action": "dai-dien", "back": "anh-bia"},
                       page=f"/bai/{item.id}")
    assert r.status_code == 303 and r.headers["location"].endswith("#anh-bia")
    db.expire_all()
    assert content.get_item(db, owner, item.id).featured_ref == f"thu-vien:{asset.id}"
    assert f"Anh/chị đã chọn ảnh Thư viện #{asset.id}." in browser.get(f"/bai/{item.id}").text
    # bấm Làm ảnh bìa mà chưa chọn ảnh: báo lỗi ngay trong khung
    r = browser.submit(f"/bai/{item.id}/chen-anh", {"action": "dai-dien", "back": "anh-bia"}, page=f"/bai/{item.id}")
    assert r.status_code == 400 and "Chọn một ảnh trong Thư viện" in r.text
    assert a1.id  # ảnh đầu vẫn còn


def test_mo_ta_co_bieu_tuong_van_trong_300_theo_cach_zalo_dem(db, owner, noi_bo, oa):  # noqa: F811
    """Bài 187 (15/12/2026): mô tả 300 ký tự có 🖨️ 📞 bị Zalo báo -201 vì Zalo đếm theo UTF-16."""
    from app import video_zalo as vzl
    cau = "🖨️ Máy in hết mực ngay lúc cần in tài liệu? Thợ Thành Đức có mặt trong ngày. 📞 Gọi để được tư vấn. "
    item = _draft(db, owner, noi_bo, BAI.replace("Máy in **mờ chữ**? Thợ Thành Đức có mặt trong ngày.", cau * 6))
    item.meta_description = ""
    d = zart.description_of(item)
    assert 1 <= vzl.zl_len(d) <= 300 and len(d) < 300
    assert d.endswith((".", "?", "!", "…"))
    item.title = "Chia sẻ: " + "📞 Nạp mực máy in tại nhà Bình Tân " * 8
    assert vzl.zl_len(zart.title_of(item)) <= 150
    assert vzl.fit("ngắn 📞", 300) == "ngắn 📞"
    assert vzl.zl_len(vzl.fit("a" * 400, 300)) <= 300
    item = content.approve_and_publish(db, owner, item.id, manual=True)
    sent = oa.created[0]
    assert vzl.zl_len(sent["description"]) <= 300 and vzl.zl_len(sent["title"]) <= 150


def test_one_bo_muc_da_duyet_hen_thi_khong_tu_len_oa(db, owner, noi_bo, oa, monkeypatch):  # noqa: F811
    """Review #228 M1 (24/12/2026): anh bấm Bỏ qua trên ONE sau khi bài OA đã duyệt hẹn ngày thì app phải dừng."""
    from tests.test_bai_ke_hoach_one import ONE_KEY, WEB, FakeOne
    from tests.test_bai_ke_hoach_one import _http as one_http
    monkeypatch.setattr(get_settings(), "one_feed_key", ONE_KEY)
    monkeypatch.setattr(get_settings(), "erp_client_code", noi_bo.code)
    day = today_vn() + timedelta(days=3)
    item = _draft(db, owner, noi_bo, planned=day.isoformat())
    content.approve_and_publish(db, owner, item.id, manual=True)
    item.one_plan_id = WEB["id"]
    db.commit()
    assert zart.human_ok(db, item) and item.status == "APPROVED"
    plan = WEB | {"channel": "zalo_oa", "planned_on": day.isoformat(), "status": "skipped", "app_ref": f"BAI-{item.id}"}
    one_work.run(db, owner, one_http(FakeOne([plan])), today_vn())
    db.expire_all()
    assert item.status == "DROPPED"
    late = datetime(day.year, day.month, day.day, 21, tzinfo=zart.facebook.VN)
    assert zart.run_due(db, now=late)["dang"] == 0 and not oa.created
