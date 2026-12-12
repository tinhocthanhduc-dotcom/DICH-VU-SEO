"""Ảnh bớt "kiểu AI" (anh Tuấn 10/12/2026): ảnh chụp thật trước, Gemini chỉnh từ ảnh thật, đề bài kiểu ảnh điện thoại."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import content, facebook, gemini_images, image_jobs, inline_images, studio
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.models import ContentItem, ImageJob
from tests.test_anh import _jpeg
from tests.test_gemini_ve_anh import _fake

TITLE = "Nạp mực máy in Brother tại Bình Tân"


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def khach(db, owner):
    return create_client(db, owner, ClientInput(name="Tiệm A", phone="0888.304.668", status="ACTIVE",
                                                package="NOI_BO", auto_write="0"))


@pytest.fixture
def gemini_on(monkeypatch):
    monkeypatch.setenv("SEO_GEMINI_API_KEY", "khoa-gemini-test")
    monkeypatch.setenv("SEO_GEMINI_MONTH_VND", "30000")
    monkeypatch.setenv("SEO_GEMINI_IMAGE_VND", "1500")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _asset(db, client, desc, by="Tuấn", tags=None):
    a = studio.save_raw(db, client.id, by, _jpeg(), "ảnh", desc)
    a.description, a.tags = desc, tags or []
    db.commit()
    return a


def _bai(db, owner, client, channel="WEB", title=TITLE):
    item = content.create_item(db, owner, client.id, title, channel)
    item.body = "Bản in mờ là dấu hiệu cần nạp mực.\n\n## Khi nào nạp\n\nIn mờ, in sọc."
    db.commit()
    return item


def test_nhan_ra_anh_ai_trong_thu_vien(db, khach):
    that = _asset(db, khach, "Thợ nạp mực máy in Brother tại Bình Tân")
    codex = _asset(db, khach, "Thợ nạp mực máy in Brother", by="Codex (Z2)")
    chat = _asset(db, khach, "Ảnh từ chat ChatGPT: nạp mực")
    chat.headline = "Ảnh từ chat ChatGPT: nạp mực"
    ve = _asset(db, khach, "Nạp mực Brother", tags=["Ảnh giữa bài AI vẽ"])
    assert inline_images.is_real_photo(that)
    assert not any(inline_images.is_real_photo(a) for a in (codex, chat, ve))


def test_co_anh_that_gemini_tat_thi_ghep_thang_anh_that(db, owner, khach):
    a = _asset(db, khach, "Thợ nạp mực máy in Brother tại cửa hàng Bình Tân")
    _asset(db, khach, "Thợ nạp mực máy in Brother tại Bình Tân", by="Codex (Z2)")  # ảnh vẽ khớp hơn cũng không lấy
    item = _bai(db, owner, khach)
    assert image_jobs.auto_featured(item, db) is None
    db.commit()
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert item.images and item.images[0].photo1 == a.file and not item.image_jobs
    assert any("ảnh chụp thật" in e.action for e in item.events)


def test_khong_co_anh_that_thi_ve_nhu_cu(db, owner, khach):
    _asset(db, khach, "Thợ nạp mực máy in Brother tại Bình Tân", by="Codex (Z2)")
    _asset(db, khach, "Máy photocopy Ricoh ở văn phòng")  # ảnh thật nhưng không hợp bài
    item = _bai(db, owner, khach)
    job = image_jobs.auto_featured(item, db)
    assert job is not None and job.base_asset_id is None and not item.images


def test_anh_that_khac_hang_khong_dung(db, owner, khach):
    _asset(db, khach, "Thợ nạp mực máy in Canon tại Bình Tân")
    item = _bai(db, owner, khach)
    assert image_jobs.auto_featured(item, db).base_asset_id is None


def test_gemini_chinh_tu_anh_that(db, owner, khach, gemini_on):
    a = _asset(db, khach, "Thợ nạp mực máy in Brother tại cửa hàng Bình Tân")
    item = _bai(db, owner, khach)
    job = image_jobs.auto_featured(item, db)
    db.commit()
    assert job.base_asset_id == a.id and image_jobs.take_jobs(db) == []  # Codex không nhận
    calls = []
    assert gemini_images.run_once(db, _fake(calls)) == 1
    parts = json.loads(calls[0].content)["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == "image/jpeg" and parts[0]["inlineData"]["data"]
    assert "GIỮ NGUYÊN" in parts[1]["text"] and TITLE in parts[1]["text"] and "image_gen" not in parts[1]["text"]
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert item.images and item.images[0].created_by == "Gemini (API)" and not item.image_jobs


def test_gemini_tu_choi_thi_dung_anh_that_khong_nho_codex(db, owner, khach, gemini_on):
    a = _asset(db, khach, "Thợ nạp mực máy in Brother tại cửa hàng Bình Tân")
    item = _bai(db, owner, khach)
    image_jobs.auto_featured(item, db)
    db.commit()
    assert gemini_images.run_once(db, _fake([], ok=False)) == 0
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert not item.image_jobs and item.images and item.images[0].created_by == "Tự động (ảnh thật)"
    assert image_jobs.take_jobs(db) == []
    assert db.get(type(a), a.id).used_count >= 1


def test_may_gemini_khong_chay_thi_dung_anh_that(db, owner, khach, gemini_on):
    _asset(db, khach, "Thợ nạp mực máy in Brother tại cửa hàng Bình Tân")
    item = _bai(db, owner, khach)
    job = image_jobs.auto_featured(item, db)
    db.commit()
    job.changed_at = datetime.now(timezone.utc) - timedelta(minutes=gemini_images.WAIT_MINUTES + 1)
    db.commit()
    assert image_jobs.take_jobs(db) == []  # không đưa Codex vẽ
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert not item.image_jobs and item.images


def test_anh_goc_bi_bo_thi_thanh_viec_ve(db, owner, khach):
    a = _asset(db, khach, "Thợ nạp mực máy in Brother tại cửa hàng Bình Tân")
    item = _bai(db, owner, khach)
    item.image_jobs.append(ImageJob(template="MEO", sizes=["NGANG"], headline=TITLE, status="QUEUED",
                                    base_asset_id=a.id))
    a.status = "RETIRED"
    db.commit()
    image_jobs.take_jobs(db)
    jobs = image_jobs.take_jobs(db)  # lượt sau: việc vẽ mới như cũ cho Codex
    assert len(jobs) == 1 and "image_gen" in jobs[0]["lenh"]


def test_facebook_uu_tien_anh_that(db, owner, khach):
    _asset(db, khach, "Thợ nạp mực máy in Brother tại cửa hàng Bình Tân", by="Codex (Z2)")
    a = _asset(db, khach, "Thợ nạp mực máy in Brother ở Bình Tân")
    item = _bai(db, owner, khach, "FACEBOOK")
    kind, ref, note = facebook.photo_source(db, item)
    assert ref == a.file and "chụp thật" in note


def test_de_bai_kieu_anh_dien_thoai(db, owner, khach):
    item = _bai(db, owner, khach)
    lenh = image_jobs.build_prompt(item, ImageJob(template="MEO", sizes=["NGANG"], headline=TITLE, slot=""))
    assert "chụp nhanh bằng điện thoại" in lenh and "không ánh sáng studio" in lenh and "TP.HCM" in lenh
    nen = image_jobs.build_prompt(item, ImageJob(template="SP_NEN", sizes=["VUONG"], headline=TITLE, slot=""))
    assert "điện thoại" in nen and "studio" in nen


def test_de_bai_chi_ve_may_doi_moi(db, owner, khach):
    """Anh Tuấn 12/12/2026: bài 151 vẽ máy in đời cũ ố vàng, từ nay chỉ máy đời mới."""
    item = _bai(db, owner, khach, title="Máy in cũ Tân Phú: cách in thử trước khi mua")
    lenh = image_jobs.build_prompt(item, ImageJob(template="GIU_NGUYEN", sizes=["NGANG"], headline="x", slot="in thử", note=""))
    assert "đời mới" in lenh and "ố vàng" in lenh and "đời gần đây" in lenh
    item2 = _bai(db, owner, khach, title="Sửa máy in Canon LBP 2900 kẹt giấy")
    lenh2 = image_jobs.build_prompt(item2, ImageJob(template="MEO", sizes=["NGANG"], headline="x", slot="", note=""))
    assert "lbp2900" in lenh2


def test_khong_chon_anh_may_doi_cu(db, owner, khach):
    _asset(db, khach, "Thợ nạp mực máy in Brother đời cũ ố vàng tại cửa hàng Bình Tân")
    item = _bai(db, owner, khach)
    assert inline_images.real_photo_for(db, item) is None
    a = _asset(db, khach, "Thợ nạp mực máy in Brother tại cửa hàng Bình Tân")
    assert inline_images.real_photo_for(db, item) == a


def test_ve_lai_anh_giua_bai(db, owner, khach, browser):
    """Nút "Vẽ lại ảnh này" (12/12/2026): ảnh giữa bài AI vẽ trở lại chỗ [ẢNH: ...] và xếp hàng vẽ mới."""
    from app import markdown
    cu = _asset(db, khach, "Máy in laser đặt trên bàn in thử", by="Codex (Z2)", tags=["Ảnh giữa bài AI vẽ"])
    item = _bai(db, owner, khach, title="Máy in cũ Tân Phú: cách in thử")
    item.body += f"\n\n![Máy in đang in thử trang bảng kê](thu-vien:{cu.id})\n\nĐoạn cuối."
    db.commit()
    browser.login("tuan")
    page = browser.get(f"/bai/{item.id}")
    assert "Vẽ lại ảnh này" in page.text
    r = browser.submit(f"/bai/{item.id}/ve-lai-anh", {"asset_id": str(cu.id)})
    assert r.status_code == 303, r.text
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert "[ẢNH: Máy in đang in thử trang bảng kê]" in item.body and f"thu-vien:{cu.id}" not in item.body
    job = next(j for j in item.image_jobs if j.slot)
    assert job.slot == "Máy in đang in thử trang bảng kê" and job.status == "QUEUED"
    lenh = image_jobs.take_jobs(db)[0]["lenh"]
    assert "đời mới" in lenh
    # Vẽ xong: ảnh mới thay đúng chỗ, ảnh cũ vẫn ở Thư viện
    from tests.test_ve_anh import _png_b64
    image_jobs.submit(db, job.id, _png_b64())
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert len(markdown.image_refs(item.body)) == 1 and "[ẢNH:" not in item.body
    assert db.get(type(cu), cu.id).status == "READY"
