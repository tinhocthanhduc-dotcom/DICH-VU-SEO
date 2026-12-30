"""Video thành phẩm tải lên + kế hoạch video từ ONE + bản giao kịch bản + số video về ONE (13/12/2026, việc #4)."""
import json
import subprocess
from datetime import date, datetime, timezone

import httpx
import pytest

from app import field_media, kenh, one_work
from app import video_thanh_pham as vtp
from app.web import short_video_views
from app.clients import assign_member
from app.config import get_settings
from app.errors import BusinessError
from app.images import path_of
from app.models import ShortVideo
from tests.test_anh_trong_bai import khach, owner  # noqa: F401
from tests.test_viec_one_giao import one_result_error

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
ONE_KEY = "one_app_" + "k" * 43
pytestmark = pytest.mark.skipif(not field_media.ffmpeg_ok(), reason="máy test chưa có ffmpeg")


@pytest.fixture(autouse=True)
def noi_bo(request, monkeypatch):
    monkeypatch.setenv("SEO_VIDEO_INLINE", "1")
    if "khach" in request.fixturenames:
        c, db = request.getfixturevalue("khach"), request.getfixturevalue("db")
        c.package = "NOI_BO"
        db.commit()
    small = 8 * 1024  # file test nhỏ: chia nhiều phần để thử tải từng phần
    monkeypatch.setattr(vtp, "CHUNK", small)


def _mp4(tmp_path, size="360x640", seconds=4, name="tp.mp4"):
    out = tmp_path / name
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={size}:rate=15",
                    "-f", "lavfi", "-i", f"sine=duration={seconds}", "-shortest", "-c:a", "aac",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def _upload(browser, v_id, path, page=None, name=None):
    """Tải file thành phẩm từng phần. 19/12/2026 trang app bỏ ô tải file (chỉ tải qua cổng cửa hàng 8025), nên test gọi
    thẳng tầng nghiệp vụ mà cả hai đường dùng chung."""
    from sqlalchemy import select

    from app.db import new_session
    from app.models import User
    data = path.read_bytes()
    chunk = vtp.CHUNK
    total = max(1, -(-len(data) // chunk))
    out = None
    with new_session() as s:
        user = s.scalar(select(User).where(User.username == "tuan"))
        for i in range(total):
            out = vtp.receive_chunk(s, user, v_id, "a" * 32, i, total, len(data), name or path.name,
                                    data[i * chunk:(i + 1) * chunk])
    return out, total


def _new(browser, khach, **kw):  # noqa: F811
    page = f"/video-ngan?khach={khach.id}"
    data = {"client_id": khach.id, "topic": "3 dấu hiệu máy in sắp hết mực", "product": "Nạp mực HP 107a",
            "key_message": "Thợ tới trong ngày", "planned_on": "2027-01-15", "kenh_dk": ["TIKTOK", "REELS"],
            "need_script": "1"} | kw
    r = browser.submit("/video-ngan/tao-thanh-pham", data, page=page)
    assert r.status_code == 303, r.text
    return r


def test_ke_hoach_kich_ban_tai_len_duyet_dang(browser, db, owner, khach, tmp_path):  # noqa: F811
    browser.login("tuan")
    assert "Video thành phẩm" in browser.get(f"/video-ngan?khach={khach.id}").text
    _new(browser, khach)
    v = db.query(ShortVideo).one()
    assert v.kind == "THANH" and v.status == "CHO_KB" and v.channels == ["TIKTOK", "REELS"]
    assert v.planned_on == date(2027, 1, 15) and v.plan["product"] == "Nạp mực HP 107a"
    page = f"/video-ngan/{v.id}"
    html = browser.get(page).text
    # 4. Bản giao kịch bản: Markdown đủ ý để dán vào skill video-thanh-duc
    md = vtp.handoff(v)
    for s in ("3 dấu hiệu máy in sắp hết mực", "Nạp mực HP 107a", "Thợ tới trong ngày", "TikTok, Facebook Reels",
              "15/01/2027", f"VID-{v.id}", "Đối tượng xem", "30–60 giây", "KHÔNG nói giá"):
        assert s in md, s
    assert "Chép bản giao kịch bản" in html and "3 dấu hiệu máy in" in html
    # 2. Lịch đa kênh: hiện ở ngày dự kiến với trạng thái
    days, _ = kenh.calendar(db, khach, date(2027, 1, 1))
    item = [i for d in days for i in d.items if i.kind == "VIDEO"][0]
    assert item.day == date(2027, 1, 15) and item.state == "Chờ kịch bản"

    assert browser.submit(f"{page}/da-co-kich-ban", {}, page=page).status_code == 303
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "CHO_LAM"
    days, _ = kenh.calendar(db, khach, date(2027, 1, 1))
    assert [i for d in days for i in d.items if i.kind == "VIDEO"][0].state == "Chờ quay / làm"

    # 1. Tải file thành phẩm theo từng phần → Z2 kiểm + nén, không dựng lại → chờ duyệt, AI soạn caption
    out, parts = _upload(browser, v.id, _mp4(tmp_path))
    assert out["done"] and parts > 1
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.render == "" and v.file.endswith(".mp4") and v.status == "CHO_DUYET", v.render_note
    assert v.plan["khung"] == "9:16" and v.duration == 4 and v.ai == "CHO" and "_goc" not in v.plan
    assert browser.get(f"{page}/bia").status_code == 200
    assert "Đã tải lên, chờ duyệt" in browser.get(page).text
    days, _ = kenh.calendar(db, khach, date(2027, 1, 1))
    assert [i for d in days for i in d.items if i.kind == "VIDEO"][0].state == "Đã tải lên, chờ duyệt"

    jobs = browser.get("/ai/video-ngan/viec?may=codex", headers=KEY).json()
    assert [j["id"] for j in jobs] == [v.id] and jobs[0]["anh_base64"] and "đã làm xong" in jobs[0]["lenh"]
    r = browser.post(f"/ai/video-ngan/viec/{v.id}/tra-loi", headers={**KEY, "X-Claim": jobs[0]["claim"]},
                     json={"tra_loi": json.dumps({"tieu_de": "Máy in sắp hết mực", "caption": "Bản in mờ? Nhắn Zalo.",
                                                  "hashtag": ["#mayin", "napmuc"]}, ensure_ascii=False)})
    assert r.status_code == 200 and r.json()["ok"], r.text
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.caption.startswith("Bản in mờ? Nhắn Zalo.\n\n🏪 Tiệm A") and v.hashtags == "#mayin #napmuc"
    assert v.status == "CHO_DUYET" and v.hook == "Máy in sắp hết mực"
    assert v.plan["kenh_caption"]["TIKTOK"].startswith("Bản in mờ? Nhắn Zalo.")  # TikTok đã tick: có bản riêng
    assert v.render == "" and v.clips == []  # không dựng lại

    assert browser.submit(f"{page}/duyet", {}, page=page).status_code == 303
    assert browser.get(f"{page}/tai").status_code == 200
    r = browser.submit(f"{page}/da-dang", {"kenh": "TIKTOK", "url": "https://www.tiktok.com/@td/video/9",
                                           "views": "1.200"}, page=page)
    assert r.status_code == 303
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DANG"
    day = datetime.fromisoformat(v.posts[0]["at"]).date()
    days, _ = kenh.calendar(db, khach, day.replace(day=1))
    posted = [i for d in days for i in d.items if i.kind == "VIDEO" and i.done]
    assert posted and "1.200 lượt xem" in posted[0].state


def test_sua_caption_sau_duyet_va_tra_ve(browser, db, owner, khach, tmp_path):  # noqa: F811
    browser.login("tuan")
    _new(browser, khach, need_script="")
    v = db.query(ShortVideo).one()
    assert v.status == "CHO_LAM"
    _upload(browser, v.id, _mp4(tmp_path, size="640x360"))  # ngang 16:9 cũng nhận
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.plan["khung"] == "16:9" and v.status == "CHO_DUYET"
    page = f"/video-ngan/{v.id}"
    browser.submit(f"{page}/luu-thanh-pham", {"version": v.version, "caption": "Caption 1", "hashtags": "#mayin",
                                              "has_channels": "1", "kenh_dk": ["FB"], "has_price_box": "1"}, page=page)
    browser.submit(f"{page}/duyet", {}, page=page)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "DA_DUYET" and v.channels == ["FB"]
    browser.submit(f"{page}/luu-thanh-pham", {"version": v.version, "caption": "Caption 2", "has_price_box": "1"},
                   page=page)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "CHO_DUYET" and v.approved_by == ""  # đổi caption thì duyệt lại
    browser.submit(f"{page}/tra-ve", {"note": "Caption dài quá"}, page=page)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "NHAP" and v.note == "Caption dài quá"
    browser.submit(f"{page}/luu-thanh-pham", {"version": v.version, "caption": "Caption 3", "has_price_box": "1"},
                   page=page)
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "CHO_DUYET"
    # video thành phẩm không có nút dựng lại
    assert browser.submit(f"{page}/dung", {}, page=page).status_code == 404


def test_sai_ti_le_qua_dai_sai_dinh_dang(browser, db, owner, khach, tmp_path, monkeypatch):  # noqa: F811
    browser.login("tuan")
    _new(browser, khach, need_script="")
    v = db.query(ShortVideo).one()
    _upload(browser, v.id, _mp4(tmp_path, size="400x400"))
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.render == "LOI" and "9:16" in v.render_note and not v.file and v.status == "CHO_LAM"
    assert "_goc" not in v.plan and not list(path_of(f"kh{khach.id}/video-ngan").glob("*goc*"))
    monkeypatch.setattr(vtp, "MAX_SECONDS", 2)
    _upload(browser, v.id, _mp4(tmp_path, seconds=3, name="dai.mp4"))
    db.expire_all()
    assert "tối đa 3 phút" in db.get(ShortVideo, v.id).render_note
    with pytest.raises(BusinessError) as e:
        vtp.receive_chunk(db, owner, v.id, "b" * 32, 0, 1, 10, "a.avi", b"x" * 10)
    assert "MP4 hoặc MOV" in e.value.message


def test_video_co_gia_chi_chu_duyet(browser, db, owner, khach, make_user, tmp_path):  # noqa: F811
    browser.login("tuan")
    _new(browser, khach, need_script="", co_gia="1", key_message="Nạp mực 107a giá 150k")
    v = db.query(ShortVideo).one()
    _upload(browser, v.id, _mp4(tmp_path))
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    v.caption = "Nạp mực 107a chỉ 150k"
    db.commit()
    approver = make_user("duyet", "approver")
    assign_member(db, owner, khach.id, approver.id, True)
    from app import short_video as sv
    with pytest.raises(BusinessError) as e:
        sv.approve(db, approver, v.id)
    assert e.value.status == 403 and "Chủ duyệt" in e.value.message
    assert sv.approve(db, owner, v.id).status == "DA_DUYET"


# ---------- ONE: kế hoạch video + kết quả ----------

PLAN = {"id": "aaaaaaaa-2222-4333-8444-555555555555", "planned_on": "2027-01-20", "topic": "Máy in kêu to khi in",
        "product": "Sửa máy in Canon 2900", "keyword": "sửa máy in tại nhà bình tân", "key_message": "Thợ tới tận nơi",
        "cta": "Nhắn Zalo", "platforms": ["tiktok", "youtube_shorts", "facebook"], "code": "V-2701-01"}


class FakeOne:
    def __init__(self, plan=None, plan_status=200):
        self.plan, self.plan_status, self.calls = plan or [], plan_status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, dict(request.url.params), body))
        if request.url.path == "/ext/v1/briefs":
            return httpx.Response(200, json={"briefs": []})
        if request.url.path == "/ext/v1/content-plan":
            if self.plan_status != 200:
                return httpx.Response(self.plan_status)
            month = request.url.params["month"]
            ch = request.url.params["channel"]  # ONE-190: app đọc cả bài web / Facebook / Zalo OA
            return httpx.Response(200, json={"items": [x for x in self.plan if x["planned_on"].startswith(month)
                                                       and x.get("channel", "video") == ch]})
        if request.url.path.endswith("/accept"):
            return httpx.Response(200, json={"status": "accepted"})
        if request.url.path == "/ext/v1/results":
            bad = one_result_error(body)
            if bad:
                return httpx.Response(422, json={"detail": bad})
            return httpx.Response(200, json={"items": len(body["items"])})
        return httpx.Response(404)


def _http(fake):
    return httpx.Client(base_url="http://one-api:8000", transport=httpx.MockTransport(fake),
                        headers={"Authorization": f"Bearer {ONE_KEY}"})


@pytest.fixture
def td(db, khach, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "one_feed_key", ONE_KEY)
    monkeypatch.setattr(get_settings(), "erp_client_code", khach.code)
    return khach


def test_nhan_ke_hoach_video_tu_one(db, owner, td):
    fake = FakeOne([PLAN, PLAN | {"id": "bbbbbbbb-2222-4333-8444-555555555555", "planned_on": "2027-03-01"}])
    out = one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    assert out["video_moi"] == 1 and "Kế hoạch video mới: 1" in one_work.summary(out)
    v = db.query(ShortVideo).one()
    assert v.kind == "THANH" and v.status == "CHO_KB" and v.one_plan_id == PLAN["id"] and v.created_by == "ONE"
    assert v.channels == ["TIKTOK", "SHORTS", "FB"] and v.planned_on == date(2027, 1, 20)
    assert v.plan["keyword"] == PLAN["keyword"] and v.plan["code"] == "V-2701-01" and not v.plan["co_gia"]
    gets = [c[2] for c in fake.calls if c[1] == "/ext/v1/content-plan" and c[2]["channel"] == "video"]
    assert gets == [{"month": "2027-01", "channel": "video"}, {"month": "2027-02", "channel": "video"}]
    accepts = [c for c in fake.calls if c[1].endswith("/accept")]
    assert accepts == [("POST", f"/ext/v1/content-plan/{PLAN['id']}/accept", {}, {"app_ref": f"VID-{v.id}"})]
    assert "V-2701-01" in vtp.handoff(v)
    # lượt sau: không tạo trùng; ONE đã ghi app_ref thì không báo lại
    fake.plan = [PLAN | {"app_ref": f"VID-{v.id}"}]
    fake.calls.clear()
    assert one_work.run(db, owner, _http(fake), date(2027, 1, 12))["video_moi"] == 0
    assert db.query(ShortVideo).count() == 1 and not [c for c in fake.calls if c[1].endswith("/accept")]
    # ONE bỏ qua mục chưa làm (ONE gửi "skipped"): bỏ mục video, không báo nhận lại
    fake.plan = [PLAN | {"status": "skipped", "app_ref": f"VID-{v.id}"}]
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "BO" and not [c for c in fake.calls if c[1].endswith("/accept")]


@pytest.mark.parametrize("extra", [{"status": "skipped"}, {"status": "cancelled"}, {"taken_by_other_app": True}])
def test_muc_bo_qua_hoac_app_khac_nhan_thi_khong_tao_video(db, owner, td, extra):
    fake = FakeOne([PLAN | extra])
    out = one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    assert out["video_moi"] == 0 and db.query(ShortVideo).count() == 0
    assert not [c for c in fake.calls if c[1].endswith("/accept")]


@pytest.mark.parametrize("status", [404, 401, 501])
def test_one_chua_co_duong_ke_hoach_thi_bo_qua_em(db, owner, td, status):
    fake = FakeOne(plan_status=status)
    out = one_work.run(db, owner, _http(fake), date(2027, 1, 12))  # không lỗi
    assert out["video_moi"] == 0 and out["ket_qua"] >= 1 and db.query(ShortVideo).count() == 0


def test_ket_qua_gui_one_co_so_video(db, owner, td):
    at = datetime(2027, 1, 5, 3, tzinfo=timezone.utc).isoformat()
    old = datetime(2026, 12, 28, 3, tzinfo=timezone.utc).isoformat()
    db.add_all([
        ShortVideo(client_id=td.id, title="A", status="DA_DANG", clips=[],
                   posts=[{"kenh": "TIKTOK", "url": "https://t.co/1", "at": at, "views": 1200},
                          {"kenh": "REELS", "url": "https://f.co/1", "at": at, "views": 300}]),
        ShortVideo(client_id=td.id, title="B", kind="THANH", status="DA_DANG", clips=[], one_plan_id=PLAN["id"],
                   posts=[{"kenh": "SHORTS", "url": "https://y.co/1", "at": old, "views": 50}]),
        ShortVideo(client_id=td.id, title="C", kind="THANH", status="CHO_KB", clips=[]),
    ])
    db.commit()
    fake = FakeOne()
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    sent = [c[3] for c in fake.calls if c[1] == "/ext/v1/results"][0]
    vids = {(r["id"], r["month"]): r for r in sent["items"] if r["kind"] == "video"}
    a, b = (db.query(ShortVideo).filter_by(title=t).one() for t in ("A", "B"))
    # việc #6: mỗi video đã đăng (kể cả ngoài kế hoạch ONE, dựng từ clip) một dòng, id = mã VID-<id>
    # ONE-162: thêm số theo từng nền tảng (bảng Số liệu theo kênh của ONE)
    assert vids[(f"VID-{a.id}", "2027-01")]["metrics"] == {"posts": 2, "posts_video": 2, "video_views": 1500,
                                                          "video_tiktok": 1, "views_tiktok": 1200,
                                                          "video_reels": 1, "views_reels": 300}
    assert vids[(f"VID-{b.id}", "2026-12")]["metrics"] == {"posts": 1, "posts_video": 1, "video_views": 50,
                                                          "video_shorts": 1, "views_shorts": 50}
    # 16/12/2026: không gửi plan_id (ONE từ chối trường lạ, cả lượt 422); ONE nối mục kế hoạch qua id VID-<id>
    assert all("plan_id" not in r for r in vids.values())
    assert len(vids) == 2  # video chưa đăng (C) không gửi; tháng không đăng không có dòng
    bai = {r["month"]: r for r in sent["items"] if r["id"] == "BAI-DANG"}
    assert "posts_video" not in bai["2027-01"]["metrics"]  # không đếm trùng với dòng video
    assert "t.co" not in json.dumps(sent) and "caption" not in json.dumps(sent)  # chỉ số, không link / nội dung


def test_ket_qua_one_khong_gui_luot_xem_chua_doc(db, owner, td):
    """Review #210 M1: lượt mới đăng (views 0, views_at rỗng) hoặc Instagram (không tự đọc) không gửi số 0 giả."""
    at = datetime(2027, 1, 5, 3, tzinfo=timezone.utc).isoformat()
    read_at = datetime(2027, 1, 6, 3, tzinfo=timezone.utc).isoformat()
    db.add_all([
        ShortVideo(client_id=td.id, title="Mới đăng", status="DA_DANG", clips=[],
                   posts=[{"kenh": "IG", "url": "https://i.co/1", "at": at, "views": 0, "views_at": ""},
                          {"kenh": "TIKTOK", "url": "https://t.co/2", "at": at, "views": 0, "views_at": ""}]),
        ShortVideo(client_id=td.id, title="Đã đọc", status="DA_DANG", clips=[],
                   posts=[{"kenh": "SHORTS", "url": "https://y.co/2", "at": at, "views": 0, "views_at": read_at},
                          {"kenh": "TIKTOK", "url": "https://t.co/3", "at": at, "views": 0, "views_at": ""}]),
    ])
    db.commit()
    fake = FakeOne()
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    sent = [c[3] for c in fake.calls if c[1] == "/ext/v1/results"][0]
    by_title = {r["title"]: r["metrics"] for r in sent["items"] if r["kind"] == "video"}
    assert by_title["Mới đăng"] == {"posts": 2, "posts_video": 2, "video_ig": 1, "video_tiktok": 1}
    # đã đọc thật ra 0 thì gửi 0; nền tảng chưa đọc trong cùng video vẫn không gửi
    assert by_title["Đã đọc"] == {"posts": 2, "posts_video": 2, "video_views": 0, "video_shorts": 1, "views_shorts": 0,
                                  "video_tiktok": 1}


def test_one_tu_choi_bao_ro_truong_sai():
    """16/12/2026: ONE trả 422 thì thông báo nêu trường bị từ chối, không chỉ "không hợp lệ"."""
    def refuse(request):
        return httpx.Response(422, json={"detail": [{"loc": ["body", "items", 3, "plan_id"], "type": "extra_forbidden"}]})
    with pytest.raises(BusinessError) as err:
        one_work._call(_http(refuse), "POST", "/ext/v1/results", json={})
    assert "không hợp lệ" in err.value.message and "items.3.plan_id extra_forbidden" in err.value.message

    def refuse_text(request):
        return httpx.Response(422, json={"detail": "metrics"})
    with pytest.raises(BusinessError) as err:
        one_work._call(_http(refuse_text), "POST", "/ext/v1/results", json={})
    assert err.value.message.endswith("Chi tiết: metrics.")


def test_bo_video_roi_khoi_phuc_ve_buoc_cu(browser, db, owner, khach):  # noqa: F811
    browser.login("tuan")
    _new(browser, khach, need_script="")
    v = db.query(ShortVideo).one()
    assert v.status == "CHO_LAM"
    page = f"/video-ngan/{v.id}"
    browser.submit(f"{page}/bo", {}, page=page)
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "BO"
    assert "Khôi phục video" in browser.get(page).text
    r = browser.submit(f"{page}/khoi-phuc", {}, page=page)
    assert r.status_code == 303, r.text
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "CHO_LAM" and "_truoc_bo" not in (v.plan or {})
    assert browser.submit(f"{page}/khoi-phuc", {}, page=page).status_code == 400  # chưa bỏ thì không khôi phục


def test_bo_truoc_ban_nay_khoi_phuc_theo_file(db, owner, khach):  # noqa: F811
    from app import short_video as sv
    v = ShortVideo(client_id=khach.id, kind="THANH", title="Cũ", status="BO", plan={}, channels=[])
    db.add(v)
    db.commit()
    assert sv.restore(db, owner, v.id).status == "CHO_LAM"  # chưa có file: về bước Quay / làm


def test_trang_app_khong_con_o_tai_video(browser, db, owner, khach, monkeypatch):  # noqa: F811
    """19/12/2026: file video thành phẩm chỉ tải qua cổng tải lên cửa hàng 8025, trang app chỉ hướng dẫn."""
    monkeypatch.setattr(get_settings(), "lan_upload_url", "http://192.168.10.200:8025")
    browser.login("tuan")
    _new(browser, khach, need_script="")
    v = db.query(ShortVideo).one()
    html = browser.get(f"/video-ngan/{v.id}").text
    assert "http://192.168.10.200:8025" in html and f"#{v.id}" in html
    assert 'id="vtp-file"' not in html and "video-tai-len.js" not in html
    assert "http://192.168.10.200:8025" in browser.get(f"/video-ngan?khach={khach.id}").text
    r = browser.post(f"/video-ngan/{v.id}/tai-len",
                     data={"csrf": browser.csrf(f"/video-ngan/{v.id}"), "upload_id": "b" * 32, "index": "0",
                           "total": "1", "size": "10", "name": "a.mp4"},
                     files={"chunk": ("phan", b"0123456789", "application/octet-stream")})
    assert r.status_code in (404, 405)


ANSWER = {
    "tieu_de": "Mực in Epson 003 đen: in được bao nhiêu trang?",
    "caption": "Máy Epson L3210 sắp hết mực đen? Mực in Epson 003 (BK) chính hãng in khoảng 4.500 trang.\n"
               "Gọi 0888 304 668 hoặc xem https://tiema.vn/muc-003 nhé.\nThành Đức giao mực tận nơi khắp TP.HCM.",
    "ngan": "Mực in Epson 003 đen chính hãng cho L1110, L3210, L5290. Nhắn Thành Đức để được tư vấn đúng mực.",
    "kenh": {"TIKTOK": "Mực in Epson 003 đen in khoảng 4.500 trang. Xem tiema.vn để biết thêm.",
             "SHORTS": "Mực in Epson 003 đen dùng cho L3210, L5290. Chi tiết: https://tiema.vn/muc-003",
             "ZALO": "Mực in Epson 003 đen chính hãng " + "rất bền màu, " * 40},
    "hashtag": ["#mựcinEpson", "#Epson003", "#mựcin", "mực in", "#TPHCM", "#TinHocThanhDuc", "#mựcin", "#máyin"],
}


def _fin(db, khach, channels):  # noqa: F811
    khach.phone, khach.website, khach.address = "0888.304.668", "https://www.tiema.vn/", "58 Mã Lò, Bình Tân"
    v = ShortVideo(client_id=khach.id, kind="THANH", title="Mực in Epson 003", channels=channels, clips=[], plan={},
                   file="kh1/video-ngan/x.mp4", status="CHO_DUYET", ai="DANG", dirty=False)
    db.add(v)
    db.commit()
    return v


def test_caption_theo_kenh_co_thong_tin_va_dung_luat(db, khach):  # noqa: F811
    from app import short_video as sv
    v = _fin(db, khach, ["TIKTOK", "REELS", "SHORTS", "ZALO"])
    p = vtp.prompt(v, "a.jpg")
    for s in ("Tên video: Mực in Epson 003", "GIỮ DẤU", "#mayin",
              '"TIKTOK": "..."', '"ZALO": "..."', "KHÔNG ghi số điện thoại", "KHÔNG ghi giá"):
        assert s in p, s
    assert '"IG"' not in p
    assert sv.submit(db, v.id, json.dumps(ANSWER, ensure_ascii=False))["ok"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    # bản chính (Facebook): thân bài không có SĐT máy tự ghi, khối thông tin đúng hồ sơ, 5 hashtag đầu, có dấu, bỏ trùng
    assert "0888 304 668" not in v.caption and "📞 Gọi/Zalo: 0888.304.668" in v.caption
    assert "🏪 Tiệm A – 58 Mã Lò, Bình Tân" in v.caption and "🌐 tiema.vn" in v.caption
    assert v.hashtags == "#mựcinEpson #Epson003 #mựcin #TPHCM #TinHocThanhDuc"
    assert v.hook == ANSWER["tieu_de"]
    kc = v.plan["kenh_caption"]
    assert set(kc) == {"TIKTOK", "SHORTS", "ZALO"}  # Reels dùng bản chính
    # TikTok: không link, có SĐT, tối đa 5 hashtag
    assert "tiema.vn" not in kc["TIKTOK"] and "0888.304.668" in kc["TIKTOK"] and kc["TIKTOK"].count("#") == 5
    # YouTube: link bấm được, 3 hashtag
    assert "https://tiema.vn" in kc["SHORTS"] and kc["SHORTS"].count("#") == 3
    # Zalo: ≤ 300 (đếm UTF-16), vẫn giữ SĐT
    from app.video_zalo import description_of, zl_len
    assert zl_len(kc["ZALO"]) <= 300 and "0888.304.668" in kc["ZALO"]
    assert description_of(v) == kc["ZALO"]
    from app.video_youtube import description_of as yt_desc
    assert yt_desc(v) == kc["SHORTS"]


def test_caption_tick_them_kenh_sua_tay_va_soan_lai(db, owner, khach):  # noqa: F811
    from app import short_video as sv
    v = _fin(db, khach, ["TIKTOK"])
    answer = ANSWER | {"kenh": {"TIKTOK": ANSWER["kenh"]["TIKTOK"]}}  # máy chỉ soạn kênh đã tick lúc đó
    assert sv.submit(db, v.id, json.dumps(answer, ensure_ascii=False))["ok"]
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    v.status, v.approved_by = "DA_DUYET", "tuan"
    db.commit()
    # tick thêm Zalo OA: tự có bản Zalo từ bản rút gọn, không cần AI; đổi chữ → duyệt lại
    vtp.save(db, owner, v.id, {"kc_TIKTOK": "Bản TikTok anh sửa tay"}, ["TIKTOK", "ZALO"])
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.plan["kenh_caption"]["TIKTOK"] == "Bản TikTok anh sửa tay"
    assert v.plan["kenh_caption"]["ZALO"].startswith("Mực in Epson 003 đen chính hãng cho L1110")
    assert v.status == "CHO_DUYET"
    # ghi giá vào bản riêng kênh → video có giá, chỉ Chủ duyệt
    vtp.save(db, owner, v.id, {"kc_ZALO": "Mực 003 chỉ 150.000đ"}, None)
    db.expire_all()
    assert sv.has_price(db.get(ShortVideo, v.id))
    # soạn lại: xóa sạch bản chính, tiêu đề, bản từng kênh, chờ máy AI
    sv.ask_ai(db, owner, v.id)
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.ai == "CHO" and not v.caption and not v.hook and "kenh_caption" not in v.plan


def test_may_tu_ghi_gia_vao_ban_kenh_bi_tu_choi(db, khach):  # noqa: F811
    from app import short_video as sv
    v = _fin(db, khach, ["TIKTOK"])
    bad = ANSWER | {"kenh": {"TIKTOK": "Mực 003 giá 150k thôi"}}
    assert not sv.submit(db, v.id, json.dumps(bad, ensure_ascii=False))["ok"]


def test_tai_video_thanh_pham_qua_cong_lan(browser, db, owner, khach, tmp_path):  # noqa: F811
    """19/12/2026: tải qua Cloudflare đứt, anh tải ở cổng 8025 (Wi-Fi cửa hàng) vào đúng mục video thành phẩm."""
    import re
    import uuid

    from fastapi.testclient import TestClient

    from app import lan_upload as lan
    from app.clients import ClientInput, create_client
    from app.upload_gate import app as gate_app

    browser.login("tuan")
    _new(browser, khach, topic="Video nạp mực L6370", need_script="")
    v = db.query(ShortVideo).one()
    lan.reset_fails()
    _, code = lan.create_code(db, owner, "Máy cửa hàng", owner.id, khach.id)
    with TestClient(gate_app, base_url="http://192.168.1.10:8025", client=("192.168.1.20", 50000)) as gate:
        assert gate.post("/vao", data={"code": code}, follow_redirects=False).status_code == 303
        page = gate.get("/").text
        assert f'<option value="{v.id}">#{v.id} · ' in page and "video-tai-len.js" in page
        csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)
        data = _mp4(tmp_path).read_bytes()
        total = -(-len(data) // vtp.CHUNK)

        def part(i, **kw):
            f = {"csrf": csrf, "upload_id": uid, "index": i, "total": total, "size": len(data), "name": "L6370.mp4",
                 "video_id": v.id} | kw
            return gate.post("/video-thanh-pham/phan", data=f,
                             files={"chunk": ("phan", data[i * vtp.CHUNK:(i + 1) * vtp.CHUNK])})

        uid = uuid.uuid4().hex
        # Mục của khách khác (mã gắn khách KH) thì không nhận.
        kh2 = create_client(db, owner, ClientInput(name="Tiệm B", status="ACTIVE", package="NOI_BO"))
        other = ShortVideo(client_id=kh2.id, kind="THANH", title="Khác", status="CHO_LAM")
        db.add(other)
        db.commit()
        r = part(0, video_id=other.id)
        assert r.status_code == 404 and "Chọn mục video" in r.json()["loi"]
        assert part(0, csrf="sai").status_code == 403
        for i in range(total):
            r = part(i)
            assert r.status_code == 200, r.text
        assert r.json() == {"done": True, "video_id": v.id}
    lan.reset_fails()
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.file.endswith(".mp4") and v.status == "CHO_DUYET" and v.plan["ten_file"] == "L6370.mp4", v.render_note


# ---------- 19/12/2026: mã đo đơn + bản giao ONE, Bỏ video báo ONE ----------

ONE_ITEM = PLAN | {"code": None, "campaign": "ONE-PQL8RYC5", "keyword": None,
                   "script_brief": "# Bản giao kịch bản video ONE-PQL8RYC5\n\n- Mã nội dung: ONE-PQL8RYC5"}


class FakeOneSkip(FakeOne):
    def __init__(self, plan=None, skip_status=200):
        super().__init__(plan)
        self.skip_status = skip_status

    def __call__(self, request):
        if request.url.path.endswith(("/skip", "/unskip")):
            self.calls.append((request.method, request.url.path, {}, json.loads(request.content)))
            return httpx.Response(self.skip_status, json={"status": "ok"})
        return super().__call__(request)


def test_ban_giao_dung_ma_do_don_cua_one(db, owner, td):
    fake = FakeOne([ONE_ITEM])
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    v = db.query(ShortVideo).one()
    assert v.plan["code"] == "ONE-PQL8RYC5" and v.plan["one_brief"].startswith("# Bản giao")
    md = vtp.handoff(v)
    assert "ONE-PQL8RYC5 (khách đọc mã này khi đặt hàng" in md and "3 giây đầu" in md
    assert "KHÔNG nói giá" in md and f"Video ngắn › #{v.id}" in md and f"mã app VID-{v.id}" in md


def test_muc_da_nhan_truoc_duoc_bo_sung_ma_one(db, owner, td):
    fake = FakeOne([PLAN])  # bản cũ: chưa đọc "campaign"
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    v = db.query(ShortVideo).one()
    assert v.plan["code"] == "V-2701-01"
    fake.plan = [ONE_ITEM | {"app_ref": f"VID-{v.id}"}]
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.plan["code"] == "ONE-PQL8RYC5" and "one_brief" in v.plan
    assert "ONE-PQL8RYC5 (khách đọc" in vtp.handoff(v)


@pytest.mark.parametrize("status,ok", [(200, True), (404, False)])
def test_bo_video_bao_one(db, owner, td, monkeypatch, status, ok):
    fake = FakeOneSkip([ONE_ITEM], skip_status=status)
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    v = db.query(ShortVideo).one()
    monkeypatch.setattr(one_work, "_client", lambda: _http(fake))
    fake.calls.clear()
    msg = short_video_views._drop(db, owner, v.id, {}, {})
    assert fake.calls == [("POST", f"/ext/v1/content-plan/{PLAN['id']}/skip", {}, {"app_ref": f"VID-{v.id}", "reason": "app_user"})]
    assert ("báo ONE bỏ qua" in msg) if ok else ("ONE chưa nhận được" in msg and "Bỏ qua" in msg)
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "BO"
    fake.calls.clear()
    msg = short_video_views._restore(db, owner, v.id, {}, {})
    assert fake.calls[0][1].endswith("/unskip")
    assert ("ONE chưa nhận được" in msg) != ok
    db.expire_all()
    assert db.get(ShortVideo, v.id).status == "CHO_KB"


def test_bo_video_khong_tu_one_thi_khong_goi_one(db, owner, td, monkeypatch):
    v = ShortVideo(client_id=td.id, title="Tự tạo", kind="THANH", status="CHO_KB", clips=[])
    db.add(v)
    db.commit()
    monkeypatch.setattr(one_work, "_client", lambda: pytest.fail("không được gọi ONE"))
    assert short_video_views._drop(db, owner, v.id, {}, {}) == "Đã bỏ video này."


def test_video_da_bo_ma_one_chua_nhan_thi_luot_sau_bao_bu(db, owner, td, monkeypatch):
    fake = FakeOneSkip([ONE_ITEM], skip_status=503)
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    v = db.query(ShortVideo).one()
    monkeypatch.setattr(one_work, "_client", lambda: _http(fake))
    short_video_views._drop(db, owner, v.id, {}, {})  # ONE lỗi: chưa nhận
    fake.skip_status = 200
    fake.plan = [ONE_ITEM | {"app_ref": f"VID-{v.id}"}]
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    assert [c for c in fake.calls if c[1].endswith("/skip")] == [
        ("POST", f"/ext/v1/content-plan/{PLAN['id']}/skip", {}, {"app_ref": f"VID-{v.id}", "reason": "app_user"})]
    fake.plan = [ONE_ITEM | {"app_ref": f"VID-{v.id}", "status": "skipped"}]
    fake.calls.clear()
    one_work.run(db, owner, _http(fake), date(2027, 1, 12))
    assert not [c for c in fake.calls if c[1].endswith("/skip")]


# ---------- 30/12/2026 việc #21: script D:\video-kit đẩy video theo mã VID-<id>, chỉ qua cổng 8025 ----------

PUSH_KEY = "khoa-day-video-test-" + "x" * 20


def test_script_day_video_theo_ma_vid_chi_lan(browser, db, owner, khach, tmp_path, monkeypatch):  # noqa: F811
    import uuid

    from fastapi.testclient import TestClient

    from app import lan_upload as lan
    from app.clients import ClientInput, create_client
    from app.main import app as main_app
    from app.upload_gate import app as gate_app

    browser.login("tuan")
    _new(browser, khach, topic="Video nạp mực L3250", need_script="")
    v = db.query(ShortVideo).one()
    kh2 = create_client(db, owner, ClientInput(name="Tiệm B", status="ACTIVE", package="NOI_BO"))
    other = ShortVideo(client_id=kh2.id, kind="THANH", title="Khác", status="CHO_LAM")
    db.add(other)
    db.commit()
    lan.reset_fails()
    hdr = {"Authorization": f"Bearer {PUSH_KEY}"}
    data = _mp4(tmp_path).read_bytes()
    total = -(-len(data) // vtp.CHUNK)
    uid = uuid.uuid4().hex

    with TestClient(gate_app, base_url="http://192.168.1.10:8025", client=("192.168.1.20", 50000)) as gate:
        def part(i, ref=f"VID-{v.id}", headers=hdr):
            f = {"upload_id": uid, "index": i, "total": total, "size": len(data), "name": "VID-x_l3250.mp4"}
            return gate.post(f"/api/video/{ref}/phan", data=f, headers=headers,
                             files={"chunk": ("phan", data[i * vtp.CHUNK:(i + 1) * vtp.CHUNK])})

        # Chưa đặt khóa trên Z2: đường này tắt.
        monkeypatch.delenv("SEO_VIDEO_PUSH_TOKEN", raising=False)
        get_settings.cache_clear()
        assert gate.get(f"/api/video/VID-{v.id}", headers=hdr).status_code == 404

        monkeypatch.setenv("SEO_VIDEO_PUSH_TOKEN", PUSH_KEY)
        monkeypatch.setenv("SEO_VIDEO_PUSH_CLIENT", khach.code)
        get_settings.cache_clear()
        assert gate.get(f"/api/video/VID-{v.id}").status_code == 401
        assert gate.get(f"/api/video/VID-{v.id}", headers={"Authorization": "Bearer sai"}).status_code == 401
        info = gate.get(f"/api/video/VID-{v.id}", headers=hdr).json()
        assert info["ma"] == f"VID-{v.id}" and info["nhan_file"] and not info["co_file"] and info["phan"] == vtp.CHUNK
        # Mục của khách khác, mã sai: không nhận.
        assert gate.get(f"/api/video/VID-{other.id}", headers=hdr).status_code == 404
        assert part(0, ref="BAI-1").status_code == 404
        assert part(0, ref=f"VID-{other.id}").status_code == 404

        # Gửi phần 0, 1 rồi "mất mạng"; chạy lại script từ phần 0 thì Z2 báo gửi tiếp từ phần 2.
        assert part(0).json() == {"done": False, "next": 1}
        assert part(1).json()["next"] == 2
        assert part(0).json() == {"done": False, "next": 2}
        for i in range(2, total):
            r = part(i)
            assert r.status_code == 200, r.text
        assert r.json() == {"done": True, "video_id": v.id}
        info = gate.get(f"/api/video/VID-{v.id}", headers=hdr).json()
        assert info["co_file"] and info["trang_thai"] == "CHO_DUYET" and not info["dang_xu_ly"], info

        # Sai khóa nhiều lần thì khóa 15 phút, kể cả khi sau đó gửi đúng khóa.
        for _ in range(lan.FAIL_PER_IP):
            gate.get(f"/api/video/VID-{v.id}", headers={"Authorization": "Bearer sai"})
        assert gate.get(f"/api/video/VID-{v.id}", headers=hdr).status_code == 429
    lan.reset_fails()

    # Đi qua Cloudflare/proxy vào cổng 8025: chặn. App chính không có đường này.
    with TestClient(gate_app, base_url="http://192.168.1.10:8025", client=("192.168.1.20", 50000)) as gate:
        r = gate.get(f"/api/video/VID-{v.id}", headers=hdr | {"CF-Connecting-IP": "1.2.3.4"})
        assert r.status_code == 403
    with TestClient(gate_app, base_url="http://192.168.1.10:8025", client=("8.8.8.8", 50000)) as gate:
        assert gate.get(f"/api/video/VID-{v.id}", headers=hdr).status_code == 403
    r = TestClient(main_app).get(f"/api/video/VID-{v.id}", headers=hdr, follow_redirects=False)
    assert r.status_code in (303, 401, 404)

    # Không tự duyệt, không tự đăng; nhật ký ghi đường đẩy.
    db.expire_all()
    v = db.get(ShortVideo, v.id)
    assert v.status == "CHO_DUYET" and not v.approved_by and v.file.endswith(".mp4")
    from app.models import AuditLog
    row = db.query(AuditLog).filter(AuditLog.action == "video.upload").order_by(AuditLog.id.desc()).first()
    assert row is not None and (row.detail or {}).get("via") == "day-video", row and row.detail
    get_settings.cache_clear()
