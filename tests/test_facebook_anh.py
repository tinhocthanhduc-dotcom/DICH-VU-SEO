"""Bài Facebook luôn kèm ảnh (anh Tuấn 22/11/2026: 11 bài "Tạo ý tưởng" lên Page chữ trơn).

Bài chưa có ảnh đăng kèm: máy lấy ảnh hợp (ảnh bài web dẫn tới, ảnh bài web cùng từ khóa, ảnh Thư viện khớp tiêu đề);
không có ảnh nào thì chặn duyệt, không đăng chữ trơn.
"""
import pytest
from PIL import Image

from app import content, facebook, images, team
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
    monkeypatch.setattr(team, "auto", lambda client: {"tu_dang": 1, "tu_dang_mxh": 1})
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
    a.tags = []
    db.commit()
    with pytest.raises(BusinessError) as e:   # không có ảnh: báo trước, không xóa bài cũ
        facebook.repost_with_photo(db, owner, item.id)
    assert e.value.code == "NO_IMAGE" and not [x for x in log if x[0] == "DELETE"]
    a.tags = ["Nạp mực", "tận nơi", "Bình Tân"]
    db.commit()
    log.clear()
    item = facebook.repost_with_photo(db, owner, item.id)
    assert [x[0] for x in log][:1] == ["DELETE"] and log[0][1] == "111_999"
    assert [x[1] for x in log if x[0] == "POST"][:2] == ["111/photos", "111/feed"]
    assert item.status == "PUBLISHED"
    pubs = db.query(Publication).filter_by(content_id=item.id).all()
    assert sorted(p.status for p in pubs) == ["DA_DANG", "DA_GO"]
