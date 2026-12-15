"""Growth OS Đợt 2 (D2-4, D2-5): bộ xuất bản có mã băm + hành động chống đăng trùng."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app import bundles, content
from app import products as products_svc
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.models import Action, ContentItem, PublishBundle, WebItem
from tests.test_noi_dung import AI_RESULT, _wp_transport


@pytest.fixture(autouse=True)
def _bo_qua_quy_tac_anh(monkeypatch):
    """Test này xét luồng duyệt / đăng, không xét ảnh: bỏ qua quy tắc "bài đăng phải có ảnh sát nội dung" (15/12/2026,
    có test riêng ở test_anh_sat_noi_dung.py)."""
    monkeypatch.setattr("app.post_image.require", lambda *a, **k: None)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO", weekly_posts="1"))


def _approved(db, owner, client, channel="WEB", date="2027-12-05"):
    item = content.create_item(db, owner, client.id, "Nạp mực Bình Tân", channel, date)
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    content.team_approve(db, owner, item.id)
    return content.approve_on_behalf(db, owner, item.id, "")


def test_duyet_tao_bo_va_dang_hai_lan_chi_goi_web_mot_lan(db, owner, td):
    item = _approved(db, owner, td)
    b = bundles.current(db, item)
    assert b is not None and b.channel == "WEB" and len(b.hash) == 64 and b.snapshot["title"] == item.title
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    log = []
    content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    assert e.value.code == "ALREADY_DONE" and len(log) == 1
    a = db.scalar(select(Action).where(Action.business_key == f"publish:bundle:{b.id}:WEB"))
    assert a.status == "XONG" and a.result["wp_post_id"] == 77


def test_doi_ngay_sau_khi_duyet_thi_phai_duyet_lai(db, owner, td, browser):
    item = _approved(db, owner, td)
    content.update_plan(db, owner, item.id, item.title, "WEB", "2027-12-20", "")
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    log = []
    with pytest.raises(BusinessError) as e:
        content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    assert e.value.code == "BUNDLE_CHANGED" and "ngày đăng" in e.value.message and not log
    browser.login("tuan")
    assert "Phải duyệt lại" in browser.get(f"/bai/{item.id}").text
    # Đưa về nháp, duyệt lại: bộ mới, bộ cũ hết hiệu lực, đăng được.
    old = bundles.current(db, item).id
    content.back_to_draft(db, owner, item.id)
    content.team_approve(db, owner, item.id)
    content.approve_on_behalf(db, owner, item.id, "")
    assert bundles.current(db, item).id != old and db.get(PublishBundle, old).status == "HET_HIEU_LUC"
    content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    assert len(log) == 1


def test_doi_gia_san_pham_sau_khi_duyet_thi_chan_dang(db, owner, td):
    w = WebItem(client_id=td.id, kind="product", wp_id=4501, title="Hộp mực HP 136X", sku="TD-0045", link="x")
    db.add(w)
    db.commit()
    p = products_svc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X",
                                                    "sale_price": "1250000"})
    item = content.create_item(db, owner, td.id, "Hộp mực HP 136X", "FACEBOOK", "2026-12-05")
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    content.team_approve(db, owner, item.id)
    item.product_ref = "4501"  # gắn sản phẩm (bỏ qua bước kiểm thông số của luồng giới thiệu SP, không phải chủ đề ở đây)
    db.commit()
    content.approve_on_behalf(db, owner, item.id, "")
    snap = bundles.current(db, item).snapshot
    assert snap["product"]["code"] == "TD-0045" and snap["product"]["sale_price"] == 1250000
    products_svc.save_manual(db, owner, td.id, {"ext_code": "TD-0045", "name": "Hộp mực 136X",
                                                "sale_price": "1300000"}, product_id=p.id)
    with pytest.raises(BusinessError) as e:
        content.mark_published(db, owner, item.id, "đăng tay Facebook")
    assert e.value.code == "BUNDLE_CHANGED" and "giá" in e.value.message


def test_ghi_da_dang_tay_co_khoa_nghiep_vu(db, owner, td):
    item = _approved(db, owner, td, channel="FACEBOOK")
    b = bundles.current(db, item)
    content.mark_published(db, owner, item.id, "đăng tay")
    assert db.get(ContentItem, item.id).status == "PUBLISHED"
    a = db.scalar(select(Action).where(Action.business_key == f"publish:bundle:{b.id}:FACEBOOK:tay"))
    assert a.status == "XONG" and a.kind == "MARK_PUBLISHED"


def test_bai_duyet_truoc_khi_co_bo_xuat_ban_van_dang_duoc(db, owner, td):
    item = _approved(db, owner, td)
    db.query(PublishBundle).delete()
    db.commit()
    content.save_connection(db, owner, td.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    log = []
    content.push_to_web(db, owner, item.id, http=_wp_transport(log))
    b = bundles.current(db, item)
    assert len(log) == 1 and "trước khi có bộ xuất bản" in b.approved_by


def test_dang_lam_thi_chan_lam_song_song_qua_han_thi_cho_lam_lai(db, owner, td):
    key = "publish:bundle:999:WEB"
    assert bundles.start(db, td.id, key, "PUBLISH_WEB") is not None
    with pytest.raises(BusinessError) as e:
        bundles.start(db, td.id, key, "PUBLISH_WEB")
    assert e.value.code == "IN_PROGRESS"
    old = datetime.now(timezone.utc) - timedelta(minutes=bundles.STALE_MINUTES + 1)
    db.execute(update(Action).where(Action.business_key == key).values(updated_at=old))
    db.commit()
    a = bundles.start(db, td.id, key, "PUBLISH_WEB")
    assert a.tries == 2 and a.status == "DANG_LAM"
    bundles.fail(db, key, "web lỗi 500")
    db.commit()
    assert bundles.start(db, td.id, key, "PUBLISH_WEB").tries == 3
    bundles.finish(db, key, {"ok": 1})
    db.commit()
    assert bundles.start(db, td.id, key, "PUBLISH_WEB") is None
