"""Quy tắc chung 15/12/2026 (anh Tuấn): mọi bài đăng mọi kênh phải có ảnh minh họa sát nội dung; app tự tìm ảnh hợp,
không có ảnh phù hợp thì nhờ vẽ, vẽ xong tự đăng tiếp."""
import base64
import io

import httpx
import pytest
from PIL import Image

from app import content, facebook, google_posts, image_jobs, post_image
from app.errors import BusinessError
from app.models import ContentItem, ImageJob
from tests.test_bai_google_api import connect as gbp_connect, google_item, FakeGoogle
from tests.test_bai_google_api import owner, td  # noqa: F401
from tests.test_facebook import _fb
from tests.test_facebook_anh import _asset, _draft, connected  # noqa: F401
from tests.test_duyet_va_dang import noi_bo  # noqa: F401


def _png(color="white"):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _draw(db, item_id):
    job = db.query(ImageJob).filter_by(content_id=item_id).one()
    job.status = "RUNNING"
    db.commit()
    image_jobs.submit(db, job.id, _png())
    db.expire_all()
    return db.get(ContentItem, item_id)


def test_facebook_khong_co_anh_thi_nho_ve_ve_xong_tu_dang(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    log = []
    monkeypatch.setattr(facebook, "Graph", lambda http=None, _g=facebook.Graph: _g(_fb(log)))
    item = _draft(db, owner, noi_bo, "Bơm mực máy in quận 3")
    with pytest.raises(BusinessError) as e:
        content.approve_and_publish(db, owner, item.id, manual=True)
    assert e.value.code == "NO_IMAGE" and "nhờ vẽ" in e.value.message
    db.expire_all()
    job = db.query(ImageJob).filter_by(content_id=item.id).one()
    assert job.note == post_image.DRAW_NOTE and job.sizes == ["VUONG"] and job.created_by == owner.full_name
    assert db.get(ContentItem, item.id).status == "DRAFT" and not [x for x in log if x[1] == "111/feed"]
    # bấm lần nữa khi đang vẽ: không nhờ vẽ thêm việc thứ hai
    with pytest.raises(BusinessError):
        content.approve_and_publish(db, owner, item.id, manual=True)
    assert db.query(ImageJob).filter_by(content_id=item.id).count() == 1
    item = _draw(db, item.id)
    assert item.images and item.status == "PUBLISHED"        # vẽ xong app đăng tiếp như anh vừa bấm
    assert [x for x in log if x[1] == "111/feed"]


def test_anh_thu_vien_khac_hang_khong_duoc_chon(db, owner, noi_bo, connected):  # noqa: F811
    """Kiểm độ sát: ảnh Thư viện nhắc hãng khác bài thì không tự lấy dù trùng chữ."""
    _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân", "Brother"])
    item = _draft(db, owner, noi_bo, "x")
    item.title = "Nạp mực HP tận nơi Bình Tân"
    assert facebook.photo_source(db, item) is None
    item2 = _draft(db, owner, noi_bo, "x")
    item2.title = "Nạp mực Brother tận nơi Bình Tân"
    assert facebook.photo_source(db, item2) is not None


def test_anh_nguoi_chon_dung_truoc(db, owner, noi_bo, connected):  # noqa: F811
    from app import inline_images
    a = _asset(db, noi_bo, ["Nạp mực", "tận nơi", "Bình Tân"])
    item = _draft(db, owner, noi_bo, "Bơm mực máy in quận 3")
    inline_images.set_featured(db, owner, item.id, asset_id=a.id)
    c = post_image.choose(db, item)
    assert (c["kind"], c["id"], c["chosen"]) == ("thu-vien", a.id, True)


def test_google_khong_co_anh_nho_ve_anh_ngang_khong_chu(db, owner, td):  # noqa: F811
    gbp_connect(db, td)
    i = google_item(db, owner, td, photo=False)
    fake = FakeGoogle()
    with pytest.raises(BusinessError) as e:
        google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(fake)))
    assert e.value.code == "NO_IMAGE" and fake.posts == []
    job = db.query(ImageJob).filter_by(content_id=i.id).one()
    assert job.sizes == ["GBP"] and job.template == "GIU_NGUYEN"
    # anh tự thêm ảnh rồi bấm lại: dùng ảnh anh thêm, bỏ việc vẽ đang chờ
    from tests.test_bai_google_api import _anh_kem
    _anh_kem(db, db.get(ContentItem, i.id))
    google_posts.post(db, owner, i.id, http=httpx.Client(transport=httpx.MockTransport(fake)))
    assert len(fake.posts) == 1 and db.query(ImageJob).filter_by(content_id=i.id).count() == 0


def test_doi_ai_bai_facebook_chua_co_anh_thi_nho_ve(db, owner, noi_bo, connected, monkeypatch):  # noqa: F811
    from datetime import datetime, timezone

    from app import team, team_base
    from app.models import TeamTask
    monkeypatch.setattr(team_base, "auto", lambda client: {"tu_dang": 1, "tu_dang_mxh": 1, "version": 1})
    item = _draft(db, owner, noi_bo, "Bơm mực máy in quận 3")
    t = TeamTask(client_id=noi_bo.id, kind="BAI_MXH", ref=f"content:{item.id}", title=item.title, status="CHO_DUYET",
                 ready_at=datetime.now(timezone.utc))
    team._need_image(db, t, noi_bo)
    job = db.query(ImageJob).filter_by(content_id=item.id).one()
    assert job.created_by == team.ACTOR
    item = _draw(db, item.id)
    assert item.images and item.status == "DRAFT"             # Đội AI: lượt tự đăng sau mới đăng, không đăng ngay
    assert team.block_reason(db, t, item, noi_bo) == ""

