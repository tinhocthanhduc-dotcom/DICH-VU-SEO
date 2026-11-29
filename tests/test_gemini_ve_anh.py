"""Gemini vẽ ảnh đại diện bài web + ảnh bài Facebook (29/11/2026), trần tiền tháng, quay về Codex."""
import base64
import json

import httpx
import pytest

from app import api_worker, content, gemini_images, image_jobs
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.models import AiRun, ContentItem, ImageJob
from tests.test_noi_dung import AI_RESULT
from tests.test_ve_anh import _png_b64


@pytest.fixture
def gemini_on(monkeypatch):
    monkeypatch.setenv("SEO_GEMINI_API_KEY", "khoa-gemini-test")
    monkeypatch.setenv("SEO_GEMINI_MONTH_VND", "3000")
    monkeypatch.setenv("SEO_GEMINI_IMAGE_VND", "1500")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


def _item(db, owner, channel="FACEBOOK", package="NOI_BO", code=""):
    c = create_client(db, owner, ClientInput(name=f"Tiệm {channel}{package}{code}", phone="0888.304.668",
                                             status="ACTIVE", package=package))
    item = content.create_item(db, owner, c.id, "Máy in kẹt giấy liên tục", channel)
    content.set_body(db, owner, item.id, pasted=AI_RESULT)
    return item


def _fake(calls, ok=True):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if not ok:
            return httpx.Response(200, json={"candidates": [{"finishReason": "IMAGE_SAFETY", "content": {"parts": []}}]})
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": _png_b64()}}]}}],
            "usageMetadata": {"promptTokenCount": 300, "candidatesTokenCount": 1290}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_tat_khi_chua_co_khoa_codex_ve_nhu_cu(db, owner):
    item = _item(db, owner)
    image_jobs.queue(db, owner, item.id, "MEO", ["VUONG"], "5 cách hết kẹt giấy")
    assert not gemini_images.enabled() and gemini_images.run_once(db) == 0
    assert len(image_jobs.take_jobs(db)) == 1


def test_gemini_ve_anh_fb_roi_app_ghep(db, owner, gemini_on):
    item = _item(db, owner)
    jid = image_jobs.queue(db, owner, item.id, "MEO", ["VUONG"], "5 cách hết kẹt giấy").id
    assert image_jobs.take_jobs(db) == []  # để dành cho Gemini, Codex không nhận
    calls = []
    assert gemini_images.run_once(db, _fake(calls)) == 1
    req = calls[0]
    assert req.headers["x-goog-api-key"] == "khoa-gemini-test" and get_settings().gemini_image_model in str(req.url)
    body = json.loads(req.content)
    text = body["contents"][0]["parts"][0]["text"]
    assert "image_gen" not in text and "anh-1.png" not in text and "loi.txt" not in text
    assert "Chủ đề bài:" in text and body["generationConfig"]["imageConfig"]["aspectRatio"] == "1:1"
    db.expire_all()
    item = db.get(ContentItem, item.id)
    assert db.get(ImageJob, jid) is None and item.images and item.images[0].created_by == "Gemini (API)"
    run = db.query(AiRun).filter(AiRun.writer == "gemini").one()
    assert run.status == "DONE" and run.cost_vnd == 1500 and run.provider == "GEMINI"
    assert gemini_images.month_spent(db) == 1500


def test_gemini_tu_choi_thi_codex_ve(db, owner, gemini_on):
    item = _item(db, owner, "WEB")
    jid = image_jobs.queue(db, owner, item.id, "MEO", ["NGANG"], "5 cách hết kẹt giấy").id
    calls = []
    assert gemini_images.run_once(db, _fake(calls, ok=False)) == 0
    assert json.loads(calls[0].content)["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    db.expire_all()
    assert db.get(ImageJob, jid).status == "QUEUED"
    assert gemini_images.run_once(db, _fake(calls)) == 0 and len(calls) == 1  # không thử Gemini lần hai
    jobs = image_jobs.take_jobs(db)
    assert [j["id"] for j in jobs] == [jid] and "image_gen" in jobs[0]["lenh"]
    assert any("chuyển cho Codex" in e.action for e in db.get(ContentItem, item.id).events)


def test_cham_tran_thang_thi_codex_ve(db, owner, gemini_on):
    items = [_item(db, owner, code=str(i)) for i in range(3)]
    for it in items:
        image_jobs.queue(db, owner, it.id, "MEO", ["VUONG"], "5 cách hết kẹt giấy")
    calls = []
    assert gemini_images.run_once(db, _fake(calls)) == 2  # trần 3.000đ = 2 ảnh
    assert gemini_images.month_spent(db) == 3000 and not gemini_images.has_room(db)
    assert gemini_images.run_once(db, _fake(calls)) == 0 and len(calls) == 2
    assert len(image_jobs.take_jobs(db)) == 1  # ảnh thứ ba: Codex vẽ


def test_khong_nhan_anh_giua_bai_xuong_anh_khach_ngoai(db, owner, gemini_on):
    ext = _item(db, owner, "FACEBOOK", package="SEO_DIA_PHUONG")
    image_jobs.queue(db, owner, ext.id, "MEO", ["VUONG"], "5 cách hết kẹt giấy")
    web = _item(db, owner, "WEB", code="w")
    web.image_jobs.append(ImageJob(template="GIU_NGUYEN", sizes=["NGANG"], headline="x", slot="máy in mở nắp",
                                   status="QUEUED"))
    db.commit()
    calls = []
    assert gemini_images.run_once(db, _fake(calls)) == 0 and calls == []


def test_may_api_goi_gemini(db, owner, gemini_on, monkeypatch):
    item = _item(db, owner)
    image_jobs.queue(db, owner, item.id, "MEO", ["VUONG"], "5 cách hết kẹt giấy")
    seen = []
    monkeypatch.setattr(gemini_images, "run_once", lambda s: seen.append(1) or 1)
    monkeypatch.setattr(api_worker, "handlers", lambda: {})
    assert api_worker.run_once(db) == 1 and seen


def test_trang_chi_phi_ai_hien_gemini(browser, owner, gemini_on):
    browser.login("tuan")
    assert "Gemini vẽ ảnh đại diện bài web" in browser.get("/chi-phi-ai").text


def test_doc_anh_tra_ve_base64():
    assert base64.b64decode(_png_b64())[:4] == b"\x89PNG"
