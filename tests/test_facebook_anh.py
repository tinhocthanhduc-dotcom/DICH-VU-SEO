"""Bài Facebook luôn kèm ảnh (anh Tuấn 22/11/2026: 11 bài "Tạo ý tưởng" lên Page chữ trơn).

Bài chưa có ảnh đăng kèm: máy lấy ảnh hợp (ảnh bài web dẫn tới, ảnh bài web cùng từ khóa, ảnh Thư viện khớp tiêu đề);
không có ảnh nào thì chặn duyệt, không đăng chữ trơn.
"""
import pytest
from PIL import Image

from app import content, facebook, images, team, team_base
from app.errors import BusinessError
from app.models import ContentItem, MediaAsset, WebItem
from tests.test_duyet_va_dang import noi_bo, owner  # noqa: F401
from tests.test_facebook import APP_ID, POST, SECRET, _fb


@pytest.fixture
def connected(db, owner, noi_bo):  # noqa: F811
    """Page đã nối, Thư viện trống (khác fixture bên test_facebook có sẵn ảnh Thư viện)."""
    from urllib.parse import parse_qs, urlparse
    facebook.save_app(db, owner, noi_bo.id, APP_ID, SECRET)
    state = parse_qs(urlparse(facebook.login_url(db, owner, noi_bo.id)).query)["state"][0]
    facebook.finish_login(db, owner, state, "CODE", http=_fb([]))
    return facebook.connection(db, noi_bo.id)


def _draft(db, owner, client, title, **kw):  # noqa: F811
    item = content.create_item(db, owner, client.id, title, "FACEBOOK", "")
    content.set_body(db, owner, item.id, pasted=POST)
    for k, v in kw.items():
        setattr(item, k, v)
    db.commit()
    return item


def _asset(db, client, tags, kind="GOC"):
    rel = f"kh{client.id}/goc/thu-vien-{len(tags)}.jpg"
    path = images.media_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 40), "blue").save(path)
    a = MediaAsset(client_id=client.id, kind=kind, file=rel, headline="", description="", tags=tags, status="READY")
    db.add(a)
    db.commit()
    return a


def test_khong_co_anh_nao_thi_chan_duyet_khong_dang_chu_tron(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    item = _draft(db, owner, noi_bo, "Bơm mực máy in quận 3")
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, owner, item.id)
    assert e.value.code == "NO_IMAGE"
    db.expire_all()
    assert db.get(ContentItem, item.id).status == "DRAFT"   # vẫn ở nháp, chưa duyệt
    assert not [x for x in log if x[1] == "111/feed"]


def test_lay_anh_thu_vien_khop_tieu_de(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân"])
    item = _draft(db, owner, noi_bo, "Bơm mực máy in quận 3")
    item = content.approve_and_publish(db, owner, item.id)
    assert item.status == "PUBLISHED"
    assert [x[1] for x in log][:2] == ["111/photos", "111/feed"]
    assert "attached_media" in [x for x in log if x[1] == "111/feed"][0][3]
    assert any("máy tự lấy ảnh" in ev.action for ev in item.events)
    assert not item.images   # không đổi bộ đã duyệt


def test_bai_chia_se_lay_anh_dai_dien_bai_web(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log, fetched = [], []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))

    class WP:
        def fetch_image(self, url):
            fetched.append(url)
            return b"\xff\xd8anh"
    monkeypatch.setattr(content, "wordpress_for", lambda session, cid, http=None: WP())
    db.add(WebItem(client_id=noi_bo.id, kind="post", wp_id=77, title="Mực in Epson L360", link="https://thanhduc.vn/muc-in-epson-l360/",
                   featured_image="https://thanhduc.vn/wp-content/uploads/l360.jpg"))
    db.commit()
    item = _draft(db, owner, noi_bo, "Chia sẻ: Epson L360 in sọc", target_url="https://thanhduc.vn/muc-in-epson-l360")
    assert facebook.photo_source(db, item)[0] == "url"
    content.approve_and_publish(db, owner, item.id)
    assert fetched == ["https://thanhduc.vn/wp-content/uploads/l360.jpg"]
    assert [x[1] for x in log][:2] == ["111/photos", "111/feed"]


def test_anh_khong_dang_thi_khong_chon(db, owner, noi_bo, connected):  # noqa: F811
    from app.media_tagging import NO_POST
    _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân", NO_POST])
    item = _draft(db, owner, noi_bo, "Bơm mực máy in quận 3")
    assert facebook.photo_source(db, item) is None and not facebook.has_photo(db, item)


def test_doi_ai_ghi_chua_co_anh(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    from app.models import TeamTask
    monkeypatch.setattr(team_base, "auto", lambda client: {"tu_dang": 1, "tu_dang_mxh": 1})
    item = _draft(db, owner, noi_bo, "Bơm mực máy in quận 3")
    t = TeamTask(client_id=noi_bo.id, kind="BAI_MXH", ref=f"content:{item.id}", title=item.title)
    assert team.block_reason(db, t, item, noi_bo) == "chưa có ảnh"
    _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân"])
    assert team.block_reason(db, t, item, noi_bo) == ""


def test_dang_lai_kem_anh_bai_da_len_chu_tron(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    from app.models import Publication
    item = _draft(db, owner, noi_bo, "Nạp mực tận nơi Bình Tân")
    # Bài lên Page chữ trơn trước bản sửa (giả lập: có ảnh lúc đăng rồi gỡ ảnh khỏi bài)
    a = _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân"])
    log = []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    item = content.approve_and_publish(db, owner, item.id)
    assert item.status == "PUBLISHED" and facebook.needs_repost(db, item)
    log.clear()
    item = facebook.repost_with_photo(db, owner, item.id)
    assert [x[0] for x in log][:1] == ["DELETE"] and log[0][1] == "111_999"
    assert [x[1] for x in log if x[0] == "POST"][:2] == ["111/photos", "111/feed"]
    assert item.status == "PUBLISHED"
    pubs = db.query(Publication).filter_by(content_id=item.id).all()
    assert sorted(p.status for p in pubs) == ["DA_DANG", "DA_GO"]


def test_khong_lay_anh_thanh_pham_co_chu_bai_khac(db, owner, noi_bo, connected):  # noqa: F811
    """22/11: bài Nạp mực Quận 7 suýt lấy ảnh thành phẩm in chữ "Nạp mực QUẬN 10". Chỉ lấy ảnh gốc."""
    _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân"], kind="ANH")
    item = _draft(db, owner, noi_bo, "Nạp mực tận nơi Bình Tân")
    assert facebook.photo_source(db, item) is None


def test_dang_lai_nho_codex_ve_anh_xong_tu_hen_dang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    """Anh Tuấn 22/11: ảnh không hợp thì kêu Codex tạo ảnh. Xóa bài cũ, Codex vẽ, vẽ xong tự duyệt + hẹn đăng."""
    import base64
    import io
    from datetime import timedelta
    from app import image_jobs
    from app.models import ImageJob, Publication
    from app.web_publish import today_vn
    a = _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân"])
    log = []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    item = content.approve_and_publish(db, owner, _draft(db, owner, noi_bo, "x").id)
    assert item.status == "PUBLISHED"
    a.tags = ["Nạp mực", "tận nơi", "Bình Tân", "Không đăng: sai quận"]
    db.commit()
    log.clear()
    day = today_vn() + timedelta(days=3)
    item = facebook.repost_with_photo(db, owner, item.id, planned_date=day, draw=True)
    assert item.status == "DRAFT" and [x[0] for x in log] == ["DELETE"]
    job = db.query(ImageJob).filter_by(content_id=item.id).one()
    assert job.note == facebook.REDRAW_NOTE and job.sizes == ["VUONG"]
    job.status = "RUNNING"
    db.commit()
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, "PNG")
    image_jobs.submit(db, job.id, base64.b64encode(buf.getvalue()).decode())
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert item.images and item.status == "ON_WEB_DRAFT"       # tự duyệt, hẹn Facebook đăng ngày đã chọn
    feed = [x for x in log if x[1] == "111/feed"][-1][3]
    assert "scheduled_publish_time" in feed and "attached_media" in feed
    assert sorted(p.status for p in db.query(Publication).filter_by(content_id=item.id)) == ["DA_GO", "LEN_LICH"]
