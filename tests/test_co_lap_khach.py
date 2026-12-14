"""Đợt 1 Growth OS (D1-6, cổng S1): nhân viên chỉ được giao khách A thì KHÔNG đọc, KHÔNG sửa được gì của khách B
qua bất kỳ đường web nào có tham số. Test quét tự động mọi route của app, nên route mới thêm sau cũng được kiểm."""
import re
from datetime import date, datetime, timezone

import pytest
import sqlalchemy as sa

from app import models
from app.clients import ClientInput, assign_member, create_client
from app.lan_upload import LanUploadCode
from app.main import app

# Đường không thuộc phạm vi test này: cổng máy AI (/ai, khóa máy riêng), link khách duyệt/xem báo cáo (mã bí mật
# riêng từng bài, test ở dưới), font dùng chung, đổi trạng thái tài khoản (chỉ Chủ), link Hoãn tự đăng trong tin Zalo
# (ký bằng SECRET_KEY, chỉ hoãn được, test ở test_tu_dang_hoan_toan.py), webhook Brevo (mã bí mật riêng từng kết nối,
# test ở test_email_brevo.py), ảnh bìa video Zalo (chữ ký riêng từng video) và tệp xác thực tên miền Zalo (test ở
# test_video_zalo.py).
SKIP = re.compile(r"^/(ai/|duyet/|duyet-anh/|xem-bao-cao/|font/|tai-khoan/|r/|hoan/|email/brevo/|cong-khai/|\{name\}\.html$)")


def _dummy(col):
    t = col.type
    if isinstance(t, sa.Boolean):
        return False
    if isinstance(t, (sa.Integer, sa.BigInteger, sa.SmallInteger, sa.Numeric, sa.Float)):
        return 1
    if isinstance(t, sa.DateTime):
        return datetime(2026, 11, 16, tzinfo=timezone.utc)
    if isinstance(t, sa.Date):
        return date(2026, 11, 16)
    if isinstance(t, sa.ARRAY):
        return ["1080"]
    if t.__class__.__name__ in ("JSONB", "JSON"):
        return {}
    return "x"


def _make(db, model, **given):
    """Tạo một dòng với giá trị giả cho cột bắt buộc chưa cho sẵn."""
    values = dict(given)
    for col in model.__table__.columns:
        if col.name in values or col.primary_key or col.nullable or col.default is not None \
                or col.server_default is not None or col.foreign_keys:
            continue
        values[col.name] = _dummy(col)
    obj = model(**values)
    db.add(obj)
    db.flush()
    return obj


def _objects(db, client, wp):
    item = _make(db, models.ContentItem, client_id=client.id, title=f"Bài {client.name}")
    project = _make(db, models.MediaProject, client_id=client.id, source_type="TU_DO")
    asset = _make(db, models.MediaAsset, client_id=client.id, kind="ANH")
    ids = {
        "client_id": client.id, "item_id": item.id, "project_id": project.id, "asset_id": asset.id,
        "sheet_id": _make(db, models.ProductSheet, client_id=client.id).id,
        "image_id": _make(db, models.ContentImage, content_id=item.id).id,
        "job_id": _make(db, models.ImageJob, content_id=item.id).id,
        "opp_id": _make(db, models.SeoOpportunity, client_id=client.id).id,
        "report_id": _make(db, models.MonthlyReport, client_id=client.id).id,
        "batch_id": _make(db, models.LinkBatch, client_id=client.id).id,
        "product_id": (prod := _make(db, models.Product, client_id=client.id, source="TAY", ext_code=f"TD-{client.id}")).id,
        "listing_id": _make(db, models.Listing, client_id=client.id, product_id=prod.id, channel="SHOPEE").id,
        "campaign_id": _make(db, models.Campaign, client_id=client.id, code=f"C-2612-T{client.id}",
                             start_date=date(2026, 12, 1), end_date=date(2026, 12, 31), goal="DOANH_SO",
                             status="NHAP").id,
        "lead_id": _make(db, models.Lead, client_id=client.id, code=f"L-2612-{client.id:04d}", channel="ZALO").id,
        "comment_id": _make(db, models.FacebookComment, client_id=client.id, comment_id=f"c{client.id}").id,
        "message_id": _make(db, models.FacebookMessage, client_id=client.id, conv_id=f"t{client.id}",
                            last_mid=f"m{client.id}").id,
        "intake_id": _make(db, models.ProductIntake, client_id=client.id, batch=f"{client.id:032x}",
                           asset_ids=[1], status="CAN_CHON").id,
        "code_id": _make(db, LanUploadCode, client_id=client.id, user_id=db.scalar(sa.select(models.User.id).limit(1)),
                         code_hash=f"{client.id:064d}").id,
        "contact_id": _make(db, models.EmailContact, client_id=client.id, email=f"k{client.id}@example.com").id,
        "video_id": _make(db, models.ShortVideo, client_id=client.id, title="Video", clips=[], posts=[]).id,
        "wp_id": wp, "slot": "01", "kind": "post", "maker": "hp", "action": "x", "key": "tu-viet", "channel": "shopee",
    }
    db.commit()
    return ids


@pytest.fixture
def setup(db, make_user):
    owner = make_user("tuan", "owner")
    nv = make_user("nhanvien", "editor")
    a = create_client(db, owner, ClientInput(name="Khách A", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    b = create_client(db, owner, ClientInput(name="Khách B", status="ACTIVE", package="NOI_BO", weekly_posts="1"))
    assign_member(db, owner, a.id, nv.id, True)
    db.commit()
    return _objects(db, a, 101), _objects(db, b, 202)


def _routes():
    for r in app.routes:
        path, methods = getattr(r, "path", ""), getattr(r, "methods", set()) or set()
        params = re.findall(r"{(\w+)(?::\w+)?}", path)
        if params and not SKIP.match(path):
            for m in sorted(methods - {"HEAD", "OPTIONS"}):
                yield m, path, params


def _fill(path, ids):
    return re.sub(r"{(\w+)(?::\w+)?}", lambda m: str(ids[m.group(1)]), path)


def test_quet_du_route(setup):
    """Mọi tham số trong route đều có đối tượng giả; thêm loại tham số mới thì phải bổ sung ở _objects."""
    _, b = setup
    missing = {p for _, _, ps in _routes() for p in ps if p not in b}
    assert not missing, f"Thiếu đối tượng cho tham số: {missing}"
    assert sum(1 for _ in _routes()) > 80


def test_nhan_vien_khach_a_khong_dung_duoc_khach_b(setup, browser, db):
    a, b = setup
    browser.login("nhanvien")
    csrf = browser.csrf()
    # Đối chứng: trang của khách A mở được, để chắc test không "đạt" chỉ vì đăng nhập hỏng.
    assert browser.get(f"/khach-hang/{a['client_id']}").status_code == 200
    leaks = []
    for method, path, _ in _routes():
        url = _fill(path, b)
        if method == "GET":
            r = browser.get(url, follow_redirects=False)
        else:
            r = browser.post(url, data={"csrf": csrf}, follow_redirects=False)
        if r.status_code < 400:
            leaks.append(f"{method} {path} -> {r.status_code}")
    assert not leaks, "Nhân viên khách A dùng được đường của khách B:\n" + "\n".join(leaks)


def test_link_duyet_chi_mo_dung_bai_cua_no(setup, browser, db):
    a, b = setup
    item_a = db.get(models.ContentItem, a["item_id"])
    item_a.review_token = "tok-a" * 6
    db.commit()
    # Mã duyệt bài A không mở được ảnh/thư viện của khách B.
    assert browser.get(f"/duyet/{item_a.review_token}/anh/{b['image_id']}").status_code >= 400
    assert browser.get(f"/duyet/{item_a.review_token}/thu-vien/{b['asset_id']}").status_code >= 400
    assert browser.get("/duyet/ma-sai-khong-ton-tai").status_code >= 400
